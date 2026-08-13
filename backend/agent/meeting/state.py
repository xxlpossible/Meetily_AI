"""LangGraph state for deterministic meeting analysis."""

import operator
from typing import Annotated

from typing_extensions import TypedDict

from agent.meeting.models import (
    ChunkMeetingAnalysis,
    MeetingAnalysisRequest,
    StructuredMeetingAnalysis,
)


class MeetingState(TypedDict, total=False):
    request: MeetingAnalysisRequest
    sentences_with_time: list[str]
    complete_text: str
    analysis_segments: list[str]
    analysis: StructuredMeetingAnalysis
    chunk: list[str]
    chunk_index: int
    chunk_results: Annotated[list[ChunkMeetingAnalysis], operator.add]
