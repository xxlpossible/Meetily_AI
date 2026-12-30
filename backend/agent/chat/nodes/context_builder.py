"""ChatAgent - 上下文构建节点。

按 scope 组装三类上下文（不调用 LLM）：
    a) meeting_live     最近 20 句转录原文 + 会议检索片段（较早内容）+ 可选知识库 + 最近历史
    b) meeting_minutes  纪要全文（紧凑中文文本）+ 会议检索片段（转录）+ 可选知识库 + 最近历史
    c) global           多会议检索片段（≤5 会议）+ 多知识库片段（≤5）+ 最近历史

历史对话：ChatMessageDao.get_recent_turns(session_id, 10)（按 turn_index 升序，user/assistant 成对），
以真正的多轮消息（HumanMessage/AIMessage）传给 LLM；
检索到的资料 / 转录 / 纪要作为单条 SystemMessage（context 消息）；
最后一条 HumanMessage 为当前问题。

输出：
    system_prompt / context_messages / sources / context_blocks / fallback_level / user_notice
"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from loguru import logger

from agent.chat.prompts.fallback import (
    FALLBACK_LEVEL_2_PROMPT,
    FALLBACK_LEVEL_3_PROMPT,
    determine_fallback_level,
)
from agent.chat.prompts.system import build_system_prompt


def _format_ms(ms) -> str:
    total = max(0, int(ms or 0)) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _field(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def format_transcript_lines(segments: list) -> str:
    """把最近转录句格式化为中文文本行。"""
    lines: list[str] = []
    for seg in segments or []:
        text = (_field(seg, "text", "") or "").strip()
        if not text:
            continue
        speaker = _field(seg, "speaker_name") or _field(seg, "speaker_id") or "未知发言人"
        start_ms = _field(seg, "start_ms")
        prefix = f"[{_format_ms(start_ms)}] " if start_ms is not None else ""
        lines.append(f"{prefix}[{speaker}] {text}")
    return "\n".join(lines)


def serialize_minutes_content(content: dict | None, template: str | None = None) -> str:
    """把纪要结构化 JSON 序列化为紧凑中文文本（不同模板字段自动展开）。"""
    if not content:
        return ""
    if not isinstance(content, dict):
        return str(content)

    parts: list[str] = []

    def line(label: str, value) -> None:
        if value is None or value == "" or value == [] or value == {}:
            return
        if isinstance(value, str):
            parts.append(f"{label}：{value}")
        elif isinstance(value, list):
            items = []
            for item in value:
                if isinstance(item, dict):
                    kv = "；".join(f"{k}: {v}" for k, v in item.items() if v not in (None, "", [], {}))
                    if kv:
                        items.append(kv)
                elif item not in (None, ""):
                    items.append(str(item))
            if items:
                parts.append(f"{label}：")
                parts.extend(f"- {it}" for it in items)
        elif isinstance(value, dict):
            kv = "；".join(f"{k}: {v}" for k, v in value.items() if v not in (None, "", [], {}))
            if kv:
                parts.append(f"{label}：{kv}")
        else:
            parts.append(f"{label}：{value}")

    # 通用/各模板字段（按模板给出可读中文标签；未列出的字段原样输出）
    label_map = {
        "meeting_purpose": "会议目的",
        "summary": "会议总结",
        "next_steps": "下一步安排",
        "review_notes": "复盘备注",
        "decisions": "已确认决定",
        "action_items": "行动项",
        "open_questions": "遗留问题",
        "uncertainties": "原文不明确事项",
        "notes": "主题笔记",
        "cues": "线索",
        "review_questions": "自测题",
        "stakeholders": "参会方立场",
        "agreements": "共识",
        "disagreements": "分歧",
        "objectives": "目标与关键结果",
        "risks_blockers": "风险与阻塞",
    }
    if template:
        parts.append(f"【纪要模板：{template}】")
    seen: set[str] = set()
    for key, label in label_map.items():
        if key in content:
            line(label, content.get(key))
            seen.add(key)
    for key, value in content.items():
        if key in seen:
            continue
        line(str(key), value)

    return "\n".join(parts).strip()


def format_meeting_sources(sources: list[dict]) -> str:
    """会议检索片段 → 带来源标注的中文文本。"""
    lines: list[str] = []
    for s in sources or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        meta_bits: list[str] = []
        if s.get("speaker_name"):
            meta_bits.append(str(s["speaker_name"]))
        if s.get("start_ms") is not None:
            meta_bits.append(_format_ms(s.get("start_ms")))
        if s.get("field_path"):
            meta_bits.append(str(s["field_path"]))
        header = " | ".join(meta_bits)
        lines.append(f"- [{header}] {text}" if header else f"- {text}")
    return "\n".join(lines)


def format_kb_sources(sources: list[dict]) -> str:
    """知识库片段 → 带标题路径标注的中文文本。"""
    lines: list[str] = []
    for s in sources or []:
        text = (s.get("text") or "").strip()
        if not text:
            continue
        heading = s.get("heading_path") or ""
        lines.append(f"- [{heading}] {text}" if heading else f"- {text}")
    return "\n".join(lines)


def build_context_blocks(
    *,
    scope: str,
    recent_transcript: list | None = None,
    minutes_text: str | None = None,
    meeting_sources: list[dict] | None = None,
    kb_sources: list[dict] | None = None,
) -> list[dict[str, str]]:
    """按 scope 产出上下文块列表 [{title, text}]（顺序即注入顺序）。"""
    blocks: list[dict[str, str]] = []
    scope = scope or "global"

    if scope == "meeting_live":
        transcript_text = format_transcript_lines(recent_transcript or [])
        if transcript_text:
            blocks.append({"title": "最近实时转录", "text": transcript_text})
        meeting_text = format_meeting_sources(meeting_sources or [])
        if meeting_text:
            blocks.append({"title": "会议较早内容检索片段", "text": meeting_text})
        kb_text = format_kb_sources(kb_sources or [])
        if kb_text:
            blocks.append({"title": "知识库参考资料", "text": kb_text})
    elif scope == "meeting_minutes":
        if minutes_text and minutes_text.strip():
            blocks.append({"title": "会议纪要", "text": minutes_text.strip()})
        meeting_text = format_meeting_sources(meeting_sources or [])
        if meeting_text:
            blocks.append({"title": "会议转录检索片段", "text": meeting_text})
        kb_text = format_kb_sources(kb_sources or [])
        if kb_text:
            blocks.append({"title": "知识库参考资料", "text": kb_text})
    else:  # global
        meeting_text = format_meeting_sources(meeting_sources or [])
        if meeting_text:
            blocks.append({"title": "会议检索片段", "text": meeting_text})
        kb_text = format_kb_sources(kb_sources or [])
        if kb_text:
            blocks.append({"title": "知识库参考资料", "text": kb_text})

    return blocks


def _load_recent_history(
    session_id: str,
    turns: int = 10,
    before_turn_index: int | None = None,
) -> list[dict[str, str]]:
    """从 MySQL 读取该会话最近 N 轮对话（不依赖内存字典 / Chroma 记忆）。

    before_turn_index 非空时只取 turn_index 小于该值的消息（排除当前正在处理的提问）。
    """
    if not session_id:
        return []
    try:
        from core.database.models.chatmessage import ChatMessageDao

        rows = ChatMessageDao.get_recent_turns(session_id, turns=turns)
    except Exception as e:
        logger.warning(f"[context_builder] 读取会话历史失败 session={session_id}: {e}")
        return []
    history: list[dict[str, str]] = []
    for row in rows or []:
        role = _field(row, "role")
        content = _field(row, "content")
        turn = _field(row, "turn_index")
        if before_turn_index is not None and turn is not None and int(turn) >= int(before_turn_index):
            continue
        if role in ("user", "assistant") and content:
            history.append({"role": role, "content": str(content)})
    return history


def _load_minutes_text(meeting_id: str | None, template: str | None) -> str:
    """读取会议最新"已完成"纪要并序列化为紧凑中文文本。

    最新记录为 generating/error 时回退到最近一条 complete 版本，避免重新生成失败
    导致问答丢失已有纪要全文。
    """
    if not meeting_id:
        return ""
    try:
        from core.database.models.minutes import MinutesDao

        minutes = MinutesDao.get_latest(meeting_id, template=template)
        if minutes is None or _field(minutes, "status") != "complete":
            candidates = [
                m for m in MinutesDao.get_by_meeting_and_status(meeting_id, "complete")
                if template is None or _field(m, "template") == template
            ]
            minutes = candidates[0] if candidates else None
    except Exception as e:
        logger.warning(f"[context_builder] 读取纪要失败 meeting={meeting_id}: {e}")
        return ""
    if not minutes or not _field(minutes, "content"):
        return ""
    return serialize_minutes_content(
        _field(minutes, "content"), template=_field(minutes, "template") or template
    )


# 公开来源引用：保留定位字段，text 截断为摘要片段，避免 ChatMessage.sources 过大
SOURCE_TEXT_LIMIT = 240
_SOURCE_KEYS = (
    "source_type", "id", "doc_type", "meeting_id", "segment_id", "speaker_name",
    "start_ms", "end_ms", "block_index", "segment_start", "segment_end",
    "minutes_id", "template", "field_path",
    "knowledge_id", "file_id", "heading_path", "parent_id", "chunk_index",
)


def build_source_refs(sources: list[dict]) -> list[dict]:
    """把检索结果整理成对外/持久化的 sources 列表（按 (source_type, id) 去重）。"""
    refs: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for s in sources or []:
        source_type = s.get("source_type") or "meeting_segment"
        sid = s.get("id")
        if sid is None:
            continue
        key = (source_type, str(sid))
        if key in seen:
            continue
        seen.add(key)
        ref: dict = {}
        for k in _SOURCE_KEYS:
            if s.get(k) is not None:
                ref[k] = s[k]
        ref["source_type"] = source_type
        ref["id"] = str(sid)
        if s.get("score") is not None:
            ref["score"] = round(float(s["score"]), 4)
        text = (s.get("text") or "").strip()
        if text:
            ref["text"] = text[:SOURCE_TEXT_LIMIT]
        refs.append(ref)
    return refs


def _build_context_messages(
    system_prompt: str,
    history: list[dict[str, str]],
    blocks: list[dict[str, str]],
    question: str,
) -> list:
    """组装 LLM 消息：System(角色) → 历史多轮 → System(资料上下文) → Human(当前问题)。"""
    messages: list = [SystemMessage(content=system_prompt)]
    for msg in history:
        content = msg.get("content") or ""
        if not content:
            continue
        if msg.get("role") == "user":
            messages.append(HumanMessage(content=content))
        else:
            messages.append(AIMessage(content=content))
    if blocks:
        context_text = "\n\n".join(
            f"【{b['title']}】\n{b['text']}" for b in blocks if b.get("text")
        )
        messages.append(SystemMessage(
            content="以下是与本次提问相关的资料，请结合它们作答：\n\n" + context_text
        ))
    messages.append(HumanMessage(content=f"用户问题：{question}"))
    return messages


async def _context_builder_node(
    state: dict,
    *,
    history_loader=None,
    minutes_loader=None,
) -> dict:
    """汇合检索结果与预注入上下文，按 scope 组装消息并判定降级等级。"""
    session_id = state.get("session_id", "")
    scope = state.get("scope") or "global"
    question = state.get("question", "") or ""
    meeting_id = state.get("meeting_id")
    template = state.get("template")

    recent_transcript = state.get("recent_transcript") or []
    minutes_text = state.get("minutes_text") or ""
    meeting_sources = state.get("meeting_sources") or []
    kb_sources = state.get("kb_sources") or []

    # 历史：优先使用调用方预注入；未提供（None）时直接读库（排除当前提问 turn_index）
    recent_history = state.get("recent_history")
    if recent_history is None:
        loader = history_loader or _load_recent_history
        turn_index = state.get("turn_index")
        try:
            if history_loader is None:
                recent_history = loader(session_id, 10, turn_index) or []
            else:
                recent_history = loader(session_id, 10) or []
        except TypeError:
            recent_history = loader(session_id, 10) or []

    # 纪要全文：会中/纪要页未预注入时读最新纪要
    if scope == "meeting_minutes" and not minutes_text:
        loader = minutes_loader or _load_minutes_text
        minutes_text = loader(meeting_id, template) or ""

    blocks = build_context_blocks(
        scope=scope,
        recent_transcript=recent_transcript,
        minutes_text=minutes_text,
        meeting_sources=meeting_sources,
        kb_sources=kb_sources,
    )

    has_meeting = bool(meeting_sources)
    if scope == "meeting_live" and recent_transcript:
        has_meeting = True
    if scope == "meeting_minutes" and minutes_text:
        has_meeting = True
    has_kb = bool(kb_sources)
    has_history = bool(recent_history)

    fallback_level, user_notice = determine_fallback_level(
        has_meeting=has_meeting,
        has_kb=has_kb,
        has_history=has_history,
    )

    fallback_prompt = ""
    if fallback_level == 2:
        fallback_prompt = FALLBACK_LEVEL_2_PROMPT
    elif fallback_level == 3:
        fallback_prompt = FALLBACK_LEVEL_3_PROMPT

    system_prompt = build_system_prompt(scope, fallback_prompt, template=template)
    context_messages = _build_context_messages(
        system_prompt=system_prompt,
        history=list(recent_history),
        blocks=blocks,
        question=question,
    )

    sources = build_source_refs(list(meeting_sources) + list(kb_sources))

    logger.info(
        f"[context_builder] session={session_id}, scope={scope}, "
        f"blocks={len(blocks)}, history={len(recent_history)}, "
        f"sources={len(sources)}, fallback_level={fallback_level}"
    )

    return {
        "system_prompt": system_prompt,
        "context_messages": context_messages,
        "context_blocks": blocks,
        "sources": sources,
        "fallback_level": fallback_level,
        "user_notice": user_notice or "",
    }
