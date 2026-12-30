// ============================================================
// useChatSSE — AI 对话 SSE 流式连接管理（POST /api/v1/chat/sse/chat）
// 协议：start {status, question, session_id} / streaming {status, text}
//       / done {status, text, sources} / error {status, message, partial}
// 提供：流式请求、消息接收、sources 回传、自动重连（客户端错误不重试）、取消
// ============================================================

import { ref, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import { getAccessToken } from '@/api/request'
import { useChatStore } from '@/stores/chat'
import type { ChatScope, ChatSource, SSEChatMessage } from '@/api/types'

export type SSEMessage = SSEChatMessage

export interface SSESendOptions {
  /** 会话场景：global（默认）/ meeting_live / meeting_minutes */
  scope?: ChatScope
  /** 单会议场景绑定的会议 ID（meeting_live / meeting_minutes 必填） */
  meetingId?: string | null
  /** 会议 ID 列表（≤5，global 使用） */
  meetingIds?: string[]
  /** 知识库 ID 列表（≤5，非空即启用知识库检索） */
  knowledgeIds?: string[]
  /** 深度思考开关（默认 false） */
  enableThinking?: boolean
  /** 客户端消息 ID（重试时复用同一值，后端据此避免重复落库用户消息） */
  clientMsgId?: string
  /** start 事件返回的实际 session_id 与请求不一致时回调（如会中默认会话复用） */
  onSessionId?: (sessionId: string) => void
  /** done 事件回传引用来源 */
  onDone?: (text: string, sources: ChatSource[]) => void
  /** error 事件 / 请求失败回调 */
  onError?: (message: string) => void
}

export interface SSESendResult {
  answer: string
  sources: ChatSource[]
}

export function useChatSSE() {
  const chatStore = useChatStore()
  const controller = ref<AbortController | null>(null)
  const isRequesting = ref(false)
  /** 当前请求已重试次数（外部手动发起请求时归零，自动重连次数累计） */
  const retryAttempts = ref(0)
  const maxRetryAttempts = 2
  let retryTimer: ReturnType<typeof setTimeout> | null = null

  /**
   * 发送 SSE 流式请求（手动发起，重置重试计数）
   */
  async function sendQuestion(
    sessionId: string,
    question: string,
    options: SSESendOptions = {},
  ): Promise<SSESendResult> {
    retryAttempts.value = 0
    // 同一次提问（含自动重试）复用同一个 client_msg_id，后端据此去重用户消息落库
    const clientMsgId =
      options.clientMsgId || `cm_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
    return runRequest(sessionId, question, { ...options, clientMsgId })
  }

  /** 实际请求执行（自动重连复用，不重置重试计数） */
  async function runRequest(
    sessionId: string,
    question: string,
    options: SSESendOptions,
  ): Promise<SSESendResult> {
    // 取消之前的请求
    cancelRequest()

    const scope: ChatScope = options.scope || 'global'
    const meetingIds = [...(options.meetingIds || [])]
    const knowledgeIds = [...(options.knowledgeIds || [])]
    const enableThinking = !!options.enableThinking

    const token = getAccessToken()
    if (!token) {
      ElMessage.error('请先登录')
      return { answer: '', sources: [] }
    }

    const ctrl = new AbortController()
    controller.value = ctrl
    isRequesting.value = true

    let fullText = ''
    let doneSources: ChatSource[] = []

    try {
      const body: Record<string, any> = {
        question,
        session_id: sessionId,
        scope,
        meeting_ids: meetingIds,
        knowledge_ids: knowledgeIds,
        enable_thinking: enableThinking,
      }
      if (options.clientMsgId) body.client_msg_id = options.clientMsgId
      if (options.meetingId) body.meeting_id = options.meetingId

      const response = await fetch('/api/v1/chat/sse/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`,
        },
        body: JSON.stringify(body),
        signal: ctrl.signal,
      })

      if (!response.ok) {
        chatStore.finishAiMessage()
        if (response.status === 401) {
          ElMessage.error('认证失败，请重新登录')
          return { answer: fullText, sources: doneSources }
        }
        let detail = `SSE 请求失败: ${response.status}`
        try {
          const payload = await response.json()
          if (payload?.detail) {
            detail = typeof payload.detail === 'string' ? payload.detail : detail
          }
        } catch {
          // 非 JSON 响应体
        }
        // 客户端错误（400 参数/上限、403 归属等）不重试
        ElMessage.error(detail)
        options.onError?.(detail)
        return { answer: fullText, sources: doneSources }
      }

      const reader = response.body?.getReader()
      if (!reader) {
        throw new Error('无法读取响应流')
      }

      const decoder = new TextDecoder('utf-8')
      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break

        buffer += decoder.decode(value, { stream: true })
        // 解析 SSE 事件
        const events = buffer.split('\n\n')
        buffer = events.pop() || ''

        for (const eventStr of events) {
          const data = parseSSEEvent(eventStr)
          if (!data) continue
          if (data.status === 'start' && data.session_id && data.session_id !== sessionId) {
            options.onSessionId?.(data.session_id)
          }
          if (data.status === 'streaming' && data.text) {
            fullText += data.text
          }
          if (data.status === 'done' && data.sources) {
            doneSources = data.sources
          }
          handleMessage(data, options)
        }
      }

      retryAttempts.value = 0
      options.onDone?.(fullText, doneSources)
      return { answer: fullText, sources: doneSources }
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        // 用户主动取消，忽略
        return { answer: fullText, sources: doneSources }
      }

      console.error('[ChatSSE] 请求失败:', err)
      const message = err?.message || '请求失败'
      chatStore.finishAiMessage()
      options.onError?.(message)

      // 尝试重连
      if (retryAttempts.value < maxRetryAttempts) {
        retryAttempts.value++
        ElMessage.error(`${message}，正在重试（${retryAttempts.value}/${maxRetryAttempts}）`)
        retryTimer = setTimeout(() => {
          void runRequest(sessionId, question, options)
        }, 2000 * retryAttempts.value)
      } else {
        retryAttempts.value = 0
        ElMessage.error(`请求失败: ${message}`)
      }
      return { answer: fullText, sources: doneSources }
    } finally {
      isRequesting.value = false
      if (controller.value === ctrl) controller.value = null
    }
  }

  /** 解析单个 SSE 事件块（多行 data: 拼接） */
  function parseSSEEvent(eventStr: string): SSEChatMessage | null {
    let eventData = ''
    for (const line of eventStr.split('\n')) {
      if (line.startsWith('data:')) {
        eventData += line.slice(5).trim()
      }
    }
    if (!eventData) return null
    try {
      return JSON.parse(eventData) as SSEChatMessage
    } catch {
      return null
    }
  }

  /** 处理 SSE 消息（更新 chatStore 消息流） */
  function handleMessage(msg: SSEChatMessage, options: SSESendOptions): void {
    switch (msg.status) {
      case 'start':
        chatStore.startAiMessage()
        break
      case 'streaming':
        chatStore.appendAiText(msg.text || '')
        break
      case 'done':
        chatStore.finishAiMessage(msg.sources || undefined)
        if (msg.text) {
          // 兜底：部分模型只回聚合文本未流式输出时补全
          const lastMsg = chatStore.messages[chatStore.messages.length - 1]
          if (lastMsg && lastMsg.role === 'assistant' && !lastMsg.content) {
            chatStore.appendAiText(msg.text)
          }
        }
        break
      case 'error': {
        chatStore.finishAiMessage()
        const message = msg.message || 'AI 回答失败'
        ElMessage.error(message)
        options.onError?.(message)
        break
      }
    }
  }

  /** 取消当前请求（含重试定时器） */
  function cancelRequest(): void {
    if (retryTimer) {
      clearTimeout(retryTimer)
      retryTimer = null
    }

    if (controller.value) {
      controller.value.abort()
      controller.value = null
    }
  }

  // 组件卸载时自动取消请求
  onUnmounted(() => {
    cancelRequest()
  })

  return {
    isRequesting,
    sendQuestion,
    cancelRequest,
  }
}
