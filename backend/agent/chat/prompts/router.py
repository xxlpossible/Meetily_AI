"""ChatAgent - Router 分类提示词与常量（意图路由由百炼 decision-model /systemone 端点承担）。"""

ROUTER_INSTRUCTIONS = "判断用户问题属于哪类会议/知识库问答意图"

# systemone 端点 questions.intent.criteria（与 rag/retrieval.py 的 doc_type 映射联动）
ROUTER_INTENT_CRITERIA: dict[str, str] = {
    "summary": "概括/总结/主要讲了什么",
    "action": "行动项/待办/谁负责/期限",
    "topic": "某主题讨论了什么",
    "detail": "具体细节/某句话/某人说了什么",
    "multi": "跨会议跨主题综合",
}

# 兼容保留的 prompt 文本（旧调用方 / 人工调试用；实际分类不依赖 LLM 自由输出）
ROUTER_SYSTEM_PROMPT = f"""你是会议分析系统的 Router。

{ROUTER_INSTRUCTIONS}。

## intent 定义
- summary: {ROUTER_INTENT_CRITERIA['summary']}
- action:  {ROUTER_INTENT_CRITERIA['action']}
- topic:   {ROUTER_INTENT_CRITERIA['topic']}
- detail:  {ROUTER_INTENT_CRITERIA['detail']}
- multi:   {ROUTER_INTENT_CRITERIA['multi']}
"""

# Intent → query_type 兼容映射（旧字段 query_type 保留给 context_builder 日志）
INTENT_TO_QUERY_TYPE: dict[str, str] = {
    "summary": "概括性",
    "action": "行动项",
    "topic": "概括性",
    "detail": "细节性",
    "multi": "细节性",
}
