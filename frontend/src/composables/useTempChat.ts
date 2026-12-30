// ============================================================
// useTempChat — 会中问答（NDJSON 流，POST /api/v1/chat/temp/question）
// 协议：首行 {"event":"session","session_id":"..."}
//       {"delta":"token"} / {"event":"done","sources":[...]} / {"status":"error","message":"..."}
// 后端按 meeting_id 自动 get_or_create_default_live（持久化默认会话），
// 前端只需传 meeting_id + question + knowledge_ids + session_id? + enable_thinking。
// ============================================================

import { ref } from 'vue'
import { chatApi } from '@/api'
import type { ChatSource, TempChatEvent } from '@/api/types'

export interface TempChatAskOptions {
  meetingId: string
  question: string
  knowledgeIds?: string[]
  /** 可选：前端已知的会话 ID（会中默认会话）；未传由服务端生成并首行返回 */
  sessionId?: string | null
  /** 客户端消息 ID（重试时复用同一值，后端据此避免重复落库用户消息） */
  clientMsgId?: string
  enableThinking?: boolean
  onToken?: (text: string) => void
  /** 收到首行 session 事件（服务端实际使用的默认会话 ID） */
  onSession?: (sessionId: string) => void
  /** 流正常结束（附 sources 引用来源） */
  onDone?: (sources: ChatSource[]) => void
  onError?: (message: string) => void
}

export interface TempChatAskResult {
  answer: string
  sources: ChatSource[]
  sessionId: string | null
}

export function useTempChat() {
  const streaming = ref(false)
  const currentReply = ref('')
  const error = ref<string | null>(null)
  /** 服务端返回的实际会话 ID（会中默认会话） */
  const sessionId = ref<string | null>(null)

  let abortController: AbortController | null = null
  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null

  /** 处理单行 NDJSON 事件 */
  function handleEventLine(
    line: string,
    state: { full: string; sources: ChatSource[]; finished: boolean; sectionId: string | null },
    options: TempChatAskOptions,
  ): void {
    const data = JSON.parse(line) as TempChatEvent
    if (data.event === 'session' && data.session_id) {
      state.sectionId = data.session_id
      sessionId.value = data.session_id
      options.onSession?.(data.session_id)
      return
    }
    if (typeof data.delta === 'string' && data.delta) {
      state.full += data.delta
      currentReply.value = state.full
      options.onToken?.(data.delta)
      return
    }
    if (data.event === 'done') {
      state.sources = data.sources || []
      state.finished = true
      return
    }
    if (data.status === 'error' || data.error) {
      throw new Error(data.message || data.error || '对话失败')
    }
  }

  /**
   * 发起会中问答
   */
  async function ask(options: TempChatAskOptions): Promise<TempChatAskResult> {
    streaming.value = true
    error.value = null
    currentReply.value = ''
    const state: { full: string; sources: ChatSource[]; finished: boolean; sectionId: string | null } = {
      full: '',
      sources: [],
      finished: false,
      sectionId: null,
    }
    abortController = new AbortController()

    try {
      const stream = await chatApi.tempQuestion(
        {
          meeting_id: options.meetingId,
          question: options.question,
          knowledge_ids: options.knowledgeIds || [],
          ...(options.sessionId ? { session_id: options.sessionId } : {}),
          enable_thinking: !!options.enableThinking,
          ...(options.clientMsgId ? { client_msg_id: options.clientMsgId } : {}),
        },
        abortController.signal,
      )
      reader = stream.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() || ''

        for (const rawLine of lines) {
          const line = rawLine.trim()
          if (!line) continue
          try {
            handleEventLine(line, state, options)
          } catch (parseErr: any) {
            // JSON 解析失败忽略；显式错误信息向上抛
            if (parseErr instanceof Error && parseErr.message && parseErr.message !== 'Unexpected end of JSON input') {
              throw parseErr
            }
          }
        }
        if (state.finished) break
      }

      // 处理尾部最后一行（后端最后一行也可能没有换行符）
      if (!state.finished && buffer.trim()) {
        try {
          handleEventLine(buffer.trim(), state, options)
        } catch {
          // 忽略解析失败
        }
      }

      reader = null
      streaming.value = false
      options.onDone?.(state.sources)
      return { answer: state.full, sources: state.sources, sessionId: state.sectionId }
    } catch (e: any) {
      reader = null
      if (e?.name === 'AbortError') {
        streaming.value = false
        return { answer: state.full, sources: state.sources, sessionId: state.sectionId }
      }
      const message = e?.message || '对话失败'
      error.value = message
      streaming.value = false
      options.onError?.(message)
      return { answer: state.full, sources: state.sources, sessionId: state.sectionId }
    }
  }

  /** 中止当前流式输出 */
  function abort(): void {
    if (reader) {
      reader.cancel().catch(() => {})
      reader = null
    }
    if (abortController) {
      abortController.abort()
      abortController = null
    }
    streaming.value = false
  }

  return { streaming, currentReply, error, sessionId, ask, abort }
}
