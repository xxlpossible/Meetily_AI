"""MeetingAgent public-interface specifications.

These tests intentionally exercise ``MeetingAgent.analyze`` rather than graph
nodes so the LangGraph implementation can evolve without rewriting the tests.
"""

import sys
import unittest
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from agent.meeting.agent import MeetingAgent
from agent.meeting.models import (
    ChunkMeetingAnalysis,
    MeetingAnalysisRequest,
    StructuredMeetingAnalysis,
)


class FailingFileTranscriber:
    def __init__(self):
        self.calls = 0

    def transcribe(self, public_url: str):
        self.calls += 1
        raise AssertionError("realtime transcript must not trigger file ASR")


class StubFileTranscriber:
    def __init__(self):
        self.urls = []

    def transcribe(self, public_url: str):
        self.urls.append(public_url)
        return {
            "sentences_with_time": ["[00:00 ~ 00:04] Speaker_0: 文件内容。"],
            "complete_text": "文件内容。",
        }


class StubAnalysisModel:
    def __init__(self):
        self.analyze_calls = 0

    def analyze(self, transcript):
        self.analyze_calls += 1
        return StructuredMeetingAnalysis(
            summary="团队确认在周五发布。",
            action_items=["准备发布检查清单"],
            themes=[
                {
                    "title": "发布计划",
                    "start_segment_id": "seg-1",
                    "end_segment_id": "seg-2",
                    "synopsis": "讨论并确认发布时间。",
                }
            ],
        )


class StubMapReduceModel(StubAnalysisModel):
    def __init__(self):
        super().__init__()
        self.mapped_chunks = []
        self.reduce_calls = 0
        self.reduced_chunk_indexes = []

    def map_chunk(self, transcript):
        self.mapped_chunks.append(list(transcript))
        return ChunkMeetingAnalysis(
            facts=[
                {
                    "text": transcript[0],
                    "evidence_segment_ids": [transcript[0].split(" ", 1)[0]],
                }
            ]
        )

    def reduce(self, chunk_results):
        self.reduce_calls += 1
        self.reduced_chunk_indexes = [item.chunk_index for item in chunk_results]
        return StructuredMeetingAnalysis(
            summary=f"已归并 {len(chunk_results)} 个会议片段。",
            action_items=[],
            themes=[],
        )


class MeetingAgentWorkflowTests(unittest.TestCase):
    def test_realtime_complete_text_contains_only_spoken_text(self):
        agent = MeetingAgent(
            transcriber=FailingFileTranscriber(),
            analysis_model=StubAnalysisModel(),
        )
        request = MeetingAnalysisRequest.from_realtime(
            [
                "[00:00 ~ 00:05] [张三]: 我建议周五发布。",
                "[00:05 ~ 00:08] [李四]: 同意，准备检查清单。",
            ]
        )

        result = agent.analyze(request)

        self.assertEqual(
            "我建议周五发布。\n同意，准备检查清单。",
            result["complete_text"],
        )

    def test_realtime_transcript_skips_file_asr_and_is_analyzed_by_graph(self):
        transcriber = FailingFileTranscriber()
        agent = MeetingAgent(
            transcriber=transcriber,
            analysis_model=StubAnalysisModel(),
        )
        request = MeetingAnalysisRequest.from_realtime(
            [
                "[00:00 ~ 00:05] [张三]: 我建议周五发布。",
                "[00:05 ~ 00:08] [李四]: 同意，准备检查清单。",
            ]
        )

        result = agent.analyze(request)

        self.assertEqual(0, transcriber.calls)
        self.assertEqual("complete", result["status"])
        self.assertEqual("团队确认在周五发布。", result["summary"])
        self.assertEqual("准备发布检查清单", result["action"])
        self.assertIn("我建议周五发布", result["complete_text"])
        self.assertEqual(request.sentences_with_time, result["sentences_with_time"])

    def test_long_transcript_uses_graph_map_reduce_instead_of_single_analysis(self):
        model = StubMapReduceModel()
        agent = MeetingAgent(
            transcriber=FailingFileTranscriber(),
            analysis_model=model,
            chunk_character_limit=55,
            chunk_overlap_segments=0,
        )
        request = MeetingAnalysisRequest.from_realtime(
            [
                f"[seg-{index}] 这是第 {index} 段会议内容，用于验证长会议分块。"
                for index in range(1, 7)
            ]
        )

        result = agent.analyze(request)

        self.assertEqual(0, model.analyze_calls)
        self.assertGreater(len(model.mapped_chunks), 1)
        self.assertEqual(1, model.reduce_calls)
        self.assertEqual(
            list(range(len(model.mapped_chunks))),
            model.reduced_chunk_indexes,
        )
        self.assertEqual(
            f"已归并 {len(model.mapped_chunks)} 个会议片段。",
            result["summary"],
        )

    def test_legacy_run_calls_file_asr_directly_without_an_llm_tool_loop(self):
        transcriber = StubFileTranscriber()
        model = StubAnalysisModel()
        agent = MeetingAgent(transcriber=transcriber, analysis_model=model)

        result = agent.run("https://audio.example/upload.mp3")

        self.assertEqual(["https://audio.example/upload.mp3"], transcriber.urls)
        self.assertEqual(1, model.analyze_calls)
        self.assertEqual("文件内容。", result["complete_text"])


if __name__ == "__main__":
    unittest.main()
