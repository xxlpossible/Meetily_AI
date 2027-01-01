"""API 请求/响应 Schema（从 database/schemas/schema.py 提取，不含 TranscriptionQueryVo）。"""

import re

from pydantic import field_validator
from sqlmodel import Field, SQLModel

# 用户名（昵称）：3-20 位，仅含字母、数字、下划线，可以字母或数字开头，不能以下划线开头
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_]{2,19}$")
USERNAME_RULE_MESSAGE = "用户名 3-20 位，仅含字母、数字、下划线，不以下划线开头"


class UserQA(SQLModel):
    task_id: str | None = Field(default=None)
    question: str | None = Field(default=None)
    history: list[str] | None = Field(default=None)


class UserTempQA(SQLModel):
    """会中问答请求体（/chat/temp/question）。

    新契约：meeting_id 必填，question 为问题；session_id 可选（不传由服务端生成并
    在首个事件 {"event":"session","session_id":"..."} 返回）。
    旧字段 text / history 保留仅为兼容老前端请求体，服务端不再使用。
    """
    meeting_id: str | None = Field(default=None, description="当前会议ID")
    question: str | None = Field(default=None)
    session_id: str | None = Field(default=None, description="可选：前端已创建的会中默认会话ID")
    # 可选：会中对话选择的用户知识库 ID 列表
    knowledge_ids: list[str] | None = Field(default=None)
    enable_thinking: bool | None = Field(default=None, description="是否开启深度思考（None=保持会话原值）")
    client_msg_id: str | None = Field(default=None, description="可选：前端消息ID（重试时携带相同值可避免重复落库用户消息）")
    # —— 兼容旧字段（忽略）——
    text: str | None = Field(default=None)
    history: list[str] | None = Field(default=None)


class ChatMessageQuery(SQLModel):
    """聊天记录列表查询请求体"""
    session_id: str | None = Field(default=None, description="会话ID")
    page_size: int | None = Field(default=10, description="每页数量")
    page_num: int | None = Field(default=1, description="页码")


class ChatMessageAdd(SQLModel):
    """添加聊天记录请求体 - 单条消息"""
    session_id: str | None = Field(default=None, description="会话ID")
    role: str | None = Field(default=None, description="消息角色: user / assistant")
    content: str | None = Field(default=None, description="消息内容")
    turn_index: int | None = Field(default=0, description="会话内轮次序号")
    user_id: int | None = Field(default=None)


class ChatSSERequest(SQLModel):
    """SSE 流式聊天请求体。

    scope: global（全局，默认）| meeting_live（会中）| meeting_minutes（纪要页）。
    知识库按 knowledge_ids 是否非空决定是否检索（need_kb 已移除）。
    """
    question: str = Field(..., description="用户问题")
    session_id: str = Field(..., description="会话ID")
    scope: str = Field(default="global", description="会话场景 global/meeting_live/meeting_minutes")
    meeting_id: str | None = Field(default=None, description="单会议场景绑定的会议ID")
    meeting_ids: list[str] | None = Field(default=None, description="会议ID列表（≤5）")
    knowledge_ids: list[str] | None = Field(default=None, description="知识库ID列表（≤5）")
    enable_thinking: bool = Field(default=False, description="是否开启深度思考")
    client_msg_id: str | None = Field(default=None, description="可选：前端消息ID（重试时携带相同值可避免重复落库用户消息）")


class ChatMessageUpdate(SQLModel):
    """更新聊天记录请求体"""
    content: str | None = Field(default=None, description="消息内容")
    chat_id: int | None = Field(default=None, description="聊天记录ID")


class TransUpdate(SQLModel):
    task_name: str | None = None
    task_id: str | None = None
    note: str | None = None


class UserLogin(SQLModel):
    username: str | None = Field(default=None, description="用户名")
    password: str | None = Field(default=None, description="密码")

    @field_validator("username", "password")
    @classmethod
    def not_blank(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("用户名和密码不能为空")
        return v


class UserRegister(SQLModel):
    username: str | None = Field(default=None, description="用户名")
    password: str | None = Field(default=None, description="密码")
    confirmPassword: str | None = Field(default=None, description="确认密码")

    @field_validator("username")
    @classmethod
    def validate_username(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("用户名不能为空")
        v = str(v).strip()
        if not USERNAME_PATTERN.match(v):
            raise ValueError(USERNAME_RULE_MESSAGE)
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("密码不能为空")
        v = str(v)
        if len(v) < 8 or len(v) > 20:
            raise ValueError("密码长度需为 8-20 位")
        if not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
            raise ValueError("密码必须同时包含字母和数字")
        return v

    @field_validator("confirmPassword")
    @classmethod
    def confirm_not_blank(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("确认密码不能为空")
        return v


class RefreshTokenRequest(SQLModel):
    """Token 刷新请求体"""
    refresh_token: str = Field(description="登录时签发的 Refresh Token")


class UserProfileUpdate(SQLModel):
    """更新用户资料请求体（用户名）"""
    username: str | None = Field(default=None, description="新用户名")

    @field_validator("username")
    @classmethod
    def validate_username(cls, v):
        if v is None:
            return v
        v = str(v).strip()
        if not v:
            raise ValueError("用户名不能为空")
        if not USERNAME_PATTERN.match(v):
            raise ValueError(USERNAME_RULE_MESSAGE)
        return v


class PasswordChange(SQLModel):
    """修改密码请求体"""
    old_password: str | None = Field(default=None, description="原密码")
    new_password: str | None = Field(default=None, description="新密码")
    confirm_password: str | None = Field(default=None, description="确认新密码")

    @field_validator("old_password")
    @classmethod
    def old_not_blank(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("原密码不能为空")
        return v

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("新密码不能为空")
        v = str(v)
        if len(v) < 8 or len(v) > 20:
            raise ValueError("新密码长度需为 8-20 位")
        if not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
            raise ValueError("新密码必须同时包含字母和数字")
        return v

    @field_validator("confirm_password")
    @classmethod
    def confirm_not_blank(cls, v):
        if v is None or not str(v).strip():
            raise ValueError("确认新密码不能为空")
        return v


class KnowledgeCreate(SQLModel):
    """创建知识库请求体"""
    name: str = Field(min_length=1, max_length=128, description="知识库名称")
    description: str | None = Field(default=None, max_length=500, description="知识库描述")
    accept_users: list[int] | None = Field(default=None, description="有权限访问该知识库的用户ID列表，默认只有创建者有权限")


class KnowledgeUpdate(SQLModel):
    """更新知识库请求体"""
    knowledge_id: str = Field(..., description="知识库ID")
    name: str | None = Field(default=None, min_length=1, max_length=128, description="知识库名称")
    description: str | None = Field(default=None, max_length=500, description="知识库描述")
    accept_users: list[int] | None = Field(default=None, description="有权限访问该知识库的用户ID列表（全量替换，创建者不存入）")


class KnowledgeQuery(SQLModel):
    """知识库列表查询请求体"""
    page_num: int = Field(default=1, ge=1, description="页码")
    page_size: int = Field(default=10, ge=1, le=100, description="每页数量")
    name: str | None = Field(default=None, description="按名称模糊搜索（可选）")


class KnowledgeDelete(SQLModel):
    """知识库删除请求体"""
    knowledge_id: str = Field(..., description="要删除的知识库ID")
