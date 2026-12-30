"""四模板纪要生成引擎。

流程：
    组装带 [seg-N] 编号的转录文本 → 总字符 ≤ settings.meeting_chunk_character_limit
    时单 pass 直出；否则按句边界切块（重叠 settings.meeting_chunk_overlap_segments
    句）→ 并行 map（局部证据提取，max_workers=4）→ reduce（合并为全局结果）。

LLM：langchain_openai.ChatOpenAI，参数来自 settings.get_llm_config()，
extra_body={"enable_thinking": True}（deepseek 思考模式，纪要恒开）。
结构化输出优先 with_structured_output(schema, method="json_mode")；调用失败
（模型不支持 json_mode 等）降级为 prompt 内嵌 schema + 手动 json.loads +
model_validate。解析/校验失败自动重试一次（错误信息附进 prompt），仍失败抛异常。
"""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from loguru import logger
from pydantic import BaseModel

from agent.minutes.prompts import (
    MAP_PROMPT,
    REDUCE_PROMPT,
    TEMPLATE_SYSTEM_PROMPTS,
    build_schema_fallback_prompt,
)
from agent.minutes.schemas import TEMPLATE_SCHEMAS
from settings import settings

MAP_MAX_WORKERS = 4


class MinutesGenerationError(Exception):
    """纪要生成失败（LLM 调用/解析/校验重试后仍失败），由调用方置 error 状态。"""


@dataclass
class TranscriptLine:
    """引擎输入的最小转录句结构（TranscriptSegment 或等价 dict 均可归一化）。"""

    sequence: int
    speaker_name: str
    text: str

    @classmethod
    def from_segment(cls, segment) -> "TranscriptLine":
        if isinstance(segment, dict):
            sequence = segment["sequence"]
            speaker = segment.get("speaker_name") or segment.get("speaker_id") or "未知发言人"
            text = segment.get("text") or ""
        else:
            sequence = segment.sequence
            speaker = segment.speaker_name or segment.speaker_id or "未知发言人"
            text = segment.text or ""
        return cls(sequence=int(sequence), speaker_name=str(speaker), text=str(text))

    def render(self) -> str:
        return f"[seg-{self.sequence}] [{self.speaker_name}] {self.text}"


def format_transcript(lines: list[TranscriptLine]) -> str:
    """组装带 [seg-N] 编号的完整转录文本。"""
    return "\n".join(line.render() for line in lines)


def chunk_lines(
    lines: list[TranscriptLine],
    character_limit: int,
    overlap_segments: int,
) -> list[list[TranscriptLine]]:
    """按句边界切块：每块渲染字符数不超过 character_limit，
    相邻块重叠 overlap_segments 句（保持上下文衔接）。

    单句超限时该句独占一块（不截断句子，保持 evidence 引用完整）。
    """
    if not lines:
        return []
    overlap = max(0, min(overlap_segments, len(lines) - 1))
    chunks: list[list[TranscriptLine]] = []
    start = 0
    total = len(lines)
    while start < total:
        end = start
        size = 0
        while end < total:
            # +1 计入换行分隔符
            line_size = len(lines[end].render()) + 1
            if end > start and size + line_size > character_limit:
                break
            size += line_size
            end += 1
        chunks.append(lines[start:end])
        if end >= total:
            break
        next_start = end - overlap
        # 防御：重叠导致无法前进时强制推进
        start = next_start if next_start > start else end
    return chunks


def _strip_json_fence(text: str) -> str:
    """去掉模型偶发包裹的 Markdown 代码块围栏。"""
    stripped = text.strip()
    if stripped.startswith("```"):
        first_newline = stripped.find("\n")
        if first_newline != -1:
            stripped = stripped[first_newline + 1:]
        if stripped.rstrip().endswith("```"):
            stripped = stripped.rstrip()[:-3]
    return stripped.strip()


def _extract_message_text(response) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return str(content)


class MinutesEngine:
    """四模板纪要生成引擎（同步，可在 Celery worker / FastAPI 线程中调用）。"""

    def __init__(self, llm_config: dict | None = None, chat_model_factory=None):
        """
        :param llm_config: 覆盖 settings.get_llm_config()（测试注入用）。
        :param chat_model_factory: callable(config) -> ChatOpenAI 兼容对象（测试注入用）。
        """
        self._llm_config = llm_config if llm_config is not None else settings.get_llm_config()
        self._chat_model_factory = chat_model_factory or self._default_chat_model
        self._model = None

    @staticmethod
    def _default_chat_model(config: dict) -> ChatOpenAI:
        return ChatOpenAI(
            model=config.get("model"),
            api_key=config.get("api_key"),
            base_url=config.get("base_url"),
            # deepseek 思考模式恒开；temperature 用模型默认
            extra_body={"enable_thinking": True},
        )

    @property
    def model_name(self) -> str:
        return self._llm_config.get("model") or "unknown"

    def _get_model(self):
        if self._model is None:
            self._model = self._chat_model_factory(self._llm_config)
        return self._model

    # ------------------------------------------------------------------ #
    # 结构化调用（json_mode 优先，失败降级 prompt 内嵌 schema）
    # ------------------------------------------------------------------ #

    def _call_structured(
        self,
        schema: type[BaseModel],
        system_prompt: str,
        user_content: str,
    ) -> BaseModel:
        """带一次重试的结构化调用；重试时把错误信息附进 prompt。"""
        last_error: Exception | None = None
        for attempt in range(2):
            prompt = system_prompt
            if attempt == 1 and last_error is not None:
                prompt = (
                    f"{system_prompt}\n\n## 上次输出未通过校验，请修正后重新输出\n"
                    f"错误信息：{str(last_error)[:1500]}\n"
                    "请严格按 schema 重新输出完整 JSON。"
                )
            try:
                return self._invoke_once(schema, prompt, user_content)
            except Exception as exc:  # noqa: BLE001 —— 统一重试一次后抛出
                last_error = exc
                logger.warning(
                    "纪要结构化输出失败（第 {} 次）: {}", attempt + 1, exc
                )
        raise MinutesGenerationError(
            f"纪要生成失败（重试后仍失败）: {last_error}"
        ) from last_error

    def _invoke_once(
        self,
        schema: type[BaseModel],
        system_prompt: str,
        user_content: str,
    ) -> BaseModel:
        model = self._get_model()
        messages = [SystemMessage(content=system_prompt), HumanMessage(content=user_content)]
        # 路径一：json_mode 结构化输出
        try:
            structured = model.with_structured_output(schema, method="json_mode")
            result = structured.invoke(messages)
        except NotImplementedError as exc:
            logger.info("模型不支持 json_mode，降级为 prompt 内嵌 schema: {}", exc)
            return self._invoke_fallback(model, schema, system_prompt, user_content)
        except Exception as exc:
            # json_mode 调用失败（服务端不支持 response_format 等）→ 降级
            logger.warning("json_mode 调用失败，降级为 prompt 内嵌 schema: {}", exc)
            return self._invoke_fallback(model, schema, system_prompt, user_content)
        if isinstance(result, schema):
            return result
        if isinstance(result, dict):
            return schema.model_validate(result)
        raise ValueError(f"structured output 返回了非预期类型: {type(result)}")

    def _invoke_fallback(
        self,
        model,
        schema: type[BaseModel],
        system_prompt: str,
        user_content: str,
    ) -> BaseModel:
        """降级路径：prompt 内嵌 schema JSON 描述 + 手动解析 + model_validate。"""
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        prompt = build_schema_fallback_prompt(system_prompt, schema_json)
        response = model.invoke(
            [SystemMessage(content=prompt), HumanMessage(content=user_content)]
        )
        raw = _strip_json_fence(_extract_message_text(response))
        data = json.loads(raw)
        return schema.model_validate(data)

    # ------------------------------------------------------------------ #
    # 生成入口
    # ------------------------------------------------------------------ #

    def generate(self, meeting_id: str, template: str, segments: list) -> tuple[dict, str]:
        """生成纪要，返回 (content_dict, model_name)。失败抛 MinutesGenerationError。"""
        if template not in TEMPLATE_SCHEMAS:
            raise ValueError(f"未知纪要模板: {template}")
        schema = TEMPLATE_SCHEMAS[template]
        system_prompt = TEMPLATE_SYSTEM_PROMPTS[template]

        lines = [TranscriptLine.from_segment(seg) for seg in segments]
        lines = [line for line in lines if line.text.strip()]
        if not lines:
            raise MinutesGenerationError("会议无有效转录内容")

        transcript = format_transcript(lines)
        limit = settings.meeting_chunk_character_limit
        if len(transcript) <= limit:
            logger.info(
                "纪要单 pass 生成: meeting={} template={} chars={}",
                meeting_id, template, len(transcript),
            )
            result = self._call_structured(schema, system_prompt, transcript)
        else:
            chunks = chunk_lines(
                lines, limit, settings.meeting_chunk_overlap_segments
            )
            logger.info(
                "纪要 map-reduce 生成: meeting={} template={} chars={} chunks={}",
                meeting_id, template, len(transcript), len(chunks),
            )
            result = self._map_reduce(schema, system_prompt, chunks)
        return result.model_dump(), self.model_name

    def _map_reduce(
        self,
        schema: type[BaseModel],
        system_prompt: str,
        chunks: list[list[TranscriptLine]],
    ) -> BaseModel:
        """并行 map 提取局部证据 → reduce 合并为全局结构化结果。"""

        def _map_one(index_chunk: tuple[int, list[TranscriptLine]]) -> str:
            index, chunk = index_chunk
            content = (
                f"片段 {index + 1}/{len(chunks)}：\n{format_transcript(chunk)}"
            )
            response = self._get_model().invoke(
                [SystemMessage(content=MAP_PROMPT), HumanMessage(content=content)]
            )
            return (
                f"### 片段 {index + 1}（seg-{chunk[0].sequence} ~ seg-{chunk[-1].sequence}）\n"
                f"{_extract_message_text(response)}"
            )

        with ThreadPoolExecutor(max_workers=MAP_MAX_WORKERS) as executor:
            partials = list(executor.map(_map_one, enumerate(chunks)))

        reduce_input = (
            "## 各片段局部证据提取结果\n\n" + "\n\n".join(partials)
        )
        return self._call_structured(schema, f"{system_prompt}\n\n{REDUCE_PROMPT}", reduce_input)
