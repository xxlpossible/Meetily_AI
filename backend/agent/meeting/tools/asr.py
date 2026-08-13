"""MeetingAgent - ASR 语音识别工具。"""

from langchain.tools import tool

from services.dashscope_file_asr import DashScopeASRService
from utils.formatter import Formatter


def format_asr_output(result) -> dict:
    """Convert a completed DashScope output into the graph transcript shape."""
    results = result.get("results", [])
    if not results or not results[0].get("transcription_url"):
        raise ValueError("ASR response did not contain transcription_url")

    sentences_with_time, complete_text = Formatter.format_audio_transcript(
        json_url=results[0]["transcription_url"]
    )
    return {
        "sentences_with_time": sentences_with_time,
        "complete_text": complete_text or "",
    }


def transcribe_audio_url(url: str) -> dict:
    """Deterministically transcribe one public audio URL."""
    result = DashScopeASRService().transcribe(
        file_urls=[url],
        language_hints=["zh", "en"],
        diarization_enabled=True,
    )
    return format_asr_output(result)


def build_asr_tool():
    """构建 ASR 工具 —— 将语音文件 URL 转为文字识别结果。"""

    @tool
    def asr(url: str) -> dict:
        """一个可以将语音文件的url地址转换为文字识别结果的工具

        Args:
            url: 语音文件的url下载地址
        """
        return transcribe_audio_url(url)

    return asr
