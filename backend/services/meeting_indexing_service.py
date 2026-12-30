"""会议转录与纪要字段的向量索引服务（统一集合 meeting_segments）。

集合布局（Chroma）：
    collection: meeting_segments
    - doc_type="sentence"     逐句索引，meta: meeting_id/segment_id/speaker_name/start_ms/end_ms
    - doc_type="turn_block"   按说话人轮次聚合的对话窗口块（~400-600 字符），meta:
                              meeting_id/block_index/segment_start/segment_end/start_ms/end_ms
    - doc_type="minutes_field" 纪要结构化字段逐条索引，id:
                              meeting:{meeting_id}:minutes:{minutes_id}:{field_index}
                              meta: doc_type/meeting_id/minutes_id/template/field_path
"""
import json
from typing import Protocol

from loguru import logger

from core.database.models.minutes import MinutesDao
from core.database.models.transcript_segment import TranscriptSegmentDao

MEETING_COLLECTION = "meeting_segments"

SENTENCE_TEXT_PREFIX = "[会议转录]"
BLOCK_TEXT_PREFIX = "[会议对话片段]"


class VectorStore(Protocol):
    def upsert_documents(
        self,
        collection_name: str,
        documents: list[str],
        metadatas: list[dict] | None = None,
        ids: list[str] | None = None,
    ): ...


def _format_ms(ms: int | None) -> str:
    total = max(0, int(ms or 0)) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _flatten_metadata(value: dict) -> dict:
    """Chroma metadata 仅接受标量，嵌套结构序列化为 JSON 字符串。"""
    flat: dict = {}
    for key, item in value.items():
        if item is None:
            continue
        if isinstance(item, (str, int, float, bool)):
            flat[key] = item
        else:
            flat[key] = json.dumps(item, ensure_ascii=False)
    return flat


class MeetingIndexingService:
    def __init__(
        self,
        *,
        vector_store: VectorStore,
        meeting_repository=None,
        segment_repository=None,
        minutes_repository=None,
    ):
        self._vectors = vector_store
        self._segments = segment_repository or TranscriptSegmentDao
        self._minutes = minutes_repository or MinutesDao
        if meeting_repository is not None:
            self._meetings = meeting_repository
        else:
            from core.database.models.meeting import MeetingDao
            self._meetings = MeetingDao

    # ------------------------------------------------------------------ #
    # 转录句 + 对话窗口块
    # ------------------------------------------------------------------ #

    def index(self, meeting_id: str, since_sequence: int | None = None) -> dict:
        """索引会议转录句（sentence）与说话人轮次块（turn_block）。

        since_sequence 非空时为实时增量模式：只索引 sequence 大于该值的句子
        （不重建 turn_block，turn_block 在会议结束时全量重建）。
        """
        meeting = self._meetings.get_by_id(meeting_id)
        if meeting is None:
            raise ValueError(f"meeting not found: {meeting_id}")

        all_segments = [
            seg for seg in self._segments.get_all(meeting_id)
            if (getattr(seg, "text", None) or "").strip()
        ]
        if since_sequence is not None:
            segments = [seg for seg in all_segments if seg.sequence > since_sequence]
        else:
            segments = all_segments
        prefix = f"meeting:{meeting_id}"

        documents: list[str] = []
        metadatas: list[dict] = []
        ids: list[str] = []

        for seg in segments:
            speaker = seg.speaker_name or seg.speaker_id or "未知发言人"
            documents.append(
                f"{SENTENCE_TEXT_PREFIX}[{_format_ms(seg.start_ms)}] [{speaker}] {seg.text}"
            )
            metadatas.append(_flatten_metadata({
                "doc_type": "sentence",
                "meeting_id": meeting_id,
                "segment_id": int(seg.sequence),
                "speaker_name": speaker,
                "start_ms": int(seg.start_ms or 0),
                "end_ms": int(seg.end_ms or (seg.start_ms or 0)),
            }))
            ids.append(f"{prefix}:sentence:{seg.sequence}")

        blocks_source = all_segments if since_sequence is None else []
        for block_index, block in enumerate(self._build_turn_blocks(blocks_source)):
            speakers = []
            for seg in block["segments"]:
                name = seg.speaker_name or seg.speaker_id or "未知发言人"
                if name not in speakers:
                    speakers.append(name)
            documents.append(block["text"])
            metadatas.append(_flatten_metadata({
                "doc_type": "turn_block",
                "meeting_id": meeting_id,
                "block_index": block_index,
                "segment_start": block["segment_start"],
                "segment_end": block["segment_end"],
                "start_ms": block["start_ms"],
                "end_ms": block["end_ms"],
                "speakers": speakers,
            }))
            ids.append(f"{prefix}:block:{block_index}")

        if documents:
            self._vectors.upsert_documents(
                collection_name=MEETING_COLLECTION,
                documents=documents,
                metadatas=metadatas,
                ids=ids,
            )
        return {
            "status": "complete",
            "meeting_id": meeting_id,
            "document_count": len(documents),
        }

    @staticmethod
    def _build_turn_blocks(
        segments: list,
        min_chars: int = 400,
        max_chars: int = 600,
    ) -> list[dict]:
        """按时间顺序把连续转录句聚合成 400–600 字符的窗口块。

        块内优先保持说话人轮次完整；单个长轮次超过 max_chars 时允许独占一块。
        """
        blocks: list[dict] = []
        current: list = []
        current_len = 0

        def flush():
            nonlocal current, current_len
            if not current:
                return
            lines = [
                f"[{_format_ms(seg.start_ms)}] [{seg.speaker_name or seg.speaker_id or '未知发言人'}] {seg.text}"
                for seg in current
            ]
            blocks.append({
                "segments": list(current),
                "text": f"{BLOCK_TEXT_PREFIX}\n" + "\n".join(lines),
                "segment_start": int(current[0].sequence),
                "segment_end": int(current[-1].sequence),
                "start_ms": int(current[0].start_ms or 0),
                "end_ms": int(current[-1].end_ms or current[-1].start_ms or 0),
            })
            current = []
            current_len = 0

        for seg in segments:
            piece_len = len(seg.text or "") + 2
            if current and current_len + piece_len > max_chars:
                flush()
            current.append(seg)
            current_len += piece_len
            if current_len >= min_chars:
                flush()
        flush()
        return blocks

    # ------------------------------------------------------------------ #
    # 纪要结构化字段
    # ------------------------------------------------------------------ #

    def index_minutes_fields(self, meeting_id: str, minutes_id: str) -> dict:
        """把一条纪要的结构化字段逐条写入 meeting_segments。"""
        minutes = self._minutes.get_by_id(minutes_id, meeting_id=meeting_id)
        if minutes is None:
            raise ValueError(f"minutes not found: {minutes_id} for meeting {meeting_id}")
        content = minutes.content or {}
        template = minutes.template

        entries = self._flatten_minutes_fields(template, content)
        documents: list[str] = []
        metadatas: list[dict] = []
        ids: list[str] = []
        for field_index, (field_path, text) in enumerate(entries):
            if not text.strip():
                continue
            documents.append(text)
            metadatas.append(_flatten_metadata({
                "doc_type": "minutes_field",
                "meeting_id": meeting_id,
                "minutes_id": minutes_id,
                "template": template,
                "version": int(minutes.version),
                "field_path": field_path,
            }))
            ids.append(f"meeting:{meeting_id}:minutes:{minutes_id}:{field_index}")

        if documents:
            # 旧版本/旧模板的 minutes_field 清理，避免检索召回已过期纪要字段
            delete_where = getattr(self._vectors, "delete_where", None)
            if callable(delete_where):
                try:
                    delete_where(
                        MEETING_COLLECTION,
                        {"$and": [
                            {"meeting_id": meeting_id},
                            {"doc_type": "minutes_field"},
                        ]},
                    )
                except Exception:  # noqa: BLE001 —— 清理失败不阻塞新版本索引
                    logger.warning(
                        "清理旧纪要字段向量失败: meeting_id={} minutes_id={}",
                        meeting_id, minutes_id,
                    )
            self._vectors.upsert_documents(
                collection_name=MEETING_COLLECTION,
                documents=documents,
                metadatas=metadatas,
                ids=ids,
            )
        return {
            "status": "complete",
            "meeting_id": meeting_id,
            "minutes_id": minutes_id,
            "document_count": len(documents),
        }

    @staticmethod
    def _flatten_minutes_fields(template: str, content: dict) -> list[tuple[str, str]]:
        """将结构化纪要拆成 (field_path, 可检索文本) 列表。

        空字段不产出；uncertainties 也参与索引，供"有什么不确定的"类问题召回。
        """
        entries: list[tuple[str, str]] = []

        def add(path: str, text: str):
            if text and str(text).strip():
                entries.append((path, str(text).strip()))

        def add_evidence(prefix: str, item: dict):
            evidence = item.get("evidence_segment_ids") or []
            if evidence:
                add(f"{prefix}.evidence", "依据转录句: " + ", ".join(str(x) for x in evidence))

        uncertainties = content.get("uncertainties") or []
        if uncertainties:
            add("uncertainties", "原文不明确事项: " + "；".join(str(u) for u in uncertainties))

        if template == "drucker":
            add("meeting_purpose", f"会议目的: {content.get('meeting_purpose', '')}")
            add("next_steps", f"下一步安排: {content.get('next_steps', '')}")
            for i, item in enumerate(content.get("decisions") or []):
                add(
                    f"decisions.{i}",
                    f"已确认决定: {item.get('decision', '')}。理由: {item.get('rationale', '')}",
                )
                add_evidence(f"decisions.{i}", item)
            for i, item in enumerate(content.get("action_items") or []):
                parts = [f"行动项: {item.get('task', '')}"]
                if item.get("owner"):
                    parts.append(f"负责人: {item['owner']}")
                if item.get("due_date"):
                    parts.append(f"截止时间: {item['due_date']}")
                if item.get("priority"):
                    parts.append(f"优先级: {item['priority']}")
                add(f"action_items.{i}", "；".join(parts))
                add_evidence(f"action_items.{i}", item)
            for i, item in enumerate(content.get("open_questions") or []):
                add(f"open_questions.{i}", f"遗留问题: {item.get('question', '')}。背景: {item.get('context', '')}")
                add_evidence(f"open_questions.{i}", item)

        elif template == "cornell":
            add("summary", f"会议总结: {content.get('summary', '')}")
            for i, item in enumerate(content.get("notes") or []):
                add(f"notes.{i}", f"主题笔记[{item.get('topic', '')}]: {item.get('content', '')}")
                add_evidence(f"notes.{i}", item)
            for i, item in enumerate(content.get("cues") or []):
                add(f"cues.{i}", f"线索: {item.get('cue', '')}")
            for i, item in enumerate(content.get("review_questions") or []):
                add(f"review_questions.{i}", f"自测题: {item.get('question', '')} 答案: {item.get('answer', '')}")
                add_evidence(f"review_questions.{i}", item)

        elif template == "stakeholder":
            for i, item in enumerate(content.get("stakeholders") or []):
                role = item.get("role_label")
                role_text = f"（角色: {role}）" if role else ""
                add(
                    f"stakeholders.{i}",
                    f"发言人[{item.get('speaker', '')}]{role_text} 立场: {item.get('position', '')}；"
                    f"关注点: {'、'.join(item.get('concerns') or []) or '无'}；"
                    f"诉求: {'、'.join(item.get('demands') or []) or '无'}",
                )
                add_evidence(f"stakeholders.{i}", item)
            for i, item in enumerate(content.get("agreements") or []):
                add(f"agreements.{i}", f"共识: {item.get('point', '')}（参与方: {'、'.join(item.get('parties') or [])}）")
                add_evidence(f"agreements.{i}", item)
            for i, item in enumerate(content.get("disagreements") or []):
                views = "；".join(
                    f"{v.get('speaker', '')}: {v.get('view', '')}" for v in (item.get("views") or [])
                )
                resolution = item.get("resolution") or "未明确"
                add(f"disagreements.{i}", f"分歧[{item.get('issue', '')}]: {views}。结论: {resolution}")
                for j, view in enumerate(item.get("views") or []):
                    add_evidence(f"disagreements.{i}.views.{j}", view)

        elif template == "okr":
            add("review_notes", f"复盘备注: {content.get('review_notes', '')}")
            for i, obj in enumerate(content.get("objectives") or []):
                add(f"objectives.{i}.objective", f"目标: {obj.get('objective', '')}")
                for j, kr in enumerate(obj.get("key_results") or []):
                    add(
                        f"objectives.{i}.key_results.{j}",
                        f"关键结果: {kr.get('kr', '')}；进展: {kr.get('progress', '')}；"
                        f"信心指数: {kr.get('confidence', '')}/10；差距: {kr.get('gap', '')}；"
                        f"下一步: {'、'.join(kr.get('next_actions') or []) or '无'}",
                    )
                    add_evidence(f"objectives.{i}.key_results.{j}", kr)
            for i, item in enumerate(content.get("risks_blockers") or []):
                mitigation = item.get("mitigation") or "未明确"
                add(
                    f"risks_blockers.{i}",
                    f"风险: {item.get('risk', '')}；影响: {item.get('impact', '')}；应对: {mitigation}",
                )
                add_evidence(f"risks_blockers.{i}", item)

        return entries
