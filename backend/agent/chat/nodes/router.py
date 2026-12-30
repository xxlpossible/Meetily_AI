"""ChatAgent - Router 意图路由节点。

意图分类使用百炼 decision-model（POST {base_url}/systemone）：
    body = {"model": ..., "state": 用户问题(+最近上下文),
            "questions": {"intent": {"type": "choice", "instructions": ..., "criteria": {...}}}}
解析 answers.intent.choice；choice 不在枚举或置信度低于阈值 → 回退 "multi"；
请求超时/异常同样回退 "multi"，不阻塞问答链路。

关键词提取：jieba.analyse.extract_tags(question, topK=5)；
说话人提取：把问题中出现的参会者/说话人姓名匹配为 speaker 列表（不再用 LLM 改写）。
输出：{"router_result": {intent, keywords, speaker, confidence}, "query_type": 兼容字段}
"""

import asyncio
import json
import re

import httpx
import jieba
import jieba.analyse
from loguru import logger

from agent.chat.prompts.router import (
    INTENT_TO_QUERY_TYPE,
    ROUTER_INSTRUCTIONS,
    ROUTER_INTENT_CRITERIA,
)
from agent.chat.schemas import VALID_INTENTS, RouterOutput
from settings import settings

# decision-model 调用配置
DECISION_TIMEOUT_SECONDS = 3.0
DECISION_CONFIDENCE_THRESHOLD = 0.4
KEYWORD_TOP_K = 5
FALLBACK_INTENT = "multi"


def _build_decision_payload(question: str, context_text: str | None = None) -> dict:
    """构造 systemone 请求体。state = 用户问题（可附最近对话上下文）。"""
    state = question or ""
    if context_text and context_text.strip():
        state = f"{state}\n\n[最近对话上下文]\n{context_text.strip()[:800]}"
    return {
        "model": settings.get_decision_model_config().get("model", "decision-model"),
        "state": state,
        "questions": {
            "intent": {
                "type": "choice",
                "instructions": ROUTER_INSTRUCTIONS,
                "criteria": dict(ROUTER_INTENT_CRITERIA),
            }
        },
    }


def parse_decision_response(data: dict) -> tuple[str, float]:
    """从 systemone 响应里解析 intent 与置信度；非法/低置信度回退 multi。"""
    answers = data.get("answers") if isinstance(data, dict) else None
    intent_answer = None
    if isinstance(answers, dict):
        intent_answer = answers.get("intent")
    elif isinstance(answers, list):
        for item in answers:
            if isinstance(item, dict) and item.get("key") == "intent":
                intent_answer = item
                break

    if not isinstance(intent_answer, dict):
        return FALLBACK_INTENT, 0.0

    choice = intent_answer.get("choice")
    if isinstance(choice, dict):
        choice = choice.get("value") or choice.get("choice") or choice.get("label")
    if not isinstance(choice, str) or choice not in VALID_INTENTS:
        return FALLBACK_INTENT, 0.0

    try:
        confidence = float(intent_answer.get("confidence", 0.0) or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence < DECISION_CONFIDENCE_THRESHOLD:
        return FALLBACK_INTENT, confidence
    return choice, confidence


async def classify_intent(
    question: str,
    *,
    context_text: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[str, float]:
    """调用 decision-model /systemone 做意图分类；任何异常回退 multi。"""
    try:
        cfg = settings.get_decision_model_config()
        base_url = (cfg.get("base_url") or "").rstrip("/")
        api_key = cfg.get("api_key") or ""
        payload = _build_decision_payload(question, context_text)
        url = f"{base_url}/systemone"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

        if client is not None:
            resp = await asyncio.wait_for(
                client.post(url, json=payload, headers=headers),
                timeout=DECISION_TIMEOUT_SECONDS,
            )
        else:
            async with httpx.AsyncClient(timeout=DECISION_TIMEOUT_SECONDS) as own_client:
                resp = await asyncio.wait_for(
                    own_client.post(url, json=payload, headers=headers),
                    timeout=DECISION_TIMEOUT_SECONDS,
                )
        if resp.status_code != 200:
            logger.warning(f"[Router] decision-model 返回 {resp.status_code}: {resp.text[:200]}")
            return FALLBACK_INTENT, 0.0
        return parse_decision_response(resp.json())
    except asyncio.TimeoutError:
        logger.warning("[Router] decision-model 调用超时，回退 multi")
        return FALLBACK_INTENT, 0.0
    except Exception as e:  # 配置缺失 / 网络错误 / JSON 解析失败
        logger.warning(f"[Router] decision-model 调用失败，回退 multi: {e}")
        return FALLBACK_INTENT, 0.0


def extract_keywords(question: str, top_k: int = KEYWORD_TOP_K) -> list[str]:
    """jieba TF-IDF 关键词提取（失败返回空列表）。"""
    if not question or not question.strip():
        return []
    try:
        tags = jieba.analyse.extract_tags(question, topK=top_k)
        return [t for t in tags if t and t.strip()]
    except Exception as e:
        logger.warning(f"[Router] 关键词提取失败: {e}")
        return []


def extract_speakers(question: str, participant_names: list[str] | None) -> list[str]:
    """从问题文本中匹配参会者/说话人姓名（去重、保持传入顺序）。"""
    if not question or not participant_names:
        return []
    found: list[str] = []
    for name in participant_names:
        if not name or name in found:
            continue
        if name in question:
            found.append(name)
    return found


def _router_fallback(question: str) -> dict:
    """Router 兜底：关键词规则分类（decision-model 不可用时返回；保留兜底语义）。"""
    summary_kw = ["总结", "概括", "主要内容", "说了什么", "讲了什么", "结论", "共识"]
    action_kw = ["待办", "行动项", "任务", "下一步", "要做"]
    topic_kw = ["主题", "议题", "讨论了哪些", "议程"]
    detail_kw = ["具体", "为什么", "怎么", "如何", "看法", "观点", "意见"]

    intent = "detail"
    if any(k in question for k in summary_kw):
        intent = "summary"
    elif any(k in question for k in action_kw):
        intent = "action"
    elif any(k in question for k in topic_kw):
        intent = "topic"
    elif any(k in question for k in detail_kw):
        intent = "detail"
    return {
        "intent": intent,
        "speaker": [],
        "keywords": extract_keywords(question),
        "confidence": 0.5,
    }


def normalize_participant_names(names: list[str] | None) -> list[str]:
    """清洗姓名列表：去空白、去空、去重。"""
    cleaned: list[str] = []
    for n in names or []:
        if not isinstance(n, str):
            continue
        n = n.strip()
        if n and n not in cleaned:
            cleaned.append(n)
    return cleaned


def _make_router_node(participants_provider=None):
    """创建 Router 节点。

    :param participants_provider: 可选 async callable(state) -> list[str]，返回会议参会者姓名列表；
                                  为 None 时使用 state["participant_names"]。
    """

    async def _router_node(state: dict) -> dict:
        question = state.get("question", "") or ""
        session_id = state.get("session_id", "")
        # 决策模型上下文取最近一轮历史（recent_history 已排除当前提问），帮助追问意图分类
        recent_history = state.get("recent_history") or []
        context_text = None
        if recent_history:
            lines = []
            for msg in recent_history[-2:]:
                role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", "")
                content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", "")
                label = "用户" if role == "user" else "助手"
                lines.append(f"{label}: {content}")
            context_text = "\n".join(lines) if lines else None

        participant_names = state.get("participant_names") or []
        if participants_provider is not None:
            try:
                participant_names = await participants_provider(participant_names)
            except Exception as e:
                logger.warning(f"[Router] 获取参会者失败: {e}")
        names = normalize_participant_names(participant_names)

        intent, confidence = await classify_intent(question, context_text=context_text)
        keywords = extract_keywords(question)
        speaker = extract_speakers(question, names)

        router_result = RouterOutput(
            intent=intent, keywords=keywords, speaker=speaker, confidence=confidence,
        ).model_dump()

        logger.info(
            f"[Router] session={session_id}, intent={intent}, "
            f"confidence={confidence:.2f}, keywords={keywords}, speaker={speaker}"
        )
        return {
            "router_result": router_result,
            "query_type": INTENT_TO_QUERY_TYPE.get(intent, "细节性"),
        }

    return _router_node


def sanitize_queries(question: str, router_result: dict | None) -> list[str]:
    """构造检索查询列表：问题原文 + 关键词 + 说话人前缀查询（去重）。"""
    queries: list[str] = []
    question = (question or "").strip()
    if question:
        queries.append(question)
    rr = router_result or {}
    for kw in rr.get("keywords") or []:
        kw = re.sub(r"\s+", " ", str(kw)).strip()
        if kw and kw not in queries:
            queries.append(kw)
    if question:
        for sp in rr.get("speaker") or []:
            sp = str(sp).strip()
            if not sp:
                continue
            q = f"{sp} {question}"
            if q not in queries:
                queries.append(q)
    return queries
