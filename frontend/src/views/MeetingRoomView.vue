<script setup lang="ts">
// ============================================================
// MeetingRoomView — 实时会议室
// 布局与会议详情页一致：左侧实时转录结果 + 底部控制栏，
// 右侧上方笔记书写区、下方 AI 对话区
// ============================================================
import { ref, reactive, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { DynamicSizeList } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import MeetingRoomChat from '@/components/MeetingRoomChat.vue'
import { useMeetingStore } from '@/stores'
import { useAuthStore } from '@/stores/auth'
import { meetingApi } from '@/api'
import { getAccessToken } from '@/api/request'
import { useAudioCapture } from '@/composables/useAudioCapture'
import { useMeetingWebSocket } from '@/composables/useMeetingWebSocket'
import { useWebRTC } from '@/composables/useWebRTC'
import {
  calculateMeetingElapsedSeconds,
  calculatePrependScrollOffset,
  createMeetingLifecycleGuard,
  findFirstTranscriptGap,
  findTranscriptItemsBeforeFirst,
  getLastTranscriptSequence,
  getTerminalMeetingCloseAction,
  loadMeetingRtcConfiguration,
  mergeTranscriptHistoryAvailability,
  mergeTranscriptHistory,
  reconcileParticipantSnapshot,
} from '@/utils/meetingRealtime'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import defaultAvatarUrl from '@/assets/default-avatar.png'
import {
  getSpeakerColorByIndex,
  normalizeTranscriptTime,
  stripSpeakerBrackets,
} from '@/utils/speakerColor'
import type { MeetingStateMessage, Participant, TranscriptMessage, TranscriptWordTimestamp } from '@/api/types'

const route = useRoute()
const router = useRouter()
const meetingStore = useMeetingStore()
const authStore = useAuthStore()

// ---- 路由参数 ----
const meetingId = route.params.meetingId as string

// ---- 状态 ----
const meetingName = ref('')
const isHost = ref(false)
const micEnabled = ref(true)
const elapsedSeconds = ref(0)
const transcriptArea = ref<HTMLElement | null>(null)
const transcriptList = ref<any>(null)
const transcriptViewportHeight = ref(0)
const transcriptViewportWidth = ref(0)
const hasMoreTranscripts = ref(false)
const loadingOlderTranscripts = ref(false)
const copyIdDone = ref(false)  // 复制 ID 成功反馈
// 缩放 AI 对话区域：默认笔记折叠、对话占满右侧；缩放后对话收缩、笔记展开
const chatShrunk = ref(false)
// AI 对话区：深度思考开关（位于 MeetingRoomChat 输入栏内，这里仅同步其持久化状态）
const roomThinking = ref(false)

// ---- 参与者 ----
const participants = reactive<Map<number, Participant>>(new Map())
const speakingSpeakers = reactive<Set<number>>(new Set())

// ---- 转写记录 ----
interface TranscriptEntry {
  sequence?: number
  /** 后端发 int user_id；离线/历史句也可能是字符串 */
  speaker_id: number | string
  speaker_name: string
  text: string
  time: string
  elapsed_seconds?: number
  /** 相对会议时间轴的毫秒时间戳（最终句带 end_ms；中间结果 end_ms 可能为空） */
  start_ms?: number | null
  end_ms?: number | null
  /** 字词级时间戳（仅最终句） */
  word_timestamps?: TranscriptWordTimestamp[] | null
  is_final: boolean
}

const finalTranscripts = reactive<TranscriptEntry[]>([])
const interimTranscripts = reactive<Map<number | string, TranscriptEntry>>(new Map())
const virtualListVersion = ref(0)
let transcriptResizeObserver: ResizeObserver | null = null
let hasHydratedTranscriptState = false
let transcriptPinnedToBottom = true

// ---- Composables ----
const { start: startAudio, stop: stopAudio, getStream, setTrackEnabled } = useAudioCapture()
const { connected, reconnecting, connect: connectWS, sendAudio, sendSignal, disconnect: disconnectWS } = useMeetingWebSocket()
const { isReady: webrtcReady, initialize: initWebRTC, connectToPeer, handleSignal: handleWebRTCSignal, closePeerConnection, closeAll: closeAllWebRTC } = useWebRTC()

// ---- 计时器 ----
let timerInterval: ReturnType<typeof setInterval> | null = null
let meetingClockBaseSeconds = 0
let meetingClockSynchronizedAtMs = Date.now()
let pollParticipantsTimer: ReturnType<typeof setInterval> | null = null
const PARTICIPANT_POLL_INTERVAL_MS = 30_000
const lifecycleGuard = createMeetingLifecycleGuard()

// ---- 计算属性 ----
const timerDisplay = computed(() => {
  const h = Math.floor(elapsedSeconds.value / 3600)
  const m = Math.floor((elapsedSeconds.value % 3600) / 60)
  const s = elapsedSeconds.value % 60
  return `${h > 0 ? h + ':' : ''}${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
})

const participantList = computed(() => {
  return Array.from(participants.values())
})

const virtualTranscripts = computed(() => [
  ...finalTranscripts,
  ...interimTranscripts.values(),
])

// 实时转写上下文：供会中 AI 对话作为资料
const transcriptContext = computed(() =>
  finalTranscripts
    .map((t) => `${t.speaker_name}: ${t.text}`)
    .join('\n')
)

// ---- 说话人配色 ----
/** 说话人唯一键：优先使用姓名（去方括号），空时回退 speaker_id */
function getSpeakerKey(entry: TranscriptEntry): string {
  const name = stripSpeakerBrackets(entry.speaker_name)
  return name || `id:${entry.speaker_id}`
}

/** 按说话人首次出现顺序映射到配色索引，保证同一说话人颜色稳定 */
const speakerColorIndexMap = computed(() => {
  const map = new Map<string, number>()
  let next = 0
  for (const entry of virtualTranscripts.value) {
    const key = getSpeakerKey(entry)
    if (!map.has(key)) {
      map.set(key, next)
      next += 1
    }
  }
  return map
})

function getSpeakerColor(entry: TranscriptEntry): string {
  return getSpeakerColorByIndex(speakerColorIndexMap.value.get(getSpeakerKey(entry)) ?? 0)
}

function getSpeakerLabel(entry: TranscriptEntry): string {
  return stripSpeakerBrackets(entry.speaker_name) || '未知说话人'
}

function formatSpeakerTime(time: string): string {
  return normalizeTranscriptTime(time)
}

// ---- 笔记（进行中暂存后端 Redis，会议结束后写入 Transcription.note） ----
const noteText = ref('')
const noteSaving = ref(false)
const noteDirty = ref(false)
const noteStatus = ref<'idle' | 'saving' | 'saved' | 'error'>('idle')
let noteSaveTimer: ReturnType<typeof setTimeout> | null = null

const noteStatusText = computed(() => {
  if (noteStatus.value === 'saving') return '保存中…'
  if (noteStatus.value === 'saved') return '已保存'
  if (noteStatus.value === 'error') return '保存失败'
  return noteDirty.value ? '未保存' : ''
})

function clearNoteSaveTimer() {
  if (noteSaveTimer) {
    clearTimeout(noteSaveTimer)
    noteSaveTimer = null
  }
}

function handleNoteInput() {
  noteDirty.value = true
  noteStatus.value = 'idle'
  clearNoteSaveTimer()
  noteSaveTimer = setTimeout(() => {
    noteSaveTimer = null
    saveNote()
  }, 1200)
}

function handleNoteBlur() {
  if (noteDirty.value) saveNote()
}

async function saveNote(force = false) {
  clearNoteSaveTimer()
  if ((!noteDirty.value && !force) || noteSaving.value) return
  const content = noteText.value
  noteSaving.value = true
  noteStatus.value = 'saving'
  let ok = false
  try {
    await meetingApi.updateNote(meetingId, content)
    ok = true
    if (noteText.value === content) {
      noteDirty.value = false
      noteStatus.value = 'saved'
    } else {
      noteStatus.value = 'idle'
    }
  } catch {
    noteStatus.value = 'error'
  } finally {
    noteSaving.value = false
  }
  if (ok && noteDirty.value) {
    noteSaveTimer = setTimeout(() => {
      noteSaveTimer = null
      saveNote()
    }, 600)
  }
}

/** 当前用户是否为会议室内最后一人 */
const isLastParticipant = computed(() => {
  return participants.size <= 1
})

// ---- 复制会议 ID ----
async function copyMeetingId() {
  try {
    await navigator.clipboard.writeText(meetingId)
    copyIdDone.value = true
    ElMessage.success('会议 ID 已复制')
    setTimeout(() => { copyIdDone.value = false }, 1500)
  } catch {
    ElMessage.error('复制失败，请手动复制')
  }
}

// ---- 生命周期 ----
onMounted(async () => {
  try {
    // 1. ICE 短期凭据只签发给活跃会议成员，因此必须先完成 join。
    const data = await meetingApi.join(meetingId)
    if (lifecycleGuard.stopIfDisposed()) return

    // 生产环境中 TURN 是完整 Mesh 的必要条件；有限重试后仍不可用就阻止
    // 入会，不能静默降级为仅 STUN。
    const rtcConfiguration = await loadMeetingRtcConfiguration(
      () => meetingApi.getIceServers(meetingId),
      { attempts: 2, retryDelayMs: 300, requireTurn: import.meta.env.PROD },
    )
    if (lifecycleGuard.stopIfDisposed()) return

    meetingName.value = data.meeting_name
    isHost.value = data.is_host
    meetingStore.setCurrentMeeting(meetingId, data.meeting_name, data.is_host)
    // 记录到左侧栏最近会议快捷入口（创建 / 加入会议都会进入本页面）
    meetingStore.recordRecentMeeting(meetingId, data.meeting_name)
    // 恢复会议进行中已暂存的笔记
    noteText.value = data.note || ''
    noteDirty.value = false
    noteStatus.value = 'idle'

    // 初始化参与者（包含自己）
    participants.clear()
    data.participants.forEach((p) => {
      participants.set(p.id, p)
    })

    // 2. 启动麦克风
    await startAudio((frame) => {
      if (micEnabled.value) {
        sendAudio(frame)
      }
    })
    if (lifecycleGuard.stopIfDisposed(cleanup)) return

    // 2.5 初始化 WebRTC（仅注入依赖：麦克风流 + 信令函数）
    // 不在此处发起连接——等 WS 连上后由 handleParticipantsList 回调触发，
    // 确保 sendSignal 时 WS 已 open（参考 frontend_test/meeting.js 方案）
    const stream = getStream()
    if (stream && authStore.userId) {
      initWebRTC(stream, authStore.userId, sendSignal, rtcConfiguration)
    }

    // 3. 连接 WebSocket
    connectWebSocket()

    // 4. 启动计时器
    startTimer()

    // 5. 启动参与者轮询（每 30s）
    pollParticipantsTimer = setInterval(pollParticipants, PARTICIPANT_POLL_INTERVAL_MS)

    if (transcriptArea.value) {
      transcriptResizeObserver = new ResizeObserver(([entry]) => {
        const previousWidth = transcriptViewportWidth.value
        transcriptViewportHeight.value = Math.max(1, Math.floor(entry.contentRect.height))
        transcriptViewportWidth.value = Math.max(1, Math.floor(entry.contentRect.width))
        if (previousWidth > 0 && Math.abs(previousWidth - transcriptViewportWidth.value) > 20) {
          virtualListVersion.value += 1
        }
      })
      transcriptResizeObserver.observe(transcriptArea.value)
      transcriptViewportHeight.value = Math.max(1, transcriptArea.value.clientHeight)
      transcriptViewportWidth.value = Math.max(1, transcriptArea.value.clientWidth)
    }
  } catch (e: any) {
    cleanup()
    if (lifecycleGuard.isDisposed()) return
    ElMessage.error(e.message || '加入会议失败')
    router.push('/dashboard')
  }
})

onUnmounted(() => {
  lifecycleGuard.dispose()
  cleanup()
})

// ---- WebSocket ----
function connectWebSocket() {
  // URL 在每次实际连接时重新生成，确保自动重连使用刷新后的 access token。
  connectWS(() => {
    const token = getAccessToken()
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const lastSequence = getLastTranscriptSequence(finalTranscripts)
    const resumeQuery = lastSequence === null ? '' : `&last_sequence=${lastSequence}`
    return `${proto}//${location.host}/api/v1/meeting/ws/realtime?meeting_id=${encodeURIComponent(meetingId)}&token=${encodeURIComponent(token || '')}${resumeQuery}`
  }, handleWsMessage, handleWsClose)
}

function handleWsMessage(msg: any) {
  switch (msg.type) {
    case 'meeting_state':
      handleMeetingState(msg)
      break
    case 'transcript':
      handleTranscript(msg)
      break
    case 'participants_list':
      handleParticipantsList(msg.participants || [])
      break
    case 'participant_joined':
      handleParticipantJoined(msg.user)
      break
    case 'participant_left':
      handleParticipantLeft(msg.user)
      break
    case 'speech_started':
      speakingSpeakers.add(msg.speaker_id)
      break
    case 'speech_stopped':
      speakingSpeakers.delete(msg.speaker_id)
      break
    case 'meeting_ended':
      handleMeetingEnded(msg.meeting_id, msg.task_id)
      break
    case 'signal':
      handleWebRTCSignal(msg)
      break
  }
}

function syncMeetingClock(elapsed: number) {
  meetingClockBaseSeconds = Number.isFinite(elapsed) ? Math.max(0, Math.floor(elapsed)) : 0
  meetingClockSynchronizedAtMs = Date.now()
  refreshMeetingClock()
}

function refreshMeetingClock() {
  elapsedSeconds.value = calculateMeetingElapsedSeconds(
    meetingClockBaseSeconds,
    meetingClockSynchronizedAtMs,
  )
}

function toTranscriptEntry(msg: TranscriptMessage): TranscriptEntry {
  const transcriptElapsed = Number.isFinite(msg.elapsed_seconds)
    ? Math.max(0, Math.floor(msg.elapsed_seconds as number))
    : typeof msg.start_ms === 'number' && Number.isFinite(msg.start_ms)
      ? Math.max(0, Math.floor(msg.start_ms / 1000))
      : elapsedSeconds.value
  return {
    sequence: msg.sequence,
    speaker_id: msg.speaker_id,
    speaker_name: msg.speaker_name,
    text: msg.text,
    time: formatElapsedTime(transcriptElapsed),
    elapsed_seconds: transcriptElapsed,
    start_ms: typeof msg.start_ms === 'number' ? msg.start_ms : null,
    end_ms: typeof msg.end_ms === 'number' ? msg.end_ms : null,
    word_timestamps: Array.isArray(msg.word_timestamps) ? msg.word_timestamps : null,
    is_final: msg.is_final,
  }
}

function handleMeetingState(msg: MeetingStateMessage) {
  syncMeetingClock(msg.elapsed_seconds)
  const history = (msg.transcripts || [])
    .filter((entry) => entry.is_final)
    .map(toTranscriptEntry)
  const merged = mergeTranscriptHistory(finalTranscripts, history)
  finalTranscripts.splice(0, finalTranscripts.length, ...merged)
  hasMoreTranscripts.value = mergeTranscriptHistoryAvailability(
    hasMoreTranscripts.value,
    Boolean(msg.has_more_transcripts),
    finalTranscripts,
  )
  interimTranscripts.clear()
  if (!hasHydratedTranscriptState || transcriptPinnedToBottom) {
    scrollTranscriptToBottom(true)
  }
  hasHydratedTranscriptState = true
}

function handleWsClose(code: number) {
  const terminalAction = getTerminalMeetingCloseAction(code)
  if (terminalAction) {
    cleanup()
    ElMessage.error(terminalAction.message)
    router.push(terminalAction.route)
  } else if (code === 1000) {
    // 正常关闭
  } else if (code !== 1006) {
    // 1006 是异常断开，后端主动关闭会议连接是正常流程
    console.warn(`WebSocket closed with code: ${code}`)
  }
}

// ---- 转写 ----
function handleTranscript(msg: any) {
  const { speaker_id, is_final } = msg
  const entry = toTranscriptEntry(msg)

  if (is_final) {
    const merged = mergeTranscriptHistory(finalTranscripts, [entry])
    finalTranscripts.splice(0, finalTranscripts.length, ...merged)
    interimTranscripts.delete(speaker_id)
  } else {
    interimTranscripts.set(speaker_id, entry)
  }

  if (transcriptPinnedToBottom) scrollTranscriptToBottom()
}

/**
 * 实时转录行实际高度估算（与参考图格式的 CSS 严格对应，避免虚拟列表空隙）：
 * 行容器上下内边距 0 + 条目上下内边距 24px + 头部（说话人 + 时间）22px + 头部与正文间距 6px
 * + 正文行数 * 25.5px（15px 字号 × 1.7 行高）
 * 说明：DynamicSizeList 不会测量真实 DOM，行高必须与样式精确一致。
 */
const TRANSCRIPT_ROW_PADDING_Y = 0
const TRANSCRIPT_LINE_PADDING_Y = 24
const TRANSCRIPT_HEAD_HEIGHT = 22
const TRANSCRIPT_HEAD_GAP = 6
const TRANSCRIPT_TEXT_LINE_HEIGHT = 25.5
const TRANSCRIPT_CHAR_WIDTH = 15
// 行内固定占位宽度：行左右内边距 32 + 滚动条余量 4
const TRANSCRIPT_HORIZONTAL_FIXED_WIDTH = 36

function estimateRoomTranscriptRowHeight(text: string, charactersPerLine: number): number {
  const charsPerLine = Math.max(1, charactersPerLine)
  const lines = Math.max(1, Math.ceil((text || '').length / charsPerLine))
  return Math.ceil(
    TRANSCRIPT_LINE_PADDING_Y +
      TRANSCRIPT_HEAD_HEIGHT +
      TRANSCRIPT_HEAD_GAP +
      lines * TRANSCRIPT_TEXT_LINE_HEIGHT +
      TRANSCRIPT_ROW_PADDING_Y,
  )
}

function transcriptItemSize(index: number): number {
  return estimateRoomTranscriptRowHeight(
    virtualTranscripts.value[index]?.text || '',
    transcriptCharactersPerLine(),
  )
}

function transcriptCharactersPerLine(): number {
  const availableWidth = Math.max(0, transcriptViewportWidth.value - TRANSCRIPT_HORIZONTAL_FIXED_WIDTH)
  return Math.max(12, Math.floor(availableWidth / TRANSCRIPT_CHAR_WIDTH))
}

function scrollTranscriptToBottom(force = false) {
  if (!force && !transcriptPinnedToBottom) return
  nextTick(() => {
    const lastIndex = virtualTranscripts.value.length - 1
    if (lastIndex >= 0) {
      transcriptList.value?.scrollToItem(lastIndex, 'end')
      transcriptPinnedToBottom = true
    }
  })
}

function handleTranscriptScroll(
  _direction: string,
  scrollOffset: number,
) {
  const totalHeight = virtualTranscripts.value.reduce(
    (total, _entry, index) => total + transcriptItemSize(index),
    0,
  )
  transcriptPinnedToBottom = (
    totalHeight - scrollOffset - transcriptViewportHeight.value <= 120
  )
  if (scrollOffset <= 80) void loadOlderTranscripts()
}

async function loadOlderTranscripts() {
  if (loadingOlderTranscripts.value || !hasMoreTranscripts.value) return
  const beforeSequence = (
    findFirstTranscriptGap(finalTranscripts)
    ?? finalTranscripts[0]?.sequence
  )
  if (!beforeSequence) return
  loadingOlderTranscripts.value = true
  const listStates = transcriptList.value?.states
  const currentOffset = Number(
    listStates?.value?.scrollOffset ?? listStates?.scrollOffset ?? 0,
  )
  try {
    const page = await meetingApi.getTranscriptHistory(meetingId, beforeSequence, 200)
    const older = page.items.filter((entry) => entry.is_final).map(toTranscriptEntry)
    const newlyPrepended = findTranscriptItemsBeforeFirst(finalTranscripts, older)
    const merged = mergeTranscriptHistory(finalTranscripts, older)
    finalTranscripts.splice(0, finalTranscripts.length, ...merged)
    const earliestSequence = finalTranscripts[0]?.sequence
    hasMoreTranscripts.value = Boolean(
      page.has_more
      && (
        findFirstTranscriptGap(finalTranscripts) !== null
        || (earliestSequence !== undefined && earliestSequence > 1)
      ),
    )
    if (newlyPrepended.length > 0) {
      const preservedOffset = calculatePrependScrollOffset(
        currentOffset,
        newlyPrepended.map((entry) =>
          estimateRoomTranscriptRowHeight(entry.text, transcriptCharactersPerLine()),
        ),
      )
      virtualListVersion.value += 1
      await nextTick()
      transcriptList.value?.scrollTo(preservedOffset)
    }
  } catch (error) {
    console.warn('[Meeting] 加载更早转录失败:', error)
  } finally {
    loadingOlderTranscripts.value = false
  }
}

// ---- 参与者 ----
function handleParticipantsList(list: Participant[]) {
  applyParticipantSnapshot(list, true)
}

function applyParticipantSnapshot(list: Participant[], connectPeers: boolean) {
  reconcileParticipantSnapshot(participants, list, (userId) => {
    speakingSpeakers.delete(userId)
    closePeerConnection(userId)
  })

  if (connectPeers) {
    list.forEach((p) => {
    // WS 已连接，此时发起 WebRTC 连接（参考 meeting.js 方案）
    // connectToPeer 内部已去重（已存在连接则跳过）
      if (webrtcReady.value && p.id !== authStore.userId) {
        connectToPeer(p.id)
      }
    })
  }
}

function handleParticipantJoined(user: Participant) {
  participants.set(user.id, user)
  // 与新人建立 WebRTC P2P 连接
  if (webrtcReady.value && user.id !== authStore.userId) {
    connectToPeer(user.id)
  }
}

function handleParticipantLeft(user: any) {
  participants.delete(user.id)
  speakingSpeakers.delete(user.id)
  // 关闭与该用户的 WebRTC 连接
  closePeerConnection(user.id)
}

async function pollParticipants() {
  try {
    const list = await meetingApi.getParticipants(meetingId)
    // HTTP 列表同样是权威快照；WS 在线时还可补偿偶发遗漏的 joined 信号。
    applyParticipantSnapshot(list, connected.value)
  } catch {
    // 静默失败
  }
}

// ---- 麦克风 ----
function toggleMic() {
  micEnabled.value = !micEnabled.value
  // 真正禁用/启用音频轨道（控制 WebRTC 发送 + PCM 采集）
  setTrackEnabled(micEnabled.value)
}

// ---- 结束会议 ----
const showEndConfirmDialog = ref(false)

function endMeeting() {
  showEndConfirmDialog.value = true
}

async function confirmEndMeeting() {
  showEndConfirmDialog.value = false
  // 结束前先把未保存的笔记写入后端，避免丢失
  if (noteDirty.value) {
    await saveNote(true)
  }
  try {
    const result = await meetingApi.end(meetingId)
    if (result.task_id) {
      ElMessage.success('会议已结束，正在生成纪要')
    } else {
      ElMessage.success('会议已结束')
    }
  } catch (e: any) {
    ElMessage.error(e.message || '结束会议失败')
  }
  cleanup()
  router.push('/dashboard')
}

function handleMeetingEnded(_meetingId: string, _taskId: string | null) {
  // 立即停止采集和发送音频，确保后端不再接收数据
  cleanup()
  // 被主持人结束前尝试补存未保存的笔记（不阻塞跳转）
  if (noteDirty.value) {
    meetingApi.updateNote(meetingId, noteText.value).catch(() => {})
  }
  ElMessage.info('主持人结束会议')
  router.push('/dashboard')
}

// ---- 离开会议 ----
const showLeaveConfirmDialog = ref(false)

function leaveMeeting() {
  showLeaveConfirmDialog.value = true
}

function confirmLeaveMeeting() {
  showLeaveConfirmDialog.value = false
  // 离开前补存未保存的笔记（不阻塞跳转）
  if (noteDirty.value) {
    meetingApi.updateNote(meetingId, noteText.value).catch(() => {})
    clearNoteSaveTimer()
  }
  cleanup()
  meetingStore.reset()
  router.push('/dashboard')
}

// ---- 清理 ----
function cleanup() {
  stopAudio()
  disconnectWS()
  closeAllWebRTC()
  transcriptResizeObserver?.disconnect()
  transcriptResizeObserver = null
  if (timerInterval) {
    clearInterval(timerInterval)
    timerInterval = null
  }
  if (pollParticipantsTimer) {
    clearInterval(pollParticipantsTimer)
    pollParticipantsTimer = null
  }
  clearNoteSaveTimer()
}

// ---- 计时器 ----
function startTimer() {
  refreshMeetingClock()
  timerInterval = setInterval(() => {
    refreshMeetingClock()
  }, 1000)
}

// ---- 工具函数 ----
function formatElapsedTime(totalSeconds: number): string {
  const total = Math.max(0, Math.floor(totalSeconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  return `${hours > 0 ? `${hours}:` : ''}${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`
}
</script>

<template>
  <DefaultLayout>
    <div class="room-page">
      <div class="room-columns" :class="{ 'chat-shrunk': chatShrunk }">
        <!-- ========== 左侧：实时语音转录结果 ========== -->
        <section class="pane pane-transcript">
          <header class="transcript-header">
            <div class="transcript-top">
              <button
                type="button"
                class="round-btn home-btn"
                title="返回首页"
                aria-label="返回首页"
                @click="router.push('/dashboard')"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M4 10.5 12 4l8 6.5" />
                  <path d="M6 9.5V20h12V9.5" />
                  <path d="M10 20v-5h4v5" />
                </svg>
              </button>
              <div class="transcript-title-wrap">
                <span class="live-dot" aria-hidden="true"></span>
                <h1 class="transcript-title" :title="meetingName || '会议中'">{{ meetingName || '会议中' }}</h1>
                <span class="meeting-id-chip">
                  <span class="meeting-id-text">会议ID: {{ meetingId.slice(0, 12) }}</span>
                  <button
                    class="copy-id-btn"
                    :class="{ copied: copyIdDone }"
                    title="复制会议 ID"
                    aria-label="复制会议 ID"
                    @click="copyMeetingId"
                  >
                    <svg v-if="!copyIdDone" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                      <rect x="9" y="9" width="13" height="13" rx="2" ry="2"/>
                      <path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/>
                    </svg>
                    <svg v-else width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
                      <polyline points="20 6 9 17 4 12"/>
                    </svg>
                  </button>
                </span>
              </div>
              <span v-if="reconnecting" class="ws-status ws-status-offline">重连中</span>
              <span v-else-if="!connected" class="ws-status ws-status-offline">离线</span>
              <span v-else class="ws-status ws-status-online">在线</span>
              <div class="room-timer">{{ timerDisplay }}</div>
            </div>

            <!-- 参与者条 -->
            <div class="participants-bar">
              <div
                v-for="p in participantList"
                :key="p.id"
                class="participant-pill"
                :class="{ speaking: speakingSpeakers.has(p.id) }"
              >
                <img :src="p.avatar || defaultAvatarUrl" class="pill-avatar-img" alt="" />
                <span>{{ p.name }}</span>
                <span v-if="p.id === authStore.userId" class="pill-host">我</span>
                <div class="pill-dot"></div>
              </div>
              <div v-if="participantList.length === 0" class="no-participants">
                暂无参会者
              </div>
            </div>
          </header>

          <!-- 转写内容区 -->
          <div ref="transcriptArea" class="transcript-area">
            <div v-if="loadingOlderTranscripts" class="transcript-loading">
              正在加载更早的转录…
            </div>
            <DynamicSizeList
              v-if="virtualTranscripts.length > 0 && transcriptViewportHeight > 0"
              :key="virtualListVersion"
              ref="transcriptList"
              class-name="transcript-virtual-list"
              :data="virtualTranscripts"
              :total="virtualTranscripts.length"
              :height="transcriptViewportHeight"
              width="100%"
              :item-size="transcriptItemSize"
              :estimated-item-size="78"
              :cache="5"
              @scroll="handleTranscriptScroll"
            >
              <template #default="{ data, index, style }">
                <div :style="style" class="transcript-row-shell">
                  <div
                    class="transcript-line"
                    :class="{ interim: !data[index].is_final }"
                  >
                    <div class="tl-head">
                      <span
                        class="tl-speaker-name"
                        :style="{ color: getSpeakerColor(data[index]) }"
                      >{{ getSpeakerLabel(data[index]) }}</span>
                      <span class="tl-time">{{ formatSpeakerTime(data[index].time) }}</span>
                    </div>
                    <div class="tl-text">{{ data[index].text }}</div>
                  </div>
                </div>
              </template>
            </DynamicSizeList>

            <div
              v-else-if="virtualTranscripts.length === 0"
              class="transcript-empty"
            >
              <p>等待参会者发言...</p>
            </div>
          </div>

          <!-- 底部控制栏 -->
          <footer class="room-controls">
            <div class="ctrl-group">
              <button
                class="ctrl-btn ctrl-btn-mic"
                :class="{ muted: !micEnabled }"
                :title="micEnabled ? '关闭麦克风' : '开启麦克风'"
                @click="toggleMic"
              >
                <span>{{ micEnabled ? '🎤' : '🔇' }}</span>
              </button>
              <span class="ctrl-label">{{ micEnabled ? '关闭麦克风' : '开启麦克风' }}</span>
            </div>
            <div class="ctrl-group">
              <button class="ctrl-btn ctrl-btn-leave" title="离开会议" @click="leaveMeeting">
                <span>🚪</span>
              </button>
              <span class="ctrl-label">离开会议</span>
            </div>
            <div v-if="isHost" class="ctrl-group">
              <button class="ctrl-btn ctrl-btn-end" title="结束会议" @click="endMeeting">
                <span>⏹</span>
              </button>
              <span class="ctrl-label">结束会议</span>
            </div>
          </footer>
        </section>

        <!-- ========== 右上：笔记书写区（浅米色背景） ========== -->
        <section class="pane pane-notes" :class="{ collapsed: !chatShrunk }">
          <div class="side-header">
            <h2 class="side-title">
              <span class="title-dot dot-amber" aria-hidden="true"></span>
              笔记
            </h2>
            <div class="note-tools">
              <span v-if="noteStatusText" class="note-status" :class="`note-status-${noteStatus}`">
                {{ noteStatusText }}
              </span>
              <button
                type="button"
                class="round-btn round-btn-sm"
                :disabled="!noteDirty || noteSaving"
                title="保存笔记 (Ctrl + S)"
                aria-label="保存笔记"
                @click="saveNote()"
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M5 4h11l3 3v13H5z" />
                  <path d="M8 4v5h7V4M8 20v-6h8v6" />
                </svg>
              </button>
            </div>
          </div>
          <textarea
            v-model="noteText"
            class="note-editor"
            placeholder="在此记录会议笔记，内容会自动保存…"
            spellcheck="false"
            @input="handleNoteInput"
            @blur="handleNoteBlur"
            @keydown.ctrl.s.prevent="saveNote()"
            @keydown.meta.s.prevent="saveNote()"
          />
        </section>

        <!-- ========== 右下：AI 对话区 ========== -->
        <section class="pane pane-chat" :class="{ shrunk: chatShrunk }">
          <div class="side-header">
            <h2 class="side-title">
              <span class="title-dot dot-blue" aria-hidden="true"></span>
              AI 对话
            </h2>
            <div class="chat-tools">
              <button
                type="button"
                class="icon-action-btn"
                :class="{ active: chatShrunk }"
                :title="chatShrunk ? '还原' : '缩小'"
                :aria-label="chatShrunk ? '还原' : '缩小'"
                @click="chatShrunk = !chatShrunk"
              >
                <svg v-if="!chatShrunk" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M15 4v5h5" />
                  <path d="M9 20v-5H4" />
                </svg>
                <svg v-else width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M15 5h5v5" />
                  <path d="M4 14v5h5" />
                </svg>
              </button>
            </div>
          </div>
          <MeetingRoomChat
            :context="transcriptContext"
            :enable-thinking="roomThinking"
            @update:enable-thinking="roomThinking = $event"
            @thinking-change="roomThinking = $event"
          />
        </section>
      </div>
    </div>

    <!-- 结束会议确认弹窗 -->
    <ConfirmDialog
      :visible="showEndConfirmDialog"
      title="结束会议"
      message="确定要结束会议吗？结束后所有参会者将被移出。"
      confirm-text="结束会议"
      cancel-text="取消"
      type="warning"
      @close="showEndConfirmDialog = false"
      @confirm="confirmEndMeeting"
    />

    <!-- 离开会议确认弹窗 -->
    <ConfirmDialog
      :visible="showLeaveConfirmDialog"
      title="离开会议室"
      :message="isLastParticipant
        ? '您是会议室内最后一人，您离开后，会议将在约10秒后自动结束，以释放程序资源'
        : '确定要离开会议室吗？'"
      confirm-text="离开"
      cancel-text="取消"
      :type="isLastParticipant ? 'danger' : 'warning'"
      :subtitle="isLastParticipant ? '此操作不可撤销' : ''"
      @close="showLeaveConfirmDialog = false"
      @confirm="confirmLeaveMeeting"
    />
  </DefaultLayout>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

// ============================================================
// 页面容器：与会议详情页一致的灰底 + 卡片间隙
// ============================================================
.room-page {
  height: 100%;
  min-height: 0;
  padding: 6px;
  display: flex;
  flex-direction: column;
  background: rgb(223, 225, 229);
}

// 绝对定位布局：缩放 AI 对话时对卡片 left/top/width/height 做过渡动画
// 默认态与会议详情页默认态一致：笔记折叠为右上标题条，AI 对话占满右下
.room-columns {
  --gap: 6px;
  --left-width: calc((100% - var(--gap)) * 1.06 / 2.06);
  --right-width: calc(100% - var(--gap) - var(--left-width));
  --notes-collapsed-height: 58px;
  --chat-shrunk-height: clamp(220px, 34vh, 280px);
  position: relative;
  flex: 1;
  min-height: 0;
}

.room-columns .pane {
  position: absolute;
  transition:
    left 0.36s cubic-bezier(0.22, 1, 0.36, 1),
    top 0.36s cubic-bezier(0.22, 1, 0.36, 1),
    width 0.36s cubic-bezier(0.22, 1, 0.36, 1),
    height 0.36s cubic-bezier(0.22, 1, 0.36, 1);
  will-change: left, top, width, height;
}

.room-columns .pane-transcript {
  left: 0;
  top: 0;
  width: var(--left-width);
  height: 100%;
}

// 默认态：笔记折叠为右上标题条，AI 对话从右上标题条下方一直延伸到右下
.room-columns .pane-notes {
  left: calc(var(--left-width) + var(--gap));
  top: 0;
  width: var(--right-width);
  height: var(--notes-collapsed-height);
}

.room-columns .pane-chat {
  left: calc(var(--left-width) + var(--gap));
  top: calc(var(--notes-collapsed-height) + var(--gap));
  width: var(--right-width);
  height: calc(100% - var(--notes-collapsed-height) - var(--gap));
}

// 缩小 AI 对话：笔记区域自动扩展，AI 对话收缩为右下底部卡片
.room-columns.chat-shrunk .pane-notes {
  height: calc(100% - var(--chat-shrunk-height) - var(--gap));
}

.room-columns.chat-shrunk .pane-chat {
  top: calc(100% - var(--chat-shrunk-height));
  height: var(--chat-shrunk-height);
}

.pane {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #FFFFFF;
  border-radius: 18px;
  overflow: hidden;
  box-sizing: border-box;
}

.pane-notes {
  // 笔记书写区背景色：浅米色
  background: rgb(247, 246, 243);
  padding: 14px 18px 12px;
}

.pane-chat {
  padding: 14px 18px 12px;
}

// 默认态：笔记区域折叠为标题栏（与会议详情页一致）
.pane-notes.collapsed {
  padding: 0 18px;
  justify-content: center;

  .note-editor {
    display: none;
  }

  .side-header {
    margin-bottom: 0;
  }
}

// ============================================================
// 通用元素
// ============================================================
.round-btn {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid var(--color-stone-200);
  background: #FFFFFF;
  color: var(--color-stone-600);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
    border-color: var(--color-stone-300);
  }

  &:active:not(:disabled) {
    transform: scale(0.95);
  }

  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

.round-btn-sm {
  width: 30px;
  height: 30px;
}

.home-btn {
  width: 30px;
  height: 30px;
  border: none;
  background: transparent;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    border-color: transparent;
  }
}

.title-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.dot-amber { background: #F5B400; }
.dot-blue { background: #4B7FE3; }

.side-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
  margin-bottom: 10px;
}

.side-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-family: var(--font-body);
  font-size: 15px;
  font-weight: 700;
  color: var(--color-stone-800);
}

// ============================================================
// 左侧：实时转录
// ============================================================
.transcript-header {
  flex-shrink: 0;
  padding: 12px 16px 12px;
  border-bottom: 1px solid var(--color-stone-100);
}

.transcript-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.transcript-title-wrap {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}

.transcript-title {
  flex: 0 1 auto;
  min-width: 0;
  font-family: var(--font-body);
  font-size: 17px;
  font-weight: 700;
  color: var(--color-stone-800);
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.live-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--color-error);
  flex-shrink: 0;
  animation: pulse 1.2s infinite;
}

@keyframes pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.5; transform: scale(0.8); }
}

.room-timer {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: 14px;
  font-weight: 600;
  color: var(--color-stone-600);
  background: var(--color-stone-50);
  padding: 4px 10px;
  border-radius: 8px;
}

.meeting-id-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 1;
  min-width: 0;
  max-width: 220px;
  padding: 3px 6px 3px 10px;
  border-radius: 999px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-200);
  font-size: 12px;
  color: var(--color-stone-500);
}

.meeting-id-text {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--font-mono);
}

.ws-status {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}

.ws-status-online {
  color: #065F46;
  background: #ECFDF5;
}

.ws-status-offline {
  color: #991B1B;
  background: #FEF2F2;
}

// 复制会议 ID 按钮
.copy-id-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border: none;
  border-radius: 5px;
  background: transparent;
  color: var(--color-stone-400);
  cursor: pointer;
  transition: all 0.15s;
  flex-shrink: 0;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-700);
  }

  &:active {
    transform: scale(0.9);
  }

  &.copied {
    background: #ECFDF5;
    color: #065F46;
  }
}

// ---- 参与者条 ----
.participants-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.no-participants {
  font-size: 13px;
  color: var(--color-stone-400);
}

.participant-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px 4px 5px;
  border-radius: 999px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-200);
  font-size: 13px;
  font-weight: 500;
  color: var(--color-stone-700);
  transition: background 0.2s ease, border-color 0.2s ease, color 0.2s ease;

  &.speaking {
    background: #ecfdf5;
    border-color: #a7f3d0;
    color: #065f46;

    .pill-dot {
      background: var(--color-success);
      animation: pulse 1s infinite;
    }
  }
}

.pill-avatar-img {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  object-fit: cover;
  display: block;
  flex-shrink: 0;
}

.pill-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--color-stone-300);
}

.pill-host {
  font-size: 10px;
  font-weight: 600;
  color: var(--color-stone-800);
  background: var(--color-stone-200);
  padding: 1px 5px;
  border-radius: 4px;
}

// ---- 转写内容区 ----
.transcript-area {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  position: relative;
}

.transcript-virtual-list {
  scrollbar-gutter: stable;
}

.transcript-row-shell {
  box-sizing: border-box;
  // 高度估算约定：行容器上下内边距 0，条目自身上下内边距 12px
  padding: 0 16px;
}

.transcript-loading {
  position: absolute;
  z-index: 2;
  top: 8px;
  left: 50%;
  transform: translateX(-50%);
  padding: 5px 12px;
  border-radius: 999px;
  background: rgb(255 255 255 / 92%);
  box-shadow: var(--shadow-sm);
  color: var(--color-stone-500);
  font-size: 13px;
}

.transcript-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: var(--color-stone-400);
  padding: 24px;
  font-size: 14px;
  text-align: center;
}

// 参考图格式：无头像、无卡片，仅「彩色说话人名 + 灰色时间」头部 + 正文
.transcript-line {
  padding: 12px 0;
  background: transparent;
  animation: slideIn 0.3s ease-out;

  &.interim {
    opacity: 0.7;

    .tl-text {
      color: var(--color-stone-500);
      font-style: italic;
    }
  }
}

@keyframes slideIn {
  from { opacity: 0; transform: translateY(10px); }
  to { opacity: 1; transform: translateY(0); }
}

.tl-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  height: 22px;
  margin-bottom: 6px;
  min-width: 0;
}

.tl-speaker-name {
  flex-shrink: 0;
  max-width: 60%;
  font-size: 15px;
  line-height: 22px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tl-time {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: 13px;
  line-height: 22px;
  color: var(--color-stone-400);
}

.tl-text {
  font-size: 15px;
  line-height: 1.7;
  color: var(--color-stone-800);
  white-space: pre-wrap;
  word-wrap: break-word;
  word-break: break-word;
}

// ---- 底部控制栏 ----
.room-controls {
  flex-shrink: 0;
  border-top: 1px solid var(--color-stone-100);
  padding: 8px 12px 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 32px;
}

.ctrl-group {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.ctrl-btn {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  border: 1.5px solid var(--color-stone-200);
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-size: 18px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.15s ease;

  span { line-height: 1; }

  &:hover {
    border-color: var(--color-stone-300);
    background: var(--color-stone-50);
  }

  &:active {
    transform: scale(0.92);
  }
}

.ctrl-label {
  font-size: 11px;
  color: var(--color-stone-500);
  text-align: center;
  line-height: 1.3;
  white-space: nowrap;
}

.ctrl-btn-mic {
  background: #f0fdf4;
  border-color: #a7f3d0;
  color: #065f46;

  &.muted {
    background: #fef2f2;
    border-color: #fecaca;
    color: #991b1b;
  }
}

.ctrl-btn-end {
  background: var(--color-error);
  border-color: var(--color-error);
  color: #FFFFFF;

  &:hover { background: #dc2626; border-color: #dc2626; }
  &:active { background: #dc2626; }
}

.ctrl-btn-leave {
  background: var(--color-warning);
  border-color: var(--color-warning);
  color: #FFFFFF;

  &:hover { background: #d97706; border-color: #d97706; }
  &:active { background: #d97706; }
}

// ============================================================
// 右侧：笔记 + AI 对话
// ============================================================
.chat-tools {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.icon-action-btn {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--color-stone-600);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.active {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &:active {
    transform: scale(0.94);
  }
}

.note-tools {
  display: flex;
  align-items: center;
  gap: 8px;
}

.note-status {
  font-size: 12px;
  font-weight: 500;
  color: var(--color-stone-400);
  white-space: nowrap;
}

.note-status-saving { color: var(--color-stone-500); }
.note-status-saved { color: var(--color-success); }
.note-status-error { color: var(--color-error); }

.note-editor {
  flex: 1;
  min-height: 0;
  width: 100%;
  resize: none;
  border: none;
  outline: none;
  background: transparent;
  padding: 0;
  font-family: var(--font-body);
  font-size: 14px;
  line-height: 1.75;
  color: var(--color-stone-700);

  &::placeholder { color: var(--color-stone-400); }
}

// ============================================================
// 响应式
// ============================================================
@include respond-to(lg) {
  .room-page {
    height: auto;
    min-height: 100%;
  }

  .room-columns {
    display: flex;
    flex-direction: column;
    gap: var(--gap);

    .pane {
      position: static;
      width: 100%;
      transition: none;
    }

    .pane-transcript { order: 1; height: 420px; }
    .pane-notes { order: 2; height: auto; }
    .pane-chat { order: 3; height: 380px; }

    &.chat-shrunk {
      .pane-notes { height: 220px; }
      .pane-chat { height: 260px; }
    }
  }
}

@include respond-to(md) {
  .room-page {
    padding: 6px;
  }

  .transcript-header {
    padding: 12px 14px;
  }

  .pane-notes,
  .pane-chat {
    padding: 12px 14px 10px;
  }

  .room-controls {
    gap: 24px;
  }
}

@include respond-to(sm) {
  .room-columns {
    .pane-transcript { height: 360px; }
    .pane-notes { height: auto; }
    .pane-chat { height: 360px; }

    &.chat-shrunk {
      .pane-notes { height: 190px; }
      .pane-chat { height: 240px; }
    }
  }

  .transcript-title {
    font-size: 15px;
  }

  .meeting-id-chip {
    max-width: 150px;
  }

  .participants-bar {
    flex-wrap: nowrap;
    overflow-x: auto;
    scrollbar-width: none;

    &::-webkit-scrollbar { display: none; }
  }

  .participant-pill {
    flex-shrink: 0;
  }

  .ctrl-btn {
    width: 38px;
    height: 38px;
    font-size: 16px;
  }
}
</style>
