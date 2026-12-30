// ============================================================
// AI 对话 API — 会话管理 / 聊天记录 / 会中问答(NDJSON)
// ============================================================

import { request } from '../request'
import type {
  ApiResponse,
  ChatMessageListData,
  ChatScope,
  SessionListData,
  SessionListFilter,
  SessionUpdatePayload,
  TempChatRequest,
} from '../types'

/** 前端生成会话 ID（发送首条消息时后端落库） */
export function generateChatSessionId(): string {
  return `session_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`
}

export const chatApi = {
  // ==================== 会话管理 ====================

  /**
   * 获取当前用户的会话列表
   * @param pageNum 页码
   * @param pageSize 每页数量
   * @param filter 可选过滤：{ scope?, meeting_id? }（都未传返回全部）
   */
  async getSessionList(
    pageNum = 1,
    pageSize = 20,
    filter: SessionListFilter = {},
  ): Promise<SessionListData> {
    const body: Record<string, any> = { page_num: pageNum, page_size: pageSize }
    if (filter.scope) body.scope = filter.scope
    if (filter.meeting_id) body.meeting_id = filter.meeting_id
    const resp = await request.post<ApiResponse<SessionListData>>('/session/list', body)
    if (resp.data.status_code === 200) return resp.data.data
    throw new Error(resp.data.status_message)
  },

  /** 更新会话信息（session_name / meeting_ids / knowledge_ids / enable_thinking） */
  async updateSession(payload: SessionUpdatePayload): Promise<any> {
    const body: Record<string, any> = { session_id: payload.session_id }
    if (payload.session_name !== undefined) body.session_name = payload.session_name
    if (payload.meeting_ids !== undefined) body.meeting_ids = payload.meeting_ids
    if (payload.knowledge_ids !== undefined) body.knowledge_ids = payload.knowledge_ids
    if (payload.enable_thinking !== undefined) body.enable_thinking = payload.enable_thinking
    const resp = await request.post<ApiResponse<any>>('/session/update', body)
    if (resp.data.status_code === 200) return resp.data.data
    throw new Error(resp.data.status_message)
  },

  /** 删除会话（后端同步删除 ChatMessage，不再清 Chroma 记忆） */
  async deleteSession(sessionId: string): Promise<void> {
    const resp = await request.delete<ApiResponse<null>>('/session/delete', {
      params: { session_id: sessionId },
    })
    if (resp.data.status_code !== 200) throw new Error(resp.data.status_message)
  },

  // ==================== 聊天记录 ====================

  /** 获取聊天记录列表（每条含 sources 引用来源） */
  async getChatList(sessionId: string, pageNum = 1, pageSize = 50): Promise<ChatMessageListData> {
    const resp = await request.post<ApiResponse<ChatMessageListData>>(
      '/chat/list',
      { session_id: sessionId, page_num: pageNum, page_size: pageSize },
    )
    if (resp.data.status_code === 200) return resp.data.data
    throw new Error(resp.data.status_message)
  },

  /** 保存聊天记录 */
  async addChatMessage(sessionId: string, role: string, content: string, turnIndex: number): Promise<void> {
    const resp = await request.post<ApiResponse<null>>('/chat/add', {
      session_id: sessionId,
      role,
      content,
      turn_index: turnIndex,
    })
    if (resp.data.status_code !== 200) throw new Error(resp.data.status_message)
  },

  /** 更新聊天记录 */
  async updateChatMessage(chatId: number, content: string): Promise<void> {
    const resp = await request.post<ApiResponse<null>>('/chat/update', {
      chat_id: chatId,
      content,
    })
    if (resp.data.status_code !== 200) throw new Error(resp.data.status_message)
  },

  /** 删除聊天记录 */
  async deleteChatMessage(chatId: number): Promise<void> {
    const resp = await request.delete<ApiResponse<null>>('/chat/delete', {
      params: { chat_id: chatId },
    })
    if (resp.data.status_code !== 200) throw new Error(resp.data.status_message)
  },

  // ==================== 会中问答（NDJSON 流） ====================

  /**
   * 会中问答（流式，持久化默认会话）
   * 后端返回 NDJSON：
   *   {"event":"session","session_id":"..."}   首行，实际会话 ID
   *   {"delta":"token"}                        逐 token
   *   {"event":"done","sources":[...]}         完成
   *   {"status":"error","message":"..."}       异常
   */
  async tempQuestion(
    payload: TempChatRequest,
    signal?: AbortSignal,
  ): Promise<ReadableStream<Uint8Array>> {
    const token = localStorage.getItem('access_token')
    const resp = await fetch('/api/v1/chat/temp/question', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(payload),
      signal,
    })
    if (!resp.ok || !resp.body) {
      let detail = `会中问答请求失败: ${resp.status}`
      try {
        const data = await resp.json()
        if (data?.detail) detail = typeof data.detail === 'string' ? data.detail : detail
      } catch {
        // 非 JSON 响应体，使用默认错误文案
      }
      throw new Error(detail)
    }
    return resp.body
  },
}

export type { ChatScope }
