// ============================================================
// API 类型定义 — 对齐后端 FastAPI 接口
// ============================================================

/** 后端统一响应格式 */
export interface ApiResponse<T = any> {
  status_code: number
  status_message: string
  data: T
}

/** 双 Token 数据 */
export interface TokenData {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
}

/** 用户信息 */
export interface UserInfo {
  id: number
  username: string
}

// ---- 认证 ----
export interface LoginRequest {
  username: string
  password: string
}

export interface RegisterRequest {
  username: string
  password: string
  confirmPassword: string
}

/** 当前用户资料 */
export interface UserProfile {
  id: number
  username: string
  /** 头像地址（OSS 公共 URL 或 base64 data URL） */
  avatar: string | null
  /** 脱敏后的手机号（如 138****8000），未绑定时为空字符串 */
  phone_number?: string
  /** 是否已绑定手机号 */
  phone_bound?: boolean
}

/** 更新用户资料请求（仅用户名；头像通过 POST /user/avatar 单独上传） */
export interface UpdateProfileRequest {
  username?: string
  avatar?: string
}

/** 修改密码请求 */
export interface ChangePasswordRequest {
  old_password: string
  new_password: string
  confirm_password: string
}

// ---- 会议 ----
/** 会议状态枚举 */
export const MeetingStatus = {
  ACTIVE: 0,           // 会议正在进行中
  END_AND_ANALYZE: 1,  // 会议结束，后台解析中
  FINISH: 2,           // 内容解析完成
  ERROR: -1,           // 会议解析异常
} as const

/** 会议纪要模板标识（与后端 MinutesTemplate 一致） */
export type MinutesTemplate = 'drucker' | 'cornell' | 'stakeholder' | 'okr'

/** 纪要生成状态 */
export type MinutesStatus = 'generating' | 'complete' | 'error'

export interface MeetingItem {
  id: string
  meeting_name: string
  /** 9 位数字会议号（历史会议可能为空） */
  meeting_number?: string | null
  host_user_id: number
  status: number // 0进行中 1结束解析中 2解析完成 -1异常
  task_id: string | null
  /** 会议纪要模板 */
  template: MinutesTemplate
  create_time: string | null
  /** 会议时长（秒） */
  duration_seconds?: number | null
  /** 会议来源：realtime 实时语音会议 / upload 上传文件识别 */
  source?: 'realtime' | 'upload' | null
}

export interface MeetingListData {
  data: MeetingItem[]
  total: number
}

/** 会议状态分布统计（GET /meeting/statistics） */
export interface MeetingStatisticsData {
  total: number      // 会议总数
  active: number     // 会议进行中（ACTIVE=0）
  analyzing: number  // 解析中（END_AND_ANALYZE=1）
  finished: number   // 解析完成（FINISH=2）
  error: number      // 解析异常（ERROR=-1）
}

export interface Participant {
  id: number
  name: string
  avatar?: string | null
}

export interface CreateMeetingData {
  meeting_id: string
  meeting_number: string
  meeting_name: string
  host_user_id: number
  template: MinutesTemplate
}

export interface JoinMeetingData {
  meeting_id: string
  meeting_number?: string | null
  meeting_name: string
  host_user_id: number
  is_host: boolean
  participants: Participant[]
  /** 会议进行中暂存的笔记（可选） */
  note?: string | null
}

/** WebRTC ICE 服务配置（由后端按部署环境动态下发） */
export interface MeetingIceServer {
  urls: string | string[]
  username?: string
  credential?: string
}

export interface MeetingIceServersData {
  iceServers: MeetingIceServer[]
  iceTransportPolicy?: 'all' | 'relay'
}

// ---- 转写/录音（旧版音频转写列表类型，保留供 audio 模块使用） ----
export interface TranscriptionItem {
  id: string
  task_name: string | null
  user_ids: number[]
  status: number // 0进行中 1完成 -1失败
  file_url: string | null
  create_time: string | null
}

export interface TranscriptionListData {
  data: TranscriptionItem[]
  total: number
}

export interface TaskStatusItem {
  id: string
  status: number
  result: any
}

// ---- 会议状态轮询 ----
export interface MeetingStatusItem {
  meeting_id: string
  meeting_name: string
  status: number
  status_label: string
  task_id: string | null
  template: MinutesTemplate
}

// ---- 会议解析结果 ----
/** 字词级时间戳 */
export interface TranscriptWordTimestamp {
  text: string
  begin_ms: number
  end_ms: number
}

/** 转录句（会议结束后事实源 transcript_segment） */
export interface TranscriptSegment {
  sequence: number
  speaker_id: string | number | null
  speaker_name: string | null
  text: string
  start_ms: number | null
  end_ms: number | null
  word_timestamps?: TranscriptWordTimestamp[] | null
}

/** 纪要结构化内容（四模板 schema 见 backend/agent/minutes/schemas.py） */
export interface DruckerDecision {
  decision: string
  rationale: string
  evidence_segment_ids: number[]
}

export interface DruckerActionItem {
  task: string
  owner: string | null
  due_date: string | null
  priority: 'high' | 'medium' | 'low' | null
  evidence_segment_ids: number[]
}

export interface DruckerOpenQuestion {
  question: string
  context: string
  evidence_segment_ids: number[]
}

export interface DruckerMinutesContent {
  meeting_purpose: string
  decisions: DruckerDecision[]
  action_items: DruckerActionItem[]
  open_questions: DruckerOpenQuestion[]
  next_steps: string
  uncertainties: string[]
}

export interface CornellCue {
  cue: string
  note_refs: number[]
}

export interface CornellNote {
  topic: string
  content: string
  evidence_segment_ids: number[]
}

export interface CornellReviewQuestion {
  question: string
  answer: string
  evidence_segment_ids: number[]
}

export interface CornellMinutesContent {
  cues: CornellCue[]
  notes: CornellNote[]
  summary: string
  review_questions: CornellReviewQuestion[]
  uncertainties: string[]
}

export interface StakeholderProfile {
  speaker: string
  role_label: string | null
  position: string
  concerns: string[]
  demands: string[]
  evidence_segment_ids: number[]
}

export interface StakeholderAgreement {
  point: string
  parties: string[]
  evidence_segment_ids: number[]
}

export interface StakeholderView {
  speaker: string
  view: string
  evidence_segment_ids: number[]
}

export interface StakeholderDisagreement {
  issue: string
  views: StakeholderView[]
  resolution: string | null
}

export interface StakeholderMinutesContent {
  stakeholders: StakeholderProfile[]
  agreements: StakeholderAgreement[]
  disagreements: StakeholderDisagreement[]
  uncertainties: string[]
}

export interface OkrKeyResult {
  kr: string
  progress: string
  confidence: number
  gap: string
  next_actions: string[]
  evidence_segment_ids: number[]
}

export interface OkrObjective {
  objective: string
  key_results: OkrKeyResult[]
}

export interface OkrRiskBlocker {
  risk: string
  impact: string
  mitigation: string | null
  evidence_segment_ids: number[]
}

export interface OkrMinutesContent {
  objectives: OkrObjective[]
  risks_blockers: OkrRiskBlocker[]
  review_notes: string
  uncertainties: string[]
}

/** 按模板分发的纪要内容联合类型 */
export type MinutesContent =
  | DruckerMinutesContent
  | CornellMinutesContent
  | StakeholderMinutesContent
  | OkrMinutesContent

/** 一条纪要记录 */
export interface Minutes {
  id: string
  meeting_id: string
  template: MinutesTemplate
  template_label: string
  version: number
  content: Record<string, any> | null
  status: MinutesStatus
  is_generating?: boolean
  error_message: string | null
  model: string | null
  create_time: string | null
  update_time: string | null
}

export interface MeetingResultData {
  meeting_id: string
  meeting_name: string
  task_id: string
  task_name: string | null
  status: number
  template: MinutesTemplate
  minutes: Minutes | null
  segments: TranscriptSegment[]
  sentences_with_time: string[]
  file_url: string | null
  note: string | null
  error_message: string | null
  create_time: string | null
  update_time: string | null
}

// ---- 纪要接口 ----
export interface MinutesTemplateOption {
  value: MinutesTemplate
  label: string
}

export interface MinutesVersionItem {
  id: string
  template: MinutesTemplate
  template_label: string
  version: number
  status: MinutesStatus
  error_message: string | null
  create_time: string | null
}

export interface MeetingMinutesData {
  meeting_id: string
  meeting_template: MinutesTemplate
  templates: MinutesTemplateOption[]
  current: Minutes | null
  versions: MinutesVersionItem[]
}

// ---- 知识库 ----
export interface KnowledgeItem {
  id: string
  name: string
  description: string | null
  creater?: number
  /** 创建人用户名 */
  creater_name?: string | null
  /** 知识库下的文件数量 */
  file_count?: number
  user_ids?: number[]
  accept_users?: number[]
  create_time: string | null
  update_time: string | null
}

/** 知识库详情 */
export interface KnowledgeDetail {
  id: string
  name: string
  description: string | null
  creater: number
  accept_users: number[]
  create_time: string | null
  update_time: string | null
}

/** 用户列表项 */
export interface UserListItem {
  id: number
  username: string
}

/** 用户列表数据 */
export interface UserListData {
  items: UserListItem[]
  total: number
}

export interface KnowledgeListData {
  items: KnowledgeItem[]
  total: number
  page_num: number
  page_size: number
}

export interface KnowledgeFileItem {
  id: string
  knowledge_id: string
  file_name: string
  /** 文件后缀名（后端统一记录为小写，含点，如 .pdf） */
  suffix?: string | null
  type: number // 0文本 1音频 2图片
  state: number // 0解析中 1成功 2失败
  fail_reason: string | null
  chunks_counts: number | null
  create_time: string | null
}

export interface FileStateData {
  file_id: string
  file_name: string
  knowledge_id: string
  state: number
  fail_reason: string | null
  chunks_counts: number | null
}

export interface UploadFileData {
  msg: string
  file_id: string
  knowledge_id: string
  state: number
}

// ---- AI 对话（Session-based）----

/** 对话场景：global 对话页 / meeting_live 会中 / meeting_minutes 纪要页 */
export type ChatScope = 'global' | 'meeting_live' | 'meeting_minutes'

/** 引用来源（assistant 消息 sources 项，后端结构化检索结果） */
export interface ChatSource {
  source_type: 'meeting_segment' | 'kb_chunk'
  id: string
  /** 引用文本摘要（≤240 字符） */
  text?: string
  score?: number
  // —— 会议来源 ——
  meeting_id?: string
  segment_id?: number
  speaker_name?: string
  start_ms?: number
  end_ms?: number
  doc_type?: 'sentence' | 'turn_block' | 'minutes_field' | string
  block_index?: number
  segment_start?: number
  segment_end?: number
  minutes_id?: string
  template?: string
  field_path?: string
  // —— 知识库来源 ——
  knowledge_id?: string
  file_id?: string
  heading_path?: string
  parent_id?: string
  chunk_index?: number
}

/** AI 对话会话 */
export interface ChatSession {
  session_id: string
  session_name: string | null
  scope: ChatScope
  meeting_id: string | null
  is_default: boolean
  enable_thinking: boolean
  meeting_ids: string[]
  knowledge_ids: string[]
  user_id: number
  create_time: string | null
  update_time: string | null
}

/** 会话列表查询过滤 */
export interface SessionListFilter {
  scope?: ChatScope | null
  meeting_id?: string | null
}

/** 会话更新请求体 */
export interface SessionUpdatePayload {
  session_id: string
  session_name?: string | null
  meeting_ids?: string[]
  knowledge_ids?: string[]
  enable_thinking?: boolean
}

/** 会话列表响应 */
export interface SessionListData {
  items: ChatSession[]
  total: number
  page_num: number
  page_size: number
}

/** 聊天记录 */
export interface ChatMessageItem {
  chat_id: number
  session_id: string
  role: 'user' | 'assistant'
  content: string
  turn_index: number
  user_id: number
  /** 引用来源（assistant 消息） */
  sources?: ChatSource[] | null
  create_time: string | null
  update_time?: string | null
}

/** 聊天记录列表响应 */
export interface ChatMessageListData {
  items: ChatMessageItem[]
  total: number
  session_id: string
}

/** SSE 流式聊天请求体（POST /chat/sse/chat） */
export interface SSEChatRequest {
  question: string
  session_id: string
  scope: ChatScope
  meeting_id?: string | null
  meeting_ids?: string[]
  knowledge_ids?: string[]
  enable_thinking?: boolean
}

/** SSE 事件数据（事件名与 data.status 一致） */
export interface SSEChatMessage {
  status: 'start' | 'streaming' | 'done' | 'error'
  text?: string
  question?: string
  session_id?: string
  message?: string
  partial?: string
  sources?: ChatSource[]
}

/** 会中问答请求体（POST /chat/temp/question，NDJSON 流） */
export interface TempChatRequest {
  meeting_id: string
  question: string
  knowledge_ids?: string[]
  session_id?: string
  enable_thinking?: boolean
  /** 客户端消息 ID（重试时复用同一值，后端据此避免重复落库用户消息） */
  client_msg_id?: string
}

/** 会中问答 NDJSON 事件 */
export interface TempChatEvent {
  event?: 'session' | 'done'
  session_id?: string
  delta?: string
  sources?: ChatSource[]
  status?: string
  message?: string
  /** 兼容旧错误字段 */
  error?: string
}

/** WebSocket 流式对话消息（S→C，旧协议保留类型） */
export interface ChatWSMessage {
  status: 'start' | 'streaming' | 'done' | 'error'
  text?: string
  question?: string
  message?: string
  partial?: string
  sources?: ChatSource[]
}

/** 会议 WS 消息类型 */
export type MeetingWSMessageType =
  | 'meeting_state'
  | 'transcript'
  | 'signal'
  | 'participants_list'
  | 'participant_joined'
  | 'participant_left'
  | 'speech_started'
  | 'speech_stopped'
  | 'meeting_ended'

export interface TranscriptMessage {
  type: 'transcript'
  sequence?: number
  /** 后端发 int user_id；历史/离线句的 speaker_id 也可能是字符串 */
  speaker_id: number | string
  speaker_name: string
  text: string
  elapsed_seconds?: number
  /** 相对会议时间轴的开始毫秒（最终句与中间结果均有） */
  start_ms?: number | null
  /** 结束毫秒（中间结果可能为 null） */
  end_ms?: number | null
  /** 字词级时间戳（仅最终句） */
  word_timestamps?: TranscriptWordTimestamp[] | null
  is_final: boolean
}

export interface MeetingStateMessage {
  type: 'meeting_state'
  started_at: number
  elapsed_seconds: number
  transcripts: TranscriptMessage[]
  has_more_transcripts: boolean
}

export interface TranscriptHistoryPage {
  items: TranscriptMessage[]
  has_more: boolean
}

export interface SignalMessage {
  type: 'signal'
  from: number
  from_name?: string
  signal_type: 'offer' | 'answer' | 'ice'
  data: any
}

export interface ParticipantsListMessage {
  type: 'participants_list'
  participants: Participant[]
}

export interface ParticipantJoinedMessage {
  type: 'participant_joined'
  user: Participant
}

export interface ParticipantLeftMessage {
  type: 'participant_left'
  user: Participant
}

export interface SpeechMessage {
  type: 'speech_started' | 'speech_stopped'
  speaker_id: number
}

export interface MeetingEndedMessage {
  type: 'meeting_ended'
  meeting_id: string
  task_id: string | null
}
