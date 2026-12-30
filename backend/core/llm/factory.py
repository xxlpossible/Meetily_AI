"""LLM 模型工厂 —— 统一管理对话模型与决策模型的初始化。

管理的模型：
- chat_model:  统一对话/纪要模型（deepseek-v4.1-flash-1214，OpenAI 兼容）
- embeddings:  Embedding 模型（rag/embedding）
- rerank:      重排序模型（rag/rerank）

意图路由由 decision-model（百炼 /systemone 端点）承担，见 agent/chat/nodes/router.py，
不在此处初始化。
"""

from langchain.chat_models import init_chat_model

from settings import settings


class ModelFactory:
    """模型工厂 —— 惰性加载模型实例。"""

    def __init__(self):
        self._chat_model = None

    @property
    def chat_model(self):
        """统一对话/纪要模型（settings.get_llm_config()，回退 chat_model）。"""
        if self._chat_model is None:
            cfg = settings.get_llm_config()
            self._chat_model = init_chat_model(
                model=cfg.get("model"),
                model_provider="openai",
                api_key=cfg.get("api_key"),
                base_url=cfg.get("base_url"),
            )
        return self._chat_model


# 全局单例
model_factory = ModelFactory()
