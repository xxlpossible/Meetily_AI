"""会议号生成工具：9 位纯数字，首位非 0，全局唯一。"""
import re
import secrets

MEETING_NUMBER_PATTERN = re.compile(r"^\d{9}$")


def generate_meeting_number(meeting_dao=None) -> str | None:
    """生成 9 位数字会议号；重试多次仍冲突时返回 None（由调用方决定报错方式）。"""
    if meeting_dao is None:
        from core.database.models.meeting import MeetingDao as meeting_dao

    for _ in range(20):
        number = str(secrets.randbelow(900_000_000) + 100_000_000)
        if not meeting_dao.exists_meeting_number(number):
            return number
    return None
