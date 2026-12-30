from http import HTTPStatus

import dashscope
from dashscope.audio.asr import Transcription
from loguru import logger

from settings import settings
from utils.formatter import Formatter


def parse_asr_sentences(result: dict) -> dict:
    """把 DashScope 文件 ASR 完成输出解析为结构化句子。

    返回 {"segments": [{speaker, begin_ms, end_ms, text}], "sentences_with_time": [...], "complete_text": str}。
    """
    results = result.get("results", [])
    if not results or not results[0].get("transcription_url"):
        raise ValueError("ASR response did not contain transcription_url")
    sentences, complete_text = Formatter.load_sentences(
        json_url=results[0]["transcription_url"]
    )
    segments = [
        {
            "speaker": item.get("speaker") or "Speaker_0",
            "begin_ms": int(item.get("begin_time") or 0),
            "end_ms": int(item.get("end_time") or 0),
            "text": (item.get("text") or "").strip(),
        }
        for item in sentences
        if (item.get("text") or "").strip()
    ]
    sentences_with_time = [
        f"[ {Formatter._ms_to_min_sec(item['begin_ms'])} ~ "
        f"{Formatter._ms_to_min_sec(item['end_ms'])} ] "
        f"{item['speaker']} : {item['text']}"
        for item in segments
    ]
    return {
        "segments": segments,
        "sentences_with_time": sentences_with_time,
        "complete_text": complete_text or "",
    }


def format_asr_output(result: dict) -> dict:
    """Convert a completed DashScope output into transcript shape (兼容旧调用)。"""
    parsed = parse_asr_sentences(result)
    return {
        "sentences_with_time": parsed["sentences_with_time"],
        "complete_text": parsed["complete_text"],
    }


def transcribe_audio_url(url: str) -> dict:
    """Deterministically transcribe one public audio URL."""
    result = DashScopeASRService().transcribe(
        file_urls=[url],
        language_hints=["zh", "en"],
        diarization_enabled=True,
    )
    return format_asr_output(result)


class DashScopeASRService:
    """
    DashScope 语音识别服务封装
    支持异步调用 + 自动等待任务完成 + 错误处理
    """

    def __init__(self):
        dashscope_config = settings.get_dashscope_config()
        api_key = dashscope_config.get("api_key")
        base_url = dashscope_config.get('base_url')
        if not api_key:
            raise ValueError("❌ 未配置 DashScope API Key！")

        dashscope.api_key = api_key
        dashscope.base_http_api_url = base_url

    def transcribe(
        self,
        file_urls: list[str],
        language_hints: list[str] | None = None,
        diarization_enabled: bool = True,
        timestamp_alignment_enabled: bool = False,
        model: str = "paraformer-v2",
    ) -> dict:
        """
        调用 DashScope 异步语音识别 API，返回识别结果字典

        :param file_urls: 语音文件的公网URL列表
        :param language_hints: 语言提示（如 ['zh', 'en']）
        :param diarization_enabled: 是否启用说话人分离
        :param timestamp_alignment_enabled: 是否返回时间戳
        :param model: 语音识别模型
        :return: 识别结果 dict
        """
        task_id = self.submit(
            file_urls=file_urls,
            language_hints=language_hints,
            diarization_enabled=diarization_enabled,
            timestamp_alignment_enabled=timestamp_alignment_enabled,
            model=model,
        )

        transcribe_response = Transcription.wait(task=task_id, wait_timeout=600)
        if transcribe_response.status_code == HTTPStatus.OK:
            logger.info("✅ 转录完成！")
            return transcribe_response.output
        raise Exception(
            f"❌ 转录失败: {transcribe_response.status_code}, {transcribe_response.message}"
        )

    def submit(
        self,
        *,
        file_urls: list[str],
        language_hints: list[str] | None = None,
        diarization_enabled: bool = True,
        timestamp_alignment_enabled: bool = False,
        model: str = "paraformer-v2",
    ) -> str:
        """Submit file ASR and return immediately with the provider task id."""
        logger.info("语音转译任务提交！")
        response = Transcription.async_call(
            model=model,
            file_urls=file_urls,
            language_hints=language_hints,
            timestamp_alignment_enabled=timestamp_alignment_enabled,
            diarization_enabled=diarization_enabled,
        )
        if response.status_code != HTTPStatus.OK:
            raise Exception(f"❌ 转录提交失败: {response.status_code}, {response.message}")
        return response.output.task_id

    def fetch(self, task_id: str):
        """Fetch one ASR status snapshot without waiting for completion."""
        response = Transcription.fetch(task=task_id)
        if response.status_code != HTTPStatus.OK:
            raise Exception(f"❌ 转录查询失败: {response.status_code}, {response.message}")
        return response.output


# if __name__ == "__main__":
#     # 示例使用
#     service = DashScopeASRService()
#     url = TmpFilesUploader.upload_from_url(
#         file_url="http://127.0.0.1:9001/api/v1/download-shared-object/aHR0cDovLzEyNy4wLjAuMTo5MDAwL29yaWdpbmFsLWF1ZGlvL2F1ZGlvLTAud2F2P1gtQW16LUFsZ29yaXRobT1BV1M0LUhNQUMtU0hBMjU2JlgtQW16LUNyZWRlbnRpYWw9WjdIUEVFQlowOEdPQ0RCRVNIVlIlMkYyMDI1MTEwOSUyRnVzLWVhc3QtMSUyRnMzJTJGYXdzNF9yZXF1ZXN0JlgtQW16LURhdGU9MjAyNTExMDlUMDc0ODI3WiZYLUFtei1FeHBpcmVzPTQzMjAwJlgtQW16LVNlY3VyaXR5LVRva2VuPWV5SmhiR2NpT2lKSVV6VXhNaUlzSW5SNWNDSTZJa3BYVkNKOS5leUpoWTJObGMzTkxaWGtpT2lKYU4waFFSVVZDV2pBNFIwOURSRUpGVTBoV1VpSXNJbVY0Y0NJNk1UYzJNamN4TVRZek9Td2ljR0Z5Wlc1MElqb2liV2x1YVc5aFpHMXBiaUo5LkZFZlhqd0hfOWR2NG9Fd3czTldIMFAtQk5RbUVrZEcxVm5TWWJUd1ZFT1lZRVE5UHp0ZkIweXMtNEx2VnRENFJZbGR5TTZyb1VhLWVTa2FlTzJfTjd3JlgtQW16LVNpZ25lZEhlYWRlcnM9aG9zdCZ2ZXJzaW9uSWQ9bnVsbCZYLUFtei1TaWduYXR1cmU9ZjJmMDc0YmQyMzIxNmQ2NDgxNWJhZTA4NWQ5YTA0ZWZmZGIwOTVjNDM3ZDk4ZmE5MzhiZTczMmVhOWMxNGE4Yw"
#     )
#
#     result = service.transcribe(
#         file_urls=[
#             "http://tmpfiles.org/dl/7623294/temp_audio_file.wav"
#         ],
#         language_hints=["zh", "en"],
#         diarization_enabled=True,
#     )
#
#     print(json.dumps(result, indent=4, ensure_ascii=False))
