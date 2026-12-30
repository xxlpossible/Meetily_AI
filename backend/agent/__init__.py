"""Agent package exports without eagerly constructing unrelated agents."""

from agent.base import BaseAgent

__all__ = [
    "BaseAgent",
    "ChatAgent",
    "chat_agent",
    "MinutesEngine",
    "MinutesGenerationService",
]


def __getattr__(name: str):
    if name in {"ChatAgent", "chat_agent"}:
        from agent.chat.agent import ChatAgent, chat_agent

        return {
            "ChatAgent": ChatAgent,
            "chat_agent": chat_agent,
        }[name]
    if name == "MinutesEngine":
        from agent.minutes.engine import MinutesEngine

        return MinutesEngine
    if name == "MinutesGenerationService":
        from agent.minutes.service import MinutesGenerationService

        return MinutesGenerationService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
