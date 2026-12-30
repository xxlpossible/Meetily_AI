// ============================================================
// useTempChat — 会议中临时对话（流式）
// 调用后端 /chat/temp/question（NDJSON：{"delta": "..."} / {"event":"done"}），
// 逐 token 累积，支持 abort
// ============================================================

import { ref } from 'vue'
import { chatApi } from '@/api'

export function useTempChat() {
  const streaming = ref(false)
  const currentReply = ref('')
  const error = ref<string | null>(null)

  let abortController: AbortController | null = null
  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null

  /**
   * 发起临时对话
   * @param context 当前实时转写上下文
   * @param question 用户问题
   * @param history 历史消息列表（扁平 [user, assistant, ...]）
   * @param onToken 收到 token 时的回调
   * @param onComplete 流式完成回调
   * @param onError 出错回调
   * @param knowledgeIds 选择的知识库 ID 列表（可选）
   */
  async function ask(
    context: string,
    question: string,
    history: any[] = [],
    onToken?: (text: string) => void,
    onComplete?: () => void,
    onError?: (message: string) => void,
    knowledgeIds: string[] = [],
  ): Promise<void> {
    streaming.value = true
    error.value = null
    currentReply.value = ''
    abortController = new AbortController()

    try {
      const stream = await chatApi.tempQuestion(
        context,
        question,
        history,
        abortController.signal,
        knowledgeIds,
      )
      reader = stream.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let finished = false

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
            const data = JSON.parse(line)
            const delta = data.delta ?? data.text
            if (typeof delta === 'string' && delta) {
              currentReply.value += delta
              onToken?.(delta)
            }
            if (data.event === 'done' || data.status === 'done') {
              finished = true
              break
            }
            if (data.status === 'error' || data.error) {
              throw new Error(data.message || data.error || '对话失败')
            }
          } catch (parseErr: any) {
            // JSON 解析失败忽略；显式错误信息向上抛
            if (parseErr instanceof Error && parseErr.message && parseErr.message !== 'Unexpected end of JSON input') {
              throw parseErr
            }
          }
        }
        if (finished) break
      }

      // 处理尾部最后一行（后端最后一行也可能没有换行符）
      if (!finished && buffer.trim()) {
        try {
          const data = JSON.parse(buffer.trim())
          const delta = data.delta ?? data.text
          if (typeof delta === 'string' && delta) {
            currentReply.value += delta
            onToken?.(delta)
          }
        } catch {
          // 忽略解析失败
        }
      }

      reader = null
      streaming.value = false
      onComplete?.()
    } catch (e: any) {
      reader = null
      if (e?.name === 'AbortError') {
        streaming.value = false
        return
      }
      const message = e?.message || '对话失败'
      error.value = message
      streaming.value = false
      onError?.(message)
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

  return { streaming, currentReply, error, ask, abort }
}
