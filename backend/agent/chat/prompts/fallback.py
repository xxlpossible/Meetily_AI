"""ChatAgent - 降级提示词（按新上下文结构适配：无跨会话记忆，仅有会议/知识库检索与当前会话历史）。"""

# Level 2 降级提示：未检索到会议/知识库资料，但有当前会话历史对话
FALLBACK_LEVEL_2_PROMPT = (
    "\n\n当前未检索到相关的会议或知识库资料，但有一些本会话的历史对话可供参考。"
    "请基于历史对话和你的知识尽量帮助用户。如果确实无法回答，请礼貌说明。"
)

# Level 3 降级提示：既无检索资料也无历史对话
FALLBACK_LEVEL_3_PROMPT = (
    "\n\n当前没有检索到可用的会议记录、实时转录或知识库资料。"
    "请告知用户：暂时没有可供查询的会议记录或资料，请确认已选择会议/知识库，或等待会议产生转录内容后再试。"
)

# Level 1 用户通知
LEVEL_1_USER_NOTICE = "未检索到相关会议记录，以下基于已有对话记录为您作答："

# Level 2 用户通知
LEVEL_2_USER_NOTICE = "当前没有可查询的会议记录或资料，请先选择会议或等待会议产生转录内容。"


def determine_fallback_level(
    has_meeting: bool,
    has_kb: bool,
    has_history: bool,
) -> tuple[int, str | None]:
    """
    根据上下文可用性确定降级等级和用户提示语。

    Returns:
        (fallback_level, user_notice | None)
        fallback_level: 0=完整(会议+知识库), 1=部分(仅会议或仅知识库),
                        2=仅当前会话历史, 3=无资料且无历史
    """
    if has_meeting or has_kb:
        if has_meeting and has_kb:
            return 0, None
        return 1, None
    if has_history:
        return 2, LEVEL_1_USER_NOTICE
    return 3, LEVEL_2_USER_NOTICE
