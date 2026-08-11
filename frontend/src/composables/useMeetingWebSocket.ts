// ============================================================
// useMeetingWebSocket — 会议 WebSocket 连接管理
// 发送 PCM 二进制音频帧，接收服务端消息：
//   transcript / participants_list / participant_joined /
//   participant_left / speech_started / speech_stopped / meeting_ended
// ============================================================

import { ref } from 'vue'
import {
  encodeMeetingPcmFrame,
  type MeetingPcmFrame,
} from '@/utils/audioFrameProtocol'

export interface MeetingWSMessage {
  type: string
  [key: string]: any
}

type ConnectionUrl = string | (() => string)

const RECONNECT_BASE_DELAY_MS = 1000
const RECONNECT_MAX_DELAY_MS = 10_000
const STABLE_CONNECTION_MS = 10_000
// 4096 samples @ 16kHz ≈ 256ms/chunk；仅保留约 2 秒，避免重连后转写严重滞后。
const MAX_QUEUED_AUDIO_CHUNKS = 8
const TERMINAL_CLOSE_CODES = new Set([1000, 4400, 4401, 4403, 4404])

export function useMeetingWebSocket() {
  const connected = ref(false)
  const reconnecting = ref(false)

  let ws: WebSocket | null = null
  let connectionUrlFactory: (() => string) | null = null
  let messageHandler: ((msg: MeetingWSMessage) => void) | null = null
  let closeHandler: ((code: number) => void) | null = null
  let explicitlyDisconnected = true
  let reconnectAttempts = 0
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  let stabilityTimer: ReturnType<typeof setTimeout> | null = null
  const queuedAudio: ArrayBuffer[] = []

  function clearReconnectTimer(): void {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
  }

  function clearStabilityTimer(): void {
    if (stabilityTimer) {
      clearTimeout(stabilityTimer)
      stabilityTimer = null
    }
  }

  function disposeSocket(): void {
    const socket = ws
    ws = null
    if (!socket) return

    socket.onopen = null
    socket.onmessage = null
    socket.onclose = null
    socket.onerror = null
    if (socket.readyState !== WebSocket.CLOSED) {
      try {
        socket.close(1000, 'client disconnect')
      } catch {
        // CONNECTING 状态下部分浏览器可能拒绝 close；事件已解绑，不会再触发重连。
      }
    }
  }

  function shouldReconnect(code: number): boolean {
    return !explicitlyDisconnected && !TERMINAL_CLOSE_CODES.has(code)
  }

  function scheduleReconnect(): void {
    if (explicitlyDisconnected || !connectionUrlFactory || reconnectTimer) return

    const attempt = reconnectAttempts + 1
    reconnectAttempts = attempt
    const delay = Math.min(
      RECONNECT_BASE_DELAY_MS * Math.pow(2, Math.min(attempt - 1, 4)),
      RECONNECT_MAX_DELAY_MS,
    )
    reconnecting.value = true
    console.warn(`[MeetingWS] 连接异常断开，将在 ${delay}ms 后进行第 ${attempt} 次重连`)

    reconnectTimer = setTimeout(() => {
      reconnectTimer = null
      openSocket()
    }, delay)
  }

  function enqueueAudio(buffer: ArrayBuffer): void {
    if (queuedAudio.length >= MAX_QUEUED_AUDIO_CHUNKS) {
      queuedAudio.shift()
    }
    queuedAudio.push(buffer)
  }

  function flushQueuedAudio(socket: WebSocket): void {
    while (queuedAudio.length > 0 && ws === socket && socket.readyState === WebSocket.OPEN) {
      const chunk = queuedAudio[0]
      try {
        socket.send(chunk)
        queuedAudio.shift()
      } catch {
        // 保留当前帧；后续 close/reconnect 后会再次尝试。
        break
      }
    }
  }

  function openSocket(): void {
    if (explicitlyDisconnected || !connectionUrlFactory) return

    let socket: WebSocket
    try {
      // Resolve on every attempt so refreshed access tokens are never frozen in
      // the first connection URL.
      const connectionUrl = connectionUrlFactory()
      if (!connectionUrl) throw new Error('WebSocket URL is empty')
      socket = new WebSocket(connectionUrl)
    } catch (error) {
      connected.value = false
      console.warn('[MeetingWS] 创建 WebSocket 失败:', error)
      scheduleReconnect()
      return
    }

    ws = socket
    socket.binaryType = 'arraybuffer'

    socket.onopen = () => {
      if (ws !== socket || explicitlyDisconnected) return

      connected.value = true
      reconnecting.value = false
      flushQueuedAudio(socket)
      clearStabilityTimer()
      // 连接持续稳定后才重置计数，避免“刚连上就断开”形成无限重试。
      stabilityTimer = setTimeout(() => {
        if (ws === socket && socket.readyState === WebSocket.OPEN) {
          reconnectAttempts = 0
        }
      }, STABLE_CONNECTION_MS)
    }

    socket.onmessage = (event: MessageEvent) => {
      if (ws !== socket || typeof event.data !== 'string') return

      try {
        const msg = JSON.parse(event.data)
        messageHandler?.(msg)
      } catch {
        // 忽略非 JSON 消息；二进制帧是回声，前端也不需要处理。
      }
    }

    socket.onclose = (event: CloseEvent) => {
      if (ws !== socket) return

      ws = null
      connected.value = false
      clearStabilityTimer()
      closeHandler?.(event.code)

      if (shouldReconnect(event.code)) {
        scheduleReconnect()
      } else {
        // 鉴权/参数错误或服务端正常结束属于终态，不再累计待发送音频。
        explicitlyDisconnected = true
        queuedAudio.length = 0
        reconnecting.value = false
      }
    }

    socket.onerror = () => {
      if (ws === socket) connected.value = false
      // 浏览器会紧接着触发 close；统一在那里调度，避免重复重连定时器。
    }
  }

  /**
   * 连接 WebSocket
   * @param url 完整 URL 或 URL 工厂；工厂会在每次重连时重新求值
   * @param onMessage 收到文本消息的回调
   * @param onClose 连接关闭的回调（接收 close code）
   */
  function connect(
    url: ConnectionUrl,
    onMessage: (msg: MeetingWSMessage) => void,
    onClose?: (code: number) => void,
  ): void {
    // connect 可以安全地替换已有连接，并从一组新的重试预算开始。
    explicitlyDisconnected = true
    clearReconnectTimer()
    clearStabilityTimer()
    disposeSocket()

    connectionUrlFactory = typeof url === 'function' ? url : () => url
    messageHandler = onMessage
    closeHandler = onClose || null
    reconnectAttempts = 0
    queuedAudio.length = 0
    explicitlyDisconnected = false
    openSocket()
  }

  function send(payload: ArrayBuffer | string): boolean {
    const socket = ws
    if (!socket || socket.readyState !== WebSocket.OPEN) return false

    try {
      socket.send(payload)
      return true
    } catch {
      // WebSocket 状态可能在检查和 send 之间变化；调用方只需收到 false。
      return false
    }
  }

  /** 发送 PCM 音频帧（二进制） */
  function sendAudio(frame: MeetingPcmFrame): boolean {
    const buffer = encodeMeetingPcmFrame(frame)
    const socket = ws
    if (socket?.readyState === WebSocket.OPEN) {
      try {
        socket.send(buffer)
        return true
      } catch {
        // 状态在检查与 send 之间变化时，保留最新音频等待重连。
      }
    }

    if (!explicitlyDisconnected && connectionUrlFactory) {
      enqueueAudio(buffer)
      return true
    }
    return false
  }

  /** 发送 JSON 信令消息（WebRTC 等） */
  function sendSignal(toUserId: number, signalType: string, data: any): boolean {
    return send(JSON.stringify({ to_user_id: toUserId, signal_type: signalType, data }))
  }

  /** 关闭连接 */
  function disconnect(): void {
    explicitlyDisconnected = true
    clearReconnectTimer()
    clearStabilityTimer()
    disposeSocket()
    connected.value = false
    reconnecting.value = false
    reconnectAttempts = 0
    queuedAudio.length = 0
    connectionUrlFactory = null
    messageHandler = null
    closeHandler = null
  }

  return { connected, reconnecting, connect, sendAudio, sendSignal, disconnect }
}
