"""Typed public inputs and outputs for meeting analysis."""

import re

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class MeetingTheme(BaseModel):
    title: str
    start_segment_id: str
    end_segment_id: str
    synopsis: str


class StructuredMeetingAnalysis(BaseModel):
    summary: str
    action_items: list[str] = Field(default_factory=list)
    themes: list[MeetingTheme] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    text: str
    evidence_segment_ids: list[str] = Field(default_factory=list)


class ChunkMeetingAnalysis(BaseModel):
    """Evidence-preserving intermediate output for one long-meeting chunk."""

    chunk_index: int = 0
    facts: list[EvidenceItem] = Field(default_factory=list)
    decisions: list[EvidenceItem] = Field(default_factory=list)
    action_candidates: list[EvidenceItem] = Field(default_factory=list)
    disagreements: list[EvidenceItem] = Field(default_factory=list)
    theme_markers: list[MeetingTheme] = Field(default_factory=list)


class MeetingAnalysisRequest(BaseModel):
    """Everything the graph needs to acquire and analyse one transcript."""

    source: Literal["realtime", "file", "transcript"]
    public_url: str | None = None
    sentences_with_time: list[str] = Field(default_factory=list)
    complete_text: str = ""

    @model_validator(mode="after")
    def validate_source(self):
        if self.source == "file" and not self.public_url:
            raise ValueError("file analysis requires public_url")
        if self.source in {"realtime", "transcript"} and not self.sentences_with_time:
            raise ValueError(f"{self.source} analysis requires transcript sentences")
        return self

    @classmethod
    def from_realtime(
        cls,
        sentences_with_time: list[str],
        *,
        complete_text: str | None = None,
    ):
        if complete_text is None:
            complete_text = "\n".join(
                cls._extract_realtime_spoken_text(line)
                for line in sentences_with_time
            )
        return cls(
            source="realtime",
            sentences_with_time=sentences_with_time,
            complete_text=complete_text,
        )

    @staticmethod
    def _extract_realtime_spoken_text(line: str) -> str:
        """Remove realtime timestamp/speaker display metadata from one line."""
        match = re.match(
            r"^\[[^\]]+\]\s*\[[^\]]+\]:\s*(?P<text>.*)$",
            line,
        )
        return match.group("text") if match else line

    @classmethod
    def from_file(cls, public_url: str):
        """Compatibility entrypoint for direct, synchronous file analysis."""
        return cls(source="file", public_url=public_url)

    @classmethod
    def from_transcript(
        cls,
        *,
        sentences_with_time: list[str],
        complete_text: str,
    ):
        return cls(
            source="transcript",
            sentences_with_time=sentences_with_time,
            complete_text=complete_text,
        )


def analysis_to_legacy_result(
    analysis: StructuredMeetingAnalysis,
    *,
    complete_text: str,
    sentences_with_time: list[str],
) -> dict:
    """Preserve fields consumed by current APIs while exposing structured data."""
    action_text = "\n".join(analysis.action_items) or "无明确行动项"
    theme_text = "\n\n".join(
        f"【{theme.title}】\n{theme.synopsis}" for theme in analysis.themes
    )
    return {
        "complete_text": complete_text,
        "sentences_with_time": sentences_with_time,
        "summary": analysis.summary,
        "action": action_text,
        "theme_segmentation": theme_text,
        "action_items": analysis.action_items,
        "themes": [theme.model_dump() for theme in analysis.themes],
        "uncertainties": analysis.uncertainties,
        "status": "complete",
    }
