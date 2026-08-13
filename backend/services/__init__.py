"""Service exports loaded only when callers request them."""

from importlib import import_module

__all__ = [
    "stream_chat_messages",
    "MeetingManager",
    "MeetingRoom",
    "meeting_manager",
    "AUDIO_DIR",
    "MeetingCallback",
    "DashScopeASRService",
    "WebSocketCallback",
    "merge",
    "transcribe_audio",
    "ocr_image",
    "convert_to_markdown",
    "get_knowledge_type",
    "is_supported",
]

_EXPORTS = {
    "stream_chat_messages": ("services.chat_service", "stream_chat_messages"),
    "MeetingManager": ("services.meeting_service", "MeetingManager"),
    "MeetingRoom": ("services.meeting_service", "MeetingRoom"),
    "meeting_manager": ("services.meeting_service", "meeting_manager"),
    "AUDIO_DIR": ("services.meeting_service", "AUDIO_DIR"),
    "MeetingCallback": ("services.meeting_callback", "MeetingCallback"),
    "DashScopeASRService": ("services.dashscope_file_asr", "DashScopeASRService"),
    "WebSocketCallback": ("services.realtime_asr", "WebSocketCallback"),
    "merge": ("services.audio_service", "merge"),
    "transcribe_audio": ("services.media_parser", "transcribe_audio"),
    "ocr_image": ("services.media_parser", "ocr_image"),
    "convert_to_markdown": ("services.document_service", "convert_to_markdown"),
    "get_knowledge_type": ("services.document_service", "get_knowledge_type"),
    "is_supported": ("services.document_service", "is_supported"),
}


def __getattr__(name: str):
    export = _EXPORTS.get(name)
    if export is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = export
    return getattr(import_module(module_name), attribute)
