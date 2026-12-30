"""四模板会议纪要引擎（drucker/cornell/stakeholder/okr）。

替代旧 agent/meeting 的分析职责：schemas 定义结构化契约，prompts 提供模板
提示词，engine 负责单 pass / map-reduce 生成，service 负责版本化落库。
"""

from agent.minutes.schemas import (
    CornellMinutes,
    DruckerMinutes,
    OkrMinutes,
    StakeholderMinutes,
    TEMPLATE_LABELS,
    TEMPLATE_SCHEMAS,
)

__all__ = [
    "CornellMinutes",
    "DruckerMinutes",
    "OkrMinutes",
    "StakeholderMinutes",
    "TEMPLATE_LABELS",
    "TEMPLATE_SCHEMAS",
    "MinutesEngine",
    "MinutesGenerationService",
]


def __getattr__(name: str):
    if name == "MinutesEngine":
        from agent.minutes.engine import MinutesEngine

        return MinutesEngine
    if name == "MinutesGenerationService":
        from agent.minutes.service import MinutesGenerationService

        return MinutesGenerationService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
