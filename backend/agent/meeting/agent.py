"""MeetingAgent: a deterministic, extensible LangGraph meeting workflow."""

import json
from typing import Protocol

from langchain.chat_models import init_chat_model
from langchain.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from loguru import logger

from agent.base import BaseAgent
from agent.meeting.models import (
    ChunkMeetingAnalysis,
    MeetingAnalysisRequest,
    StructuredMeetingAnalysis,
    analysis_to_legacy_result,
)
from agent.meeting.state import MeetingState
from agent.meeting.tools.asr import transcribe_audio_url
from settings import settings


class FileTranscriber(Protocol):
    def transcribe(self, public_url: str) -> dict: ...


class AnalysisModel(Protocol):
    def analyze(self, transcript: list[str]) -> StructuredMeetingAnalysis: ...

    def map_chunk(self, transcript: list[str]) -> ChunkMeetingAnalysis: ...

    def reduce(
        self, chunk_results: list[ChunkMeetingAnalysis]
    ) -> StructuredMeetingAnalysis: ...


class DashScopeFileTranscriber:
    def transcribe(self, public_url: str) -> dict:
        return transcribe_audio_url(public_url)


class LangChainAnalysisModel:
    """Production adapter for one structured short/medium meeting analysis."""

    def __init__(self, model):
        self._analysis_model = model.with_structured_output(
            StructuredMeetingAnalysis,
            method="json_mode",
        )
        self._chunk_model = model.with_structured_output(
            ChunkMeetingAnalysis,
            method="json_mode",
        )

    def analyze(self, transcript: list[str]) -> StructuredMeetingAnalysis:
        return self._analysis_model.invoke(
            [
                SystemMessage(
                    content=(
                        "你是会议分析助手。只依据输入转录生成结构化结果：summary "
                        "应详细覆盖会议目的、背景、主要讨论点、不同观点、最终决定、"
                        "未解决问题和必要的后续建议，不能写成过短概括；action_items "
                        "只记录会议中明确决定执行或推进的事项，不推测负责人或期限；"
                        "themes 按讨论主题给出 title、简要 synopsis，并用输入中的 "
                        "segment ID 标注 start_segment_id/end_segment_id。不得添加转录"
                        "中没有的事实，不确定内容写入 uncertainties。请严格输出 JSON。"
                    )
                ),
                HumanMessage(content="\n".join(transcript)),
            ]
        )

    def map_chunk(self, transcript: list[str]) -> ChunkMeetingAnalysis:
        return self._chunk_model.invoke(
            [
                SystemMessage(
                    content=(
                        "从这段会议转录中提取局部事实、决定、行动项候选、争议和"
                        "主题标记。区分提议、讨论和已经确认的决定；每项必须引用"
                        "输入中的 segment ID。只做证据提取，不要生成最终全局结论，"
                        "也不要补充转录中未出现的信息。请严格输出 JSON。"
                    )
                ),
                HumanMessage(content="\n".join(transcript)),
            ]
        )

    def reduce(
        self, chunk_results: list[ChunkMeetingAnalysis]
    ) -> StructuredMeetingAnalysis:
        payload = json.dumps(
            [item.model_dump() for item in chunk_results],
            ensure_ascii=False,
        )
        return self._analysis_model.invoke(
            [
                SystemMessage(
                    content=(
                        "将各会议片段的证据合并为全局会议分析。去除重叠重复，区分"
                        "早期提议与最终决定，保留可追溯的主题 segment 范围，不得"
                        "添加输入中没有的事实。summary 要详细覆盖背景、讨论、观点、"
                        "决定和未解决问题；行动项只保留明确任务。请严格输出 JSON。"
                    )
                ),
                HumanMessage(content=payload),
            ]
        )


class MeetingAgent(BaseAgent):
    """通过 LangGraph 编排实时会议或上传音频转录的结构化分析流程。"""

    def __init__(
        self,
        *,
        transcriber: FileTranscriber | None = None,
        analysis_model: AnalysisModel | None = None,
        chunk_character_limit: int | None = None,
        chunk_overlap_segments: int | None = None,
    ):
        if chunk_character_limit is None:
            chunk_character_limit = settings.meeting_chunk_character_limit
        if chunk_overlap_segments is None:
            chunk_overlap_segments = settings.meeting_chunk_overlap_segments
        if chunk_character_limit <= 0:
            raise ValueError("chunk_character_limit must be positive")
        if chunk_overlap_segments < 0:
            raise ValueError("chunk_overlap_segments cannot be negative")
        self.transcriber = transcriber or DashScopeFileTranscriber()
        self.chunk_character_limit = chunk_character_limit
        self.chunk_overlap_segments = chunk_overlap_segments
        if analysis_model is None:
            chat_model = settings.get_meeting_model_config()
            model = init_chat_model(
                model=chat_model.get("model", "qwen3.5-flash"),
                model_provider="openai",
                api_key=chat_model.get("api_key"),
                base_url=chat_model.get(
                    "base_url",
                    "https://dashscope.aliyuncs.com/compatible-mode/v1",
                ),
            )
            analysis_model = LangChainAnalysisModel(model)
        self.analysis_model = analysis_model
        self.agent = self._build_graph()

    def _acquire_transcript(self, state: MeetingState) -> MeetingState:
        """转录获取节点：统一准备后续分析所需的会议文本状态。

        实时会议或已准备好的转录直接复用请求中的数据；兼容旧版文件入口时，
        才调用转录器获取文本。节点输出带时间信息的展示文本、未经展示格式
        拼接的完整原文，以及附加稳定片段编号的分析文本。
        """
        request = state["request"]
        if request.source in {"realtime", "transcript"}:
            sentences = request.sentences_with_time
            return {
                "sentences_with_time": request.sentences_with_time,
                "complete_text": request.complete_text,
                "analysis_segments": self._number_segments(sentences),
            }
        # 这一段是否可以去除呢？
        transcript = self.transcriber.transcribe(request.public_url or "")
        sentences = transcript.get("sentences_with_time", [])
        return {
            "sentences_with_time": sentences,
            "complete_text": transcript.get("complete_text", ""),
            "analysis_segments": self._number_segments(sentences),
        }

    @staticmethod
    def _number_segments(sentences: list[str]) -> list[str]:
        """为转录片段添加稳定编号，便于分析结果引用和追溯原始证据。"""
        return [
            line if line.lstrip().startswith("[seg-") else f"[seg-{index}] {line}"
            for index, line in enumerate(sentences, start=1)
        ]

    def _chunk_transcript(self, transcript: list[str]) -> list[list[str]]:
        """沿转录片段边界切分长会议，并保留少量重叠片段避免语义断裂。"""
        chunks: list[list[str]] = []
        start = 0
        while start < len(transcript):
            chunk: list[str] = []
            char_count = 0
            end = start
            while end < len(transcript):
                line = transcript[end]
                if chunk and char_count + len(line) > self.chunk_character_limit:
                    break
                chunk.append(line)
                char_count += len(line)
                end += 1
            chunks.append(chunk)
            if end >= len(transcript):
                break
            start = max(end - self.chunk_overlap_segments, start + 1)
        return chunks

    def _route_analysis(self, state: MeetingState):
        """条件路由：短会议走单次分析，长会议并行派发多个 Map 节点。"""
        transcript = state["analysis_segments"]
        if sum(len(line) for line in transcript) <= self.chunk_character_limit:
            return "analyse_transcript"
        return [
            Send("map_chunk", {"chunk": chunk, "chunk_index": index})
            for index, chunk in enumerate(self._chunk_transcript(transcript))
        ]

    def _analyse_transcript(self, state: MeetingState) -> MeetingState:
        """短会议分析节点：一次模型调用直接生成完整的结构化会议分析。"""
        return {
            # 为什么这里是传入"analysis_segments"？
            "analysis": self.analysis_model.analyze(state["analysis_segments"])
        }

    def _map_chunk(self, state: MeetingState) -> MeetingState:
        """长会议 Map 节点：从一个分块提取局部事实、决策和行动项等信息。

        每个分块保留 chunk_index，供 Reduce 节点恢复原始会议顺序；多个 Map
        节点可由 LangGraph 并行执行，以降低长会议分析的整体等待时间。
        """
        result = self.analysis_model.map_chunk(state["chunk"]).model_copy(
            update={"chunk_index": state["chunk_index"]}
        )
        return {"chunk_results": [result]}

    def _reduce_analysis(self, state: MeetingState) -> MeetingState:
        """长会议 Reduce 节点：按原始顺序归并各分块结果并生成最终分析。

        模型在此阶段消除重叠分块造成的重复内容，并综合跨分块的主题、决策、
        行动项和争议点。
        """
        ordered = sorted(state["chunk_results"], key=lambda item: item.chunk_index)
        return {"analysis": self.analysis_model.reduce(ordered)}

    def _build_graph(self):
        """构建包含转录准备、按长度分流和会议分析的 LangGraph 状态图。"""
        builder = StateGraph(MeetingState)

        # 节点一：准备统一的转录状态，屏蔽实时文本、预处理文本和旧文件入口的差异。
        builder.add_node("acquire_transcript", self._acquire_transcript)

        # 节点二：短会议直接进行一次完整分析，避免 Map-Reduce 的额外调度开销。
        builder.add_node("analyse_transcript", self._analyse_transcript)

        # 节点三：长会议的分块分析节点；LangGraph 会为每个分块动态派发一次执行。
        builder.add_node("map_chunk", self._map_chunk)

        # 节点四：汇总全部分块结果，去重并形成最终的结构化会议分析。
        builder.add_node("reduce_analysis", self._reduce_analysis)

        # 所有请求先准备转录，再由条件路由根据文本长度选择短会议或长会议路径。
        builder.add_edge(START, "acquire_transcript")
        builder.add_conditional_edges(
            "acquire_transcript",
            self._route_analysis,
            ["analyse_transcript", "map_chunk"],
        )

        # 短会议分析完成后直接结束；长会议需等待 Map 结果聚合，再经 Reduce 后结束。
        builder.add_edge("analyse_transcript", END)
        builder.add_edge("map_chunk", "reduce_analysis")
        builder.add_edge("reduce_analysis", END)
        return builder.compile()

    def analyze(self, request: MeetingAnalysisRequest) -> dict:
        try:
            final_state = self.agent.invoke({"request": request})
            return analysis_to_legacy_result(
                final_state["analysis"],
                complete_text=final_state["complete_text"],
                sentences_with_time=final_state["sentences_with_time"],
            )
        except Exception as exc:
            logger.exception("MeetingAgent workflow failed")
            return {"status": "complete_with_errors", "error_message": str(exc)}
        finally:
            logger.info("✅ Agent工作流执行结束")

    def run(self, public_url: str):
        """Backward-compatible uploaded-file entrypoint."""
        return self.analyze(MeetingAnalysisRequest.from_file(public_url))
