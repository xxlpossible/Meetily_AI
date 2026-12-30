"""四模板纪要的结构化输出契约（Pydantic v2）。

公共约定：
    - evidence_segment_ids：转录句 sequence 列表，输入转录中以 [seg-N] 标注，
      每条结论必须引用支撑它的转录句（缺省为空列表，表示模型未给出证据）。
    - uncertainties：原文不明确、无法确认的事项列表，无则空列表。
    - owner / due_date / role_label / resolution 等仅原文明确时才填写，否则 null。

宽容归一化：
    模型（尤其 JSON mode）常把字符串数组写成对象，如
        "concerns": [{"point": "…", "evidence_segment_ids": [1, 2]}]
    或把字段名写成近义词（disagreements 里用 topic 代替 issue、views 里用 point 代替 view）。
    各模型在进入 Pydantic 校验前由 _StrictModel._normalize 统一归一化：
        - 字符串数组的元素为对象时提取 point/text/content 等文本字段（其余标量兜底）；
        - 对象的 evidence_segment_ids 上提到其所属父级记录（保留证据可追溯）；
        - 近义字段名做别名映射；
        - evidence_segment_ids 元素兼容 str/float/None。
    未知字段仍严格拒绝（extra="forbid"），保证对外契约稳定。
"""
from typing import Any, Literal, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, model_validator


# --------------------------------------------------------------------------- #
# 公共说明：EvidenceRef 不设单独类型，统一用 evidence_segment_ids: list[int]。
# --------------------------------------------------------------------------- #

_EVIDENCE_DESC = (
    "支撑该结论的转录句 sequence 列表（输入中 [seg-N] 的 N），必须来自转录原文"
)

# 近义字段名别名：{模型类名: {别名: 标准字段名}}
_FIELD_ALIASES: dict[str, dict[str, str]] = {
    "Disagreement": {"topic": "issue", "title": "issue", "question": "issue"},
    "SpeakerView": {"point": "view", "text": "view", "position": "view"},
    "Stakeholder": {"rol": "role_label", "role": "role_label", "stance": "position"},
}

# 对象里可能承载文本的键（按优先级）
_TEXT_KEYS = (
    "point", "text", "content", "value", "description", "item",
    "name", "label", "question", "view", "demand", "concern", "topic", "issue",
)


def _coerce_str_item(value: Any) -> str:
    """把条目归一化为字符串。"""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, dict):
        for key in _TEXT_KEYS:
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        scalars = [
            str(v).strip() for v in value.values()
            if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip()
        ]
        if scalars:
            return scalars[0] if len(scalars) == 1 else "；".join(scalars)
        return ""
    if value is None:
        return ""
    return str(value).strip()


def _coerce_evidence(value: Any) -> list[int]:
    """把 evidence_segment_ids 归一化为 int 列表（兼容 str/float/None 元素）。"""
    if value is None:
        return []
    if not isinstance(value, (list, tuple, set)):
        value = [value]
    result: list[int] = []
    for item in value:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            result.append(item)
        elif isinstance(item, float) and item.is_integer():
            result.append(int(item))
        elif isinstance(item, str):
            try:
                result.append(int(item.strip()))
            except ValueError:
                continue
    return result


def _is_list_of(annotation: Any, inner: type) -> bool:
    """判断注解是否为 list[inner]（含 Optional 包裹）。"""
    origin = get_origin(annotation)
    if origin is list and get_args(annotation) == (inner,):
        return True
    if origin is not None and str(origin) in ("typing.Union", "types.UnionType"):
        return any(_is_list_of(arg, inner) for arg in get_args(annotation))
    return False


def _is_scalar(annotation: Any, scalar: type) -> bool:
    """判断注解是否包含标量类型 scalar（含 Optional）。"""
    if annotation is scalar:
        return True
    origin = get_origin(annotation)
    if origin is not None and str(origin) in ("typing.Union", "types.UnionType"):
        return any(_is_scalar(arg, scalar) for arg in get_args(annotation))
    return False


class _StrictModel(BaseModel):
    """拒绝未知字段，并在校验前宽容归一化模型输出。"""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        aliases = _FIELD_ALIASES.get(cls.__name__, {})
        hoisted_evidence: list[int] = []

        # 1. 字段别名映射（如 topic → issue）；冲突时保留标准字段
        for alias, canonical in aliases.items():
            if alias in cleaned and canonical not in cleaned:
                cleaned[canonical] = cleaned.pop(alias)
            elif alias in cleaned:
                cleaned.pop(alias)

        fields = getattr(cls, "model_fields", {}) or {}
        for key in list(cleaned.keys()):
            value = cleaned[key]
            field = fields.get(key)
            if field is None:
                # 子模型未声明的 evidence_segment_ids：上提，随后丢弃（不触发 forbid）
                if key == "evidence_segment_ids" and isinstance(value, (list, tuple)):
                    hoisted_evidence.extend(_coerce_evidence(value))
                    cleaned.pop(key)
                continue
            if value is None:
                continue
            annotation = field.annotation

            if key == "evidence_segment_ids":
                cleaned[key] = _coerce_evidence(value)
                continue

            if _is_list_of(annotation, str):
                items = value if isinstance(value, (list, tuple)) else [value]
                strings: list[str] = []
                for item in items:
                    if isinstance(item, dict):
                        ev = item.get("evidence_segment_ids")
                        if ev is not None:
                            hoisted_evidence.extend(_coerce_evidence(ev))
                    text = _coerce_str_item(item)
                    if text:
                        strings.append(text)
                cleaned[key] = strings
                continue

            # 标量 str 字段被写成对象/数字：提取文本
            if _is_scalar(annotation, str):
                if isinstance(value, dict):
                    cleaned[key] = _coerce_str_item(value) or None
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    cleaned[key] = str(value)
                continue

            # 标量 int 字段（如 OKR confidence）被写成 str/float
            if _is_scalar(annotation, int):
                if isinstance(value, bool):
                    continue
                if isinstance(value, str):
                    try:
                        cleaned[key] = int(float(value.strip()))
                    except ValueError:
                        pass
                elif isinstance(value, float) and value.is_integer():
                    cleaned[key] = int(value)
                continue

        # 2. 上提的证据合并到当前记录的 evidence_segment_ids
        if hoisted_evidence and "evidence_segment_ids" in fields:
            existing = cleaned.get("evidence_segment_ids")
            merged = _coerce_evidence(existing) if existing is not None else []
            for item in hoisted_evidence:
                if item not in merged:
                    merged.append(item)
            cleaned["evidence_segment_ids"] = merged

        return cleaned


class _MinutesRoot(_StrictModel):
    uncertainties: list[str] = Field(
        default_factory=list,
        description="原文不明确、无法确认的事项（如含糊的期限、未指名的负责人）；无则空列表",
    )


# --------------------------------------------------------------------------- #
# 德鲁克有效会议（drucker）：目的 → 决定 → 行动承诺 → 遗留问题 → 下一步
# --------------------------------------------------------------------------- #

class Decision(_StrictModel):
    decision: str = Field(description="已确认的决定内容（区别于提议）")
    rationale: str = Field(description="作出该决定的理由/依据（原文可推得）")
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class ActionItem(_StrictModel):
    task: str = Field(description="行动项/任务描述")
    owner: str | None = Field(
        default=None, description="负责人（仅原文明确指派时填写，否则 null）"
    )
    due_date: str | None = Field(
        default=None, description="截止时间（仅原文明确提及时填写，原文表述即可，否则 null）"
    )
    priority: Literal["high", "medium", "low"] | None = Field(
        default=None, description="优先级（仅原文可明确判断时填写，否则 null）"
    )
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class OpenQuestion(_StrictModel):
    question: str = Field(description="会议遗留的未决问题")
    context: str = Field(description="问题产生的背景/上下文")
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class DruckerMinutes(_MinutesRoot):
    """德鲁克有效会议模板：以贡献为导向组织会议产出。"""

    meeting_purpose: str = Field(description="本次会议的目的（要解决什么问题/达成什么贡献）")
    decisions: list[Decision] = Field(
        default_factory=list, description="会议中已确认的决定列表（无则空列表）"
    )
    action_items: list[ActionItem] = Field(
        default_factory=list, description="行动承诺列表（无则空列表）"
    )
    open_questions: list[OpenQuestion] = Field(
        default_factory=list, description="遗留未决问题列表（无则空列表）"
    )
    next_steps: str = Field(description="下一步安排综述（依据原文，无明确安排则如实说明）")


# --------------------------------------------------------------------------- #
# 康奈尔笔记（cornell）：cues 线索栏 + notes 详尽笔记 + summary + 自测题
# --------------------------------------------------------------------------- #

class Cue(_StrictModel):
    cue: str = Field(description="可触发回忆的关键词或问题（线索栏）")
    note_refs: list[int] = Field(
        default_factory=list,
        description="关联的 notes 数组下标（从 0 开始），指向该线索对应的笔记条目",
    )


class Note(_StrictModel):
    topic: str = Field(description="该条笔记的主题")
    content: str = Field(description="按主题详尽记录的会议内容，不压缩、不省略细节")
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class ReviewQuestion(_StrictModel):
    question: str = Field(description="自测复习题")
    answer: str = Field(description="答案（必须出自转录原文）")
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class CornellMinutes(_MinutesRoot):
    """康奈尔笔记模板：线索栏 + 详尽笔记栏 + 总结 + 复习自测。"""

    cues: list[Cue] = Field(
        default_factory=list, description="线索栏：关键词/问题及其关联的 notes 下标"
    )
    notes: list[Note] = Field(
        default_factory=list, description="笔记栏：按主题详尽记录（不压缩）"
    )
    summary: str = Field(description="全篇总结（用自己的话概括会议要点，忠于原文）")
    review_questions: list[ReviewQuestion] = Field(
        default_factory=list, description="3–7 道自测复习题，答案出自转录"
    )


# --------------------------------------------------------------------------- #
# 角色总结（stakeholder）：按发言人归纳立场/关切/诉求，分歧逐方对照
# --------------------------------------------------------------------------- #

class Stakeholder(_StrictModel):
    speaker: str = Field(description="发言人名称（与转录中的说话人一致）")
    role_label: str | None = Field(
        default=None,
        description="角色标签（仅可从原文可靠推断时给出，如'产品经理'，否则 null）",
    )
    position: str = Field(description="该发言人的总体立场/态度")
    concerns: list[str] = Field(
        default_factory=list, description="该发言人表达的关切点列表（字符串数组）"
    )
    demands: list[str] = Field(
        default_factory=list, description="该发言人提出的诉求/要求列表（字符串数组）"
    )
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class Agreement(_StrictModel):
    point: str = Field(description="达成一致的要点")
    parties: list[str] = Field(
        default_factory=list, description="参与达成一致的发言人列表"
    )
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class SpeakerView(_StrictModel):
    speaker: str = Field(description="发言人名称")
    view: str = Field(description="该发言人对此分歧的具体观点")
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class Disagreement(_StrictModel):
    issue: str = Field(description="分歧议题")
    views: list[SpeakerView] = Field(
        default_factory=list, description="逐方对照的观点列表（不合并不同发言人的观点）"
    )
    resolution: str | None = Field(
        default=None, description="分歧的解决结果（仅原文明确给出时填写，否则 null）"
    )


class StakeholderMinutes(_MinutesRoot):
    """角色总结模板：严格按发言人归纳立场、关切与诉求，分歧逐方对照。"""

    stakeholders: list[Stakeholder] = Field(
        default_factory=list, description="按发言人归纳的角色总结列表"
    )
    agreements: list[Agreement] = Field(
        default_factory=list, description="共识列表（无则空列表）"
    )
    disagreements: list[Disagreement] = Field(
        default_factory=list, description="分歧列表，逐方对照（无则空列表）"
    )


# --------------------------------------------------------------------------- #
# OKR 复盘（okr）：目标 → 关键结果（进展/信心/差距/行动）→ 风险阻塞 → 复盘备注
# --------------------------------------------------------------------------- #

class KeyResult(_StrictModel):
    kr: str = Field(description="关键结果描述")
    progress: str = Field(description="当前进展（原文表述，含数字/百分比时保留）")
    confidence: int = Field(
        ge=0, le=10,
        description="完成信心 0–10（仅凭发言人明确表达或客观进展推断）",
    )
    gap: str = Field(description="与目标的差距/未完成部分")
    next_actions: list[str] = Field(
        default_factory=list, description="下一步行动列表（出自原文）"
    )
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class Objective(_StrictModel):
    objective: str = Field(description="目标（Objective）描述")
    key_results: list[KeyResult] = Field(
        default_factory=list, description="该目标下的关键结果列表"
    )


class RiskBlocker(_StrictModel):
    risk: str = Field(description="风险/阻塞事项")
    impact: str = Field(description="对目标/关键结果的影响")
    mitigation: str | None = Field(
        default=None, description="应对措施（仅原文明确提出时填写，否则 null）"
    )
    evidence_segment_ids: list[int] = Field(
        default_factory=list, description=_EVIDENCE_DESC
    )


class OkrMinutes(_MinutesRoot):
    """OKR 复盘模板：识别目标与关键结果；非复盘会议按目标对齐视角组织。"""

    objectives: list[Objective] = Field(
        default_factory=list, description="目标及其关键结果列表"
    )
    risks_blockers: list[RiskBlocker] = Field(
        default_factory=list, description="风险与阻塞列表（无则空列表）"
    )
    review_notes: str = Field(description="复盘备注/整体评述（忠于原文）")


# --------------------------------------------------------------------------- #
# 模板注册表
# --------------------------------------------------------------------------- #

TEMPLATE_SCHEMAS: dict[str, type[BaseModel]] = {
    "drucker": DruckerMinutes,
    "cornell": CornellMinutes,
    "stakeholder": StakeholderMinutes,
    "okr": OkrMinutes,
}

TEMPLATE_LABELS: dict[str, str] = {
    "drucker": "德鲁克有效会议",
    "cornell": "康奈尔笔记",
    "stakeholder": "角色总结",
    "okr": "OKR复盘",
}
