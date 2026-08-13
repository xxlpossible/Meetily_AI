"""Agent package exports without eagerly constructing unrelated agents."""

from agent.base import BaseAgent

__all__ = [
    "BaseAgent",
    "ChatAgent",
    "chat_agent",
    "retrieval_pipeline",
    "MeetingAgent",
]


def __getattr__(name: str):
    if name in {"ChatAgent", "chat_agent", "retrieval_pipeline"}:
        from agent.chat.agent import ChatAgent, chat_agent, retrieval_pipeline

        return {
            "ChatAgent": ChatAgent,
            "chat_agent": chat_agent,
            "retrieval_pipeline": retrieval_pipeline,
        }[name]
    if name == "MeetingAgent":
        from agent.meeting.agent import MeetingAgent

        return MeetingAgent
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
