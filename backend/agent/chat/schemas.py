"""ChatAgent - Router 输出结构模型。"""

from typing import Literal

from pydantic import BaseModel, Field

# 意图枚举（与 prompts/router.py / rag/retrieval.py 的 doc_type 映射保持一致）
Intent = Literal["summary", "action", "topic", "detail", "multi"]
VALID_INTENTS: tuple[str, ...] = ("summary", "action", "topic", "detail", "multi")


class RouterOutput(BaseModel):
    """Router 输出 —— 意图、检索关键词、涉及说话人、意图置信度。"""

    intent: Intent = "multi"
    keywords: list[str] = Field(default_factory=list)
    speaker: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)
