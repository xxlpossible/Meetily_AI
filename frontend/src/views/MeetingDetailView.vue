<script setup lang="ts">
// ============================================================
// MeetingDetailView — 会议纪要详情
// 布局：左侧按模板渲染纪要 / 完整转写 / Chat，
//       右侧笔记书写区 + 转录区（含语音播放器，支持音频-文字跟随）
// ============================================================
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import MeetingChatPanel from '@/components/MeetingChatPanel.vue'
import MinutesRenderer from '@/components/minutes/MinutesRenderer.vue'
import MinutesTemplatePicker from '@/components/MinutesTemplatePicker.vue'
import { meetingApi, minutesApi } from '@/api'
import { useMeetingStore } from '@/stores'
import type {
  MeetingResultData,
  MeetingMinutesData,
  Minutes,
  MinutesTemplate,
  TranscriptSegment,
} from '@/api/types'
import {
  DEFAULT_MINUTES_TEMPLATE,
  MINUTES_TEMPLATES,
  getMinutesTemplateLabel,
  normalizeMinutesTemplate,
} from '@/config/minutesTemplates'
import { minutesToMarkdown } from '@/utils/minutesMarkdown'
import { useTranscriptPlayback } from '@/composables/useTranscriptPlayback'
import {
  getSpeakerColorByIndex,
  normalizeTranscriptTime,
  stripSpeakerBrackets,
} from '@/utils/speakerColor'

const route = useRoute()
const router = useRouter()
const meetingStore = useMeetingStore()

// ---- 状态 ----
const loading = ref(false)
const resultData = ref<MeetingResultData | null>(null)
const minutesData = ref<MeetingMinutesData | null>(null)

// 纪要视图状态
const selectedTemplate = ref<MinutesTemplate>(DEFAULT_MINUTES_TEMPLATE)
const regenerating = ref(false)
const regenerateError = ref('')
/** 模板选择弹窗（复用模板选择卡片弹窗） */
const templateDialogOpen = ref(false)
const templateDialogSelection = ref<MinutesTemplate>(DEFAULT_MINUTES_TEMPLATE)

// 左侧区域视图：纪要 / 对话
const activeView = ref<'minutes' | 'chat'>('minutes')

const meetingId = computed(() => route.params.meetingId as string)

// ---- 布局状态 ----
// 转录区默认位于右侧；平移后移到左侧，纪要区域自动压缩，笔记区域自动扩展
const transcriptSide = ref<'right' | 'left'>('right')
// 转录区缩小：默认占比更大，缩小后让出空间给笔记区域
const transcriptShrunk = ref(false)
// 默认态笔记区域折叠为标题栏；平移态纪要区域压缩为标题栏
const notesCollapsed = computed(
  () => transcriptSide.value === 'right' && !transcriptShrunk.value
)
const minutesCollapsed = computed(
  () => transcriptSide.value === 'left' && !transcriptShrunk.value
)

function toggleTranscriptSide() {
  transcriptSide.value = transcriptSide.value === 'right' ? 'left' : 'right'
}

function toggleTranscriptShrunk() {
  transcriptShrunk.value = !transcriptShrunk.value
}

// ---- 纪要数据 ----
const templateOptions = computed(() => {
  const fromServer = minutesData.value?.templates
  if (Array.isArray(fromServer) && fromServer.length > 0) return fromServer
  return MINUTES_TEMPLATES.map((t) => ({ value: t.value, label: t.label }))
})

/** 已生成过纪要的模板集合（任意版本存在即视为已生成，用于模板弹窗的按钮文案判断） */
const generatedTemplates = computed<Set<string>>(() => {
  const set = new Set<string>()
  for (const v of minutesData.value?.versions || []) set.add(v.template)
  for (const opt of templateOptions.value) {
    const hasVersion = (opt as { has_version?: boolean }).has_version
    if (hasVersion === true) set.add(opt.value)
  }
  return set
})

function templateHasVersion(template: MinutesTemplate): boolean {
  return generatedTemplates.value.has(template)
}

const currentMinutes = computed<Minutes | null>(() => {
  if (minutesData.value) return minutesData.value.current
  return resultData.value?.minutes ?? null
})

const isMinutesGenerating = computed(() => currentMinutes.value?.status === 'generating')

/** 解析中（转录任务 PENDING 且尚无纪要） */
const isMeetingProcessing = computed(() => {
  const status = resultData.value?.status
  return status === 0 && !currentMinutes.value
})

/** 转写状态：0 解析中 1 完成 -1 异常 */
const isTranscriptionError = computed(
  () => resultData.value?.status === -1 && !currentMinutes.value
)

/** 实时会议音频归档晚于纪要完成时，暂无音频继续轮询等待 file_url 回填 */
const isAwaitingAudio = computed(
  () => !!resultData.value && resultData.value.meeting_id && !resultData.value.file_url
)

const shouldPoll = computed(
  () => isMinutesGenerating.value || isMeetingProcessing.value || isAwaitingAudio.value
)

/** 打开模板选择弹窗 */
function openTemplateDialog() {
  templateDialogSelection.value = selectedTemplate.value
  templateDialogOpen.value = true
}

function closeTemplateDialog() {
  templateDialogOpen.value = false
}

/** 弹窗内：已生成过的模板 → 切换展示该模板最新纪要（不重新生成） */
async function handleTemplateSwitch(template: MinutesTemplate) {
  templateDialogOpen.value = false
  templateDialogSelection.value = template
  if (template !== selectedTemplate.value || !currentMinutes.value) {
    selectedTemplate.value = template
    await loadMinutesForSelection(template)
  }
}

/** 弹窗内：未生成过的模板 → 基于此模板重新生成 */
function handleTemplateGenerate(template: MinutesTemplate) {
  templateDialogOpen.value = false
  templateDialogSelection.value = template
  handleRegenerate(template)
}

function getErrorDetail(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.status_message || e?.message || fallback
}

async function fetchMinutes(template?: MinutesTemplate, version?: number | null): Promise<MeetingMinutesData | null> {
  try {
    const params: { template?: MinutesTemplate; version?: number } = {}
    if (template) params.template = template
    if (version !== undefined && version !== null) params.version = version
    const data = await minutesApi.getMinutes(meetingId.value, params)
    minutesData.value = data
    return data
  } catch {
    return null
  }
}

let templateRequestSeq = 0

/** 加载指定模板的最新纪要（不重新生成） */
async function loadMinutesForSelection(template: MinutesTemplate, version: number | null = null) {
  const seq = ++templateRequestSeq
  const data = await fetchMinutes(template, version)
  if (seq !== templateRequestSeq) return
  if (data) regenerateError.value = ''
}

/**
 * 重新生成纪要（基于指定模板）：
 * 1) POST /minutes/{id}/regenerate 返回 generating 记录
 * 2) 每 3 秒轮询 GET /minutes/{id} 直到 current.status !== 'generating'
 * 3) 成功刷新展示；失败展示 error_message 并可重试
 */
async function handleRegenerate(target?: MinutesTemplate) {
  const mid = meetingId.value
  if (!mid || regenerating.value) return
  const tpl = target || selectedTemplate.value

  regenerating.value = true
  regenerateError.value = ''
  selectedTemplate.value = tpl

  try {
    const created = await minutesApi.regenerate(mid, tpl)
    minutesData.value = {
      meeting_id: mid,
      meeting_template: tpl,
      templates: templateOptions.value,
      current: created,
      versions: minutesData.value?.versions || [],
    }
    startPolling()
  } catch (e: any) {
    regenerateError.value = getErrorDetail(e, '重新生成纪要失败')
    if (!e?.response?.data?.detail) {
      ElMessage.error(regenerateError.value)
    }
  } finally {
    regenerating.value = false
  }
}

// ---- 轮询（解析中 / 纪要生成中，每 3 秒） ----
const POLL_INTERVAL = 3000
const MAX_POLL_ATTEMPTS = 160 // 约 8 分钟上限
let pollTimer: ReturnType<typeof setInterval> | null = null
let pollAttempts = 0
let pollInFlight = false

function startPolling() {
  if (pollTimer) return
  pollAttempts = 0
  pollTimer = setInterval(() => {
    pollOnce()
  }, POLL_INTERVAL)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

async function pollOnce() {
  if (pollInFlight) return
  const mid = meetingId.value
  if (!mid) {
    stopPolling()
    return
  }
  pollInFlight = true
  pollAttempts += 1
  try {
    // 同步刷新会议结果（转录状态 / segments / file_url / error_message）
    try {
      const result = await meetingApi.getResult(mid)
      if (result && result.meeting_id === mid) {
        resultData.value = result
      }
    } catch {
      // 解析尚未就绪（如暂无 task）时忽略，等待下次轮询
    }
    // 刷新当前模板的纪要状态
    const params: { template?: MinutesTemplate; version?: number } = { template: selectedTemplate.value }
    try {
      const data = await minutesApi.getMinutes(mid, params)
      if (data.meeting_id === mid) {
        minutesData.value = data
        if (data.current && data.current.status !== 'generating') {
          regenerateError.value =
            data.current.status === 'error' ? data.current.error_message || '' : ''
        }
      }
    } catch {
      // 单次轮询失败不打断
    }
  } finally {
    pollInFlight = false
  }
  if (!shouldPoll.value || pollAttempts >= MAX_POLL_ATTEMPTS) {
    stopPolling()
  }
}

watch(shouldPoll, (need) => {
  if (need) startPolling()
  else stopPolling()
})

// ---- 笔记保存 ----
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

async function saveNote() {
  clearNoteSaveTimer()
  if (!noteDirty.value || noteSaving.value || !resultData.value) return
  const mid = meetingId.value
  const content = noteText.value
  noteSaving.value = true
  noteStatus.value = 'saving'
  let ok = false
  try {
    await meetingApi.updateNote(mid, content)
    ok = true
    if (noteText.value === content) {
      noteDirty.value = false
      noteStatus.value = 'saved'
      if (resultData.value) resultData.value.note = content
    } else {
      // 保存期间内容继续变化，保持未保存状态，结束后再补存一次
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

// ---- 音频播放 ----
const audioRef = ref<HTMLAudioElement | null>(null)
const isPlaying = ref(false)
const currentTime = ref(0)
const duration = ref(0)
const playbackRate = ref(1)
const audioError = ref(false)
const PLAYBACK_RATES = [1, 1.25, 1.5, 2, 0.75, 0.5]

const audioUrl = computed(() => resultData.value?.file_url || '')
const audioReady = computed(() => !!audioUrl.value && !audioError.value)
const progressPercent = computed(() => {
  if (!duration.value || duration.value <= 0) return 0
  return Math.min(100, Math.max(0, (currentTime.value / duration.value) * 100))
})
const rateLabel = computed(() =>
  `${Number.isInteger(playbackRate.value) ? playbackRate.value.toFixed(1) : playbackRate.value}x`
)
const audioHint = computed(() => {
  if (audioReady.value) return ''
  return audioError.value ? '音频加载失败' : '暂无音频'
})

function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '00:00'
  const total = Math.floor(sec)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

// ---- 音频-文字跟随 ----
const transcriptScrollRef = ref<HTMLElement | null>(null)
/** 用户手动滚动后暂停自动跟随；播放器 seek / 点击句 / 播放时重置 */
const userScrolled = ref(false)
let ignoreScrollUntil = 0

/** 可用于定位的转录句（sequence + start_ms/end_ms） */
const seekSegments = computed<TranscriptSegment[]>(() => {
  const segments = resultData.value?.segments
  if (!Array.isArray(segments)) return []
  return segments.filter((seg) => Number.isInteger(seg.sequence))
})

/** 转录句索引（供纪要证据角标悬浮列表展示文本摘要） */
const evidenceSegments = computed(() =>
  seekSegments.value.map((seg) => ({
    sequence: seg.sequence,
    text: seg.text || '',
    speaker_name: seg.speaker_name || null,
    start_ms: seg.start_ms,
  })),
)

function resetFollow() {
  userScrolled.value = false
}

function markUserScrolled() {
  userScrolled.value = true
}

function handleTranscriptScroll() {
  if (Date.now() < ignoreScrollUntil) return
  userScrolled.value = true
}

function seekAudioTo(timeMs: number, opts: { play?: boolean } = {}) {
  const audio = audioRef.value
  if (!audio || !audioReady.value) return
  const upper = Number.isFinite(duration.value) && duration.value > 0 ? duration.value : Infinity
  const targetSec = Math.min(upper, Math.max(0, timeMs / 1000))
  try {
    audio.currentTime = targetSec
  } catch {
    // 元数据未就绪时忽略
  }
  currentTime.value = targetSec
  if (opts.play && audio.paused) {
    audio.play().catch(() => {})
  }
}

const playback = useTranscriptPlayback<TranscriptSegment>({
  segments: () => seekSegments.value,
  currentTimeMs: () => currentTime.value * 1000,
  onSeek: ({ timeMs, sequence }) => {
    resetFollow()
    seekAudioTo(timeMs)
    // 点击证据 / 点击转录行后，确保右侧转录区滚动定位到对应句
    nextTick(() => {
      requestAnimationFrame(() => {
        scrollTranscriptToSequence(sequence)
      })
    })
  },
})
const { activeSequence, flashSequence, seekTo } = playback

/** 滚动右侧转录区，使指定句居中显示 */
function scrollTranscriptToSequence(sequence: number) {
  const container = transcriptScrollRef.value
  if (!container) return
  const el = container.querySelector<HTMLElement>(`[data-sequence="${sequence}"]`)
  if (!el) return
  const containerRect = container.getBoundingClientRect()
  const elRect = el.getBoundingClientRect()
  const elTopInContainer = elRect.top - containerRect.top + container.scrollTop
  const top = elTopInContainer - container.clientHeight / 2 + elRect.height / 2
  // 程序触发的平滑滚动会产生 scroll 事件，暂缓把其误判为"用户手动滚动"
  ignoreScrollUntil = Date.now() + 1200
  container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
}

// 播放进度 → 当前句高亮 + 自动滚动（用户未手动滚动时）
watch(activeSequence, async (seq) => {
  if (seq === null || userScrolled.value) return
  await nextTick()
  scrollTranscriptToSequence(seq)
})

/** 点击转录句：定位音频到该句起点（不自动播放） */
function handleTranscriptLineClick(entry: TranscriptEntry) {
  if (entry.sequence === null) return
  seekTo(entry.sequence)
}

/** 纪要证据角标/列表点击：定位到对应句并闪烁高亮 */
function handleEvidenceSeek(sequence: number) {
  if (seekTo(sequence) === null) {
    ElMessage.info(`未找到第 ${sequence} 句对应的转录内容`)
  }
}

function togglePlay() {
  const audio = audioRef.value
  if (!audio || !audioReady.value) return
  if (audio.paused) {
    audio.play().catch(() => {
      audioError.value = true
      isPlaying.value = false
    })
  } else {
    audio.pause()
  }
}

function skipBy(seconds: number) {
  const audio = audioRef.value
  if (!audio || !audioReady.value) return
  const upper = Number.isFinite(duration.value) && duration.value > 0 ? duration.value : Infinity
  const next = Math.min(upper, Math.max(0, audio.currentTime + seconds))
  audio.currentTime = next
  currentTime.value = next
  resetFollow()
}

function handleSeekInput(event: Event) {
  const audio = audioRef.value
  if (!audio || !audioReady.value) return
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  audio.currentTime = value
  currentTime.value = value
  resetFollow()
}

function handleTimeUpdate() {
  if (audioRef.value) currentTime.value = audioRef.value.currentTime
}

function syncDuration() {
  const audio = audioRef.value
  if (!audio) return
  if (Number.isFinite(audio.duration) && audio.duration >= 0) duration.value = audio.duration
  audio.playbackRate = playbackRate.value
}

function handleAudioPlay() {
  isPlaying.value = true
  resetFollow()
}

function handleAudioPause() {
  isPlaying.value = false
}

function handleAudioEnded() {
  isPlaying.value = false
}

function handleAudioError() {
  audioError.value = true
  isPlaying.value = false
}

function cycleRate() {
  const audio = audioRef.value
  if (!audio || !audioReady.value) return
  const idx = PLAYBACK_RATES.indexOf(playbackRate.value)
  const next = PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length]
  playbackRate.value = next
  audio.playbackRate = next
}

// ---- 转录条目（来自 /result 的 segments，回退 sentences_with_time） ----
interface TranscriptEntry {
  /** 转录句序号（可定位时非空） */
  sequence: number | null
  time: string
  speaker: string
  text: string
}

const transcriptEntries = computed<TranscriptEntry[]>(() => {
  const segments = resultData.value?.segments
  if (Array.isArray(segments) && segments.length > 0) {
    return segments.map((seg) => ({
      sequence: Number.isInteger(seg.sequence) ? seg.sequence : null,
      time: seg.start_ms !== null && seg.start_ms !== undefined ? formatTime((seg.start_ms || 0) / 1000) : '',
      speaker: stripSpeakerBrackets(
        seg.speaker_name || (seg.speaker_id !== null && seg.speaker_id !== undefined ? String(seg.speaker_id) : ''),
      ),
      text: seg.text || '',
    }))
  }
  const lines = resultData.value?.sentences_with_time || []
  return lines.map((line) => {
    const match = line.match(/^(\[\s*[\d:]+\s*~\s*[\d:]+\])\s*([^:]+)\s*:\s*(.*)$/)
    if (match) {
      return {
        sequence: null,
        time: normalizeTranscriptTime(match[1]),
        speaker: stripSpeakerBrackets(match[2]),
        text: match[3],
      }
    }
    return { sequence: null, time: '', speaker: '', text: line }
  })
})

/** 说话人 → 配色索引（按首次出现顺序），保证同一位说话人颜色稳定 */
const speakerColorIndexMap = computed(() => {
  const map = new Map<string, number>()
  let next = 0
  for (const entry of transcriptEntries.value) {
    const key = entry.speaker || '__unknown__'
    if (!map.has(key)) {
      map.set(key, next)
      next += 1
    }
  }
  return map
})

function getEntrySpeakerColor(entry: TranscriptEntry): string {
  return getSpeakerColorByIndex(speakerColorIndexMap.value.get(entry.speaker || '__unknown__') ?? 0)
}

const displayName = computed(() => resultData.value?.task_name || resultData.value?.meeting_name || '未命名会议')
const displayDate = computed(() => resultData.value?.create_time || '未知时间')

// ---- 数据加载 ----
async function loadDetail() {
  const mid = meetingId.value
  if (!mid) {
    ElMessage.error('无效的会议 ID')
    router.push('/dashboard')
    return
  }

  loading.value = true
  stopPolling()
  regenerating.value = false
  regenerateError.value = ''
  templateDialogOpen.value = false

  try {
    const [result, minutesPayload] = await Promise.all([
      meetingApi.getResult(mid),
      minutesApi
        .getMinutes(mid)
        .then((data) => ({ ok: true as const, data }))
        .catch(() => ({ ok: false as const })),
    ])

    if (!result) {
      ElMessage.error('未找到对应的会议记录')
      router.push('/dashboard')
      return
    }

    resultData.value = result
    minutesData.value = minutesPayload.ok ? minutesPayload.data : null
    playback.reset()
    userScrolled.value = false

    // 选中模板：优先当前纪要模板 → 会议模板 → 默认模板
    const current = minutesData.value?.current ?? result.minutes ?? null
    selectedTemplate.value = normalizeMinutesTemplate(
      current?.template || minutesData.value?.meeting_template || result.template,
    )

    // 笔记与播放器状态初始化
    clearNoteSaveTimer()
    noteText.value = result.note || ''
    noteDirty.value = false
    noteSaving.value = false
    noteStatus.value = 'idle'
    audioError.value = false
    isPlaying.value = false
    currentTime.value = 0
    duration.value = 0

    // 记录到左侧栏最近会议快捷入口
    meetingStore.recordRecentMeeting(mid, displayName.value)

    if (shouldPoll.value) startPolling()
  } catch (e: any) {
    ElMessage.error(getErrorDetail(e, '加载失败'))
  } finally {
    loading.value = false
  }
}

// ---- 复制 / 导出 Markdown ----
function buildTranscriptLines(): string[] {
  const segments = resultData.value?.segments || []
  if (segments.length > 0) {
    return segments.map((seg) => {
      const start = formatTime((seg.start_ms ?? 0) / 1000)
      const end = formatTime((seg.end_ms ?? seg.start_ms ?? 0) / 1000)
      return `[ ${start} ~ ${end} ] ${seg.speaker_name || '未知发言人'} : ${seg.text}`
    })
  }
  return resultData.value?.sentences_with_time || []
}

function buildMarkdownText(): string {
  const title = resultData.value?.task_name || resultData.value?.meeting_name || '会议纪要'
  const lines: string[] = [`# ${title}`]
  const minutes = currentMinutes.value
  if (minutes && minutes.status === 'complete' && minutes.content) {
    const label = minutes.template_label || getMinutesTemplateLabel(minutes.template)
    lines.push('', `> 纪要模板：${label} · 第 ${minutes.version} 版`, '')
    lines.push(minutesToMarkdown(minutes.template, minutes.content))
  } else if (minutes && minutes.status === 'error') {
    lines.push('', `> 纪要生成失败：${minutes.error_message || '未知错误'}`)
  } else if (minutes && minutes.status === 'generating') {
    lines.push('', '> 纪要正在生成中…')
  }
  const transcriptLines = buildTranscriptLines()
  if (transcriptLines.length > 0) {
    lines.push('', '## 完整转写', '', ...transcriptLines)
  }
  return lines.join('\n')
}

function copyToClipboard() {
  const text = buildMarkdownText()
  if (!text || !resultData.value) {
    ElMessage.warning('暂无可复制的内容')
    return
  }
  if (navigator.clipboard) {
    navigator.clipboard.writeText(text).then(
      () => ElMessage.success('已复制到剪贴板'),
      () => fallbackCopy(text),
    )
  } else {
    fallbackCopy(text)
  }
}

function fallbackCopy(text: string) {
  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.style.position = 'fixed'
  textarea.style.top = '0'
  textarea.style.left = '0'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.focus()
  textarea.select()
  try {
    document.execCommand('copy')
    ElMessage.success('已复制到剪贴板')
  } catch {
    ElMessage.error('复制失败，请手动选择')
  } finally {
    document.body.removeChild(textarea)
  }
}

function exportMarkdown() {
  const md = buildMarkdownText()
  const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${resultData.value?.task_name || 'meeting'}-${meetingId.value}.md`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

onMounted(loadDetail)

// 从左侧最近会议入口切换到其他会议详情时（同一路由组件复用）重新加载
watch(meetingId, (next, prev) => {
  if (!next || next === prev) return
  activeView.value = 'minutes'
  transcriptSide.value = 'right'
  transcriptShrunk.value = false
  loadDetail()
})

onBeforeUnmount(() => {
  stopPolling()
  clearNoteSaveTimer()
  playback.reset()
  // 离开页面时若仍有未保存的笔记修改，尝试补存一次（不阻塞跳转）
  if (noteDirty.value && resultData.value) {
    meetingApi.updateNote(meetingId.value, noteText.value).catch(() => {})
  }
  audioRef.value?.pause()
})
</script>

<template>
  <DefaultLayout>
    <div v-loading="loading" class="detail-page">
      <div
        class="detail-columns"
        :class="{
          'transcript-left': transcriptSide === 'left',
          'is-shrunk': transcriptShrunk,
        }"
      >
        <!-- ========== 左侧：纪要 / Chat ========== -->
        <section class="pane pane-minutes" :class="{ collapsed: minutesCollapsed }">
          <header class="minutes-header">
            <div class="minutes-top">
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
              <!-- 仅保留「纪要 / Chat」切换 -->
              <nav class="view-tabs">
                <button
                  type="button"
                  class="view-tab"
                  :class="{ active: activeView === 'minutes' }"
                  @click="activeView = 'minutes'"
                >
                  <span class="view-tab-dot" aria-hidden="true"></span>纪要
                </button>
                <button
                  type="button"
                  class="view-tab"
                  :class="{ active: activeView === 'chat' }"
                  @click="activeView = 'chat'"
                >
                  <span class="view-tab-dot" aria-hidden="true"></span>Chat
                </button>
              </nav>
              <div class="minutes-actions">
                <!-- 模板切换入口（置于操作区第一位，点击弹出模板选择弹窗） -->
                <button
                  type="button"
                  class="template-switch-btn"
                  :disabled="!resultData || regenerating || isMinutesGenerating"
                  :title="`当前模板：${getMinutesTemplateLabel(selectedTemplate)}，点击切换模板`"
                  @click="openTemplateDialog"
                >
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M8 5h11l3 3v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z" />
                    <path d="M19 5v6h6" />
                    <path d="M11 15h7M11 19h5" />
                  </svg>
                  <span class="template-switch-label">{{ getMinutesTemplateLabel(selectedTemplate) }}</span>
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M6 9l6 6 6-6" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="round-btn"
                  title="复制纪要"
                  aria-label="复制纪要"
                  @click="copyToClipboard"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="9" y="9" width="11" height="11" rx="2.5" />
                    <path d="M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="round-btn"
                  title="导出 Markdown"
                  aria-label="导出 Markdown"
                  @click="exportMarkdown"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M12 4v11M7 11l5 5 5-5" />
                    <path d="M5 20h14" />
                  </svg>
                </button>
              </div>
            </div>
          </header>

          <!-- 纪要视图 -->
          <div v-show="activeView === 'minutes'" class="minutes-body">
            <!-- ===== 纪要（按当前模板渲染） ===== -->
            <div class="minutes-pane">
              <!-- 生成中 -->
              <div v-if="isMinutesGenerating" class="minutes-state">
                <el-skeleton :rows="5" animated />
                <p class="state-text">
                  正在生成纪要…（模板：{{ getMinutesTemplateLabel(selectedTemplate) }}）
                </p>
                <p class="state-hint">生成完成后将自动展示，请稍候</p>
              </div>

              <!-- 生成失败 -->
              <div
                v-else-if="currentMinutes && currentMinutes.status === 'error'"
                class="minutes-state"
              >
                <div class="state-icon state-icon-error" aria-hidden="true">⚠</div>
                <p class="state-title">纪要生成失败</p>
                <p class="state-error">{{ currentMinutes.error_message || regenerateError || '未知错误' }}</p>
                <button
                  type="button"
                  class="toolbar-btn primary"
                  :disabled="regenerating"
                  @click="handleRegenerate()"
                >
                  {{ regenerating ? '重试中…' : '重试' }}
                </button>
              </div>

              <!-- 纪要内容 -->
              <MinutesRenderer
                v-else-if="currentMinutes && currentMinutes.content"
                :key="`${currentMinutes.id}`"
                :template="currentMinutes.template"
                :content="currentMinutes.content"
                :segments="evidenceSegments"
                :on-seek="handleEvidenceSeek"
              />

              <!-- 空状态：解析中 / 解析失败 / 未生成 -->
              <div v-else class="minutes-state">
                <template v-if="isMeetingProcessing">
                  <el-skeleton :rows="4" animated />
                  <p class="state-text">会议正在解析中，纪要将自动生成…</p>
                </template>
                <template v-else-if="isTranscriptionError">
                  <div class="state-icon state-icon-error" aria-hidden="true">⚠</div>
                  <p class="state-title">会议解析失败</p>
                  <p class="state-error">{{ resultData?.error_message || '会议解析异常，请稍后重试' }}</p>
                </template>
                <template v-else>
                  <div class="state-icon" aria-hidden="true">📝</div>
                  <p class="state-title">尚未生成「{{ getMinutesTemplateLabel(selectedTemplate) }}」纪要</p>
                  <p class="state-hint">可点击下方按钮按当前模板生成纪要</p>
                  <button
                    type="button"
                    class="toolbar-btn primary"
                    :disabled="regenerating || !resultData"
                    @click="handleRegenerate()"
                  >
                    {{ regenerating ? '生成中…' : '生成纪要' }}
                  </button>
                </template>
              </div>

              <p
                v-if="regenerateError && !isMinutesGenerating && currentMinutes?.status !== 'error'"
                class="regenerate-error"
              >
                {{ regenerateError }}
              </p>
            </div>
          </div>

          <!-- Chat 视图：固定当前会议，仅可选知识库 -->
          <!-- 使用 v-show 保留组件实例：切换「纪要 / Chat」时聊天记录与已选知识库不丢失 -->
          <div v-show="activeView === 'chat'" class="minutes-chat">
            <MeetingChatPanel :key="meetingId" :meeting-id="meetingId" :meeting-name="displayName" />
          </div>
        </section>

        <!-- ========== 笔记区域（独立圆角矩形，浅米色背景） ========== -->
        <section class="pane pane-notes" :class="{ collapsed: notesCollapsed }">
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
                :disabled="!noteDirty || noteSaving || !resultData"
                title="保存笔记 (Ctrl + S)"
                aria-label="保存笔记"
                @click="saveNote"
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
            @keydown.ctrl.s.prevent="saveNote"
            @keydown.meta.s.prevent="saveNote"
          />
        </section>

        <!-- ========== 转录区域（独立圆角矩形，含语音播放器） ========== -->
        <section class="pane pane-transcript" :class="{ shrunk: transcriptShrunk }">
          <div class="side-header transcript-header">
            <div class="transcript-title-wrap">
              <span class="title-dot dot-green" aria-hidden="true"></span>
              <h2 class="transcript-title" :title="displayName">{{ displayName }}</h2>
              <span class="transcript-date">{{ displayDate }}</span>
            </div>
            <div class="transcript-tools">
              <button
                type="button"
                class="icon-action-btn"
                :class="{ active: transcriptSide === 'left' }"
                title="平移"
                aria-label="平移"
                @click="toggleTranscriptSide"
              >
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                  <rect x="4" y="4" width="16" height="16" rx="4" />
                  <path d="M12 4v16" />
                  <template v-if="transcriptSide === 'right'">
                    <path d="M4 12h8" />
                  </template>
                  <template v-else>
                    <path d="M12 12h8" />
                  </template>
                </svg>
              </button>
              <button
                type="button"
                class="icon-action-btn"
                :class="{ active: transcriptShrunk }"
                :title="transcriptShrunk ? '还原' : '缩小'"
                :aria-label="transcriptShrunk ? '还原' : '缩小'"
                @click="toggleTranscriptShrunk"
              >
                <svg v-if="!transcriptShrunk" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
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
          <div
            ref="transcriptScrollRef"
            class="transcript-scroll"
            @wheel.passive="markUserScrolled"
            @touchmove.passive="markUserScrolled"
            @pointerdown="markUserScrolled"
            @scroll.passive="handleTranscriptScroll"
          >
            <template v-if="transcriptEntries.length > 0">
              <div
                v-for="(entry, idx) in transcriptEntries"
                :key="entry.sequence ?? `line-${idx}`"
                class="transcript-line"
                :class="{
                  plain: !entry.speaker,
                  clickable: entry.sequence !== null,
                  active: entry.sequence !== null && entry.sequence === activeSequence,
                  flash: entry.sequence !== null && entry.sequence === flashSequence,
                }"
                :data-sequence="entry.sequence ?? undefined"
                @click="handleTranscriptLineClick(entry)"
              >
                <div v-if="entry.speaker || entry.time" class="tl-head">
                  <span
                    v-if="entry.speaker"
                    class="tl-speaker-name"
                    :style="{ color: getEntrySpeakerColor(entry) }"
                  >{{ entry.speaker }}</span>
                  <span v-if="entry.time" class="tl-time">{{ entry.time }}</span>
                </div>
                <div class="tl-text">{{ entry.text }}</div>
              </div>
            </template>
            <div v-else class="transcript-empty">
              {{ isMeetingProcessing ? '会议正在解析中，转录内容稍后展示' : '暂无转录内容' }}
            </div>
          </div>

          <!-- 底部：语音播放器 -->
          <footer class="audio-player" :title="audioHint">
            <div class="player-progress">
              <input
                class="player-range"
                type="range"
                min="0"
                :max="duration || 0"
                step="0.1"
                :value="currentTime"
                :disabled="!audioReady"
                :style="{ '--progress': `${progressPercent}%` }"
                aria-label="播放进度"
                @input="handleSeekInput"
              />
            </div>
            <div class="player-controls">
              <div class="player-left">
                <span class="player-time">{{ formatTime(currentTime) }} / {{ formatTime(duration) }}</span>
                <span v-if="audioHint" class="player-hint">{{ audioHint }}</span>
              </div>
              <div class="player-main">
                <button
                  type="button"
                  class="player-skip"
                  :disabled="!audioReady"
                  title="后退 15 秒"
                  aria-label="后退 15 秒"
                  @click="skipBy(-15)"
                >
                  <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3" />
                    <path d="M4.5 4.5v3.7h3.7" />
                    <text x="12.4" y="15.3" text-anchor="middle" font-size="6.8" font-weight="700" fill="currentColor" stroke="none">15</text>
                  </svg>
                </button>
                <button
                  type="button"
                  class="player-play"
                  :disabled="!audioReady"
                  :title="isPlaying ? '暂停' : '播放'"
                  :aria-label="isPlaying ? '暂停' : '播放'"
                  @click="togglePlay"
                >
                  <svg v-if="isPlaying" width="16" height="16" viewBox="0 0 24 24">
                    <rect x="7" y="5" width="3.6" height="14" rx="1" fill="currentColor" />
                    <rect x="13.4" y="5" width="3.6" height="14" rx="1" fill="currentColor" />
                  </svg>
                  <svg v-else width="16" height="16" viewBox="0 0 24 24">
                    <path d="M8 5.2v13.6L19 12z" fill="currentColor" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="player-skip"
                  :disabled="!audioReady"
                  title="前进 15 秒"
                  aria-label="前进 15 秒"
                  @click="skipBy(15)"
                >
                  <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" />
                    <path d="M19.5 4.5v3.7h-3.7" />
                    <text x="11.6" y="15.3" text-anchor="middle" font-size="6.8" font-weight="700" fill="currentColor" stroke="none">15</text>
                  </svg>
                </button>
              </div>
              <button
                type="button"
                class="player-rate"
                :disabled="!audioReady"
                title="切换播放倍速"
                @click="cycleRate"
              >
                {{ rateLabel }}
              </button>
            </div>
            <audio
              ref="audioRef"
              class="player-audio"
              :src="audioUrl || undefined"
              preload="metadata"
              @loadedmetadata="syncDuration"
              @durationchange="syncDuration"
              @timeupdate="handleTimeUpdate"
              @play="handleAudioPlay"
              @pause="handleAudioPause"
              @ended="handleAudioEnded"
              @error="handleAudioError"
            />
          </footer>
        </section>
      </div>
    </div>

    <!-- ========== 模板选择弹窗（与创建会议相同样式；悬浮卡片按是否已生成显示操作按钮） ========== -->
    <div v-if="templateDialogOpen" class="template-dialog-overlay" @click.self="closeTemplateDialog">
      <div class="template-dialog" role="dialog" aria-modal="true" aria-label="选择模板">
        <div class="template-dialog-header">
          <div class="template-dialog-title">
            <h2>选择模板</h2>
          </div>
          <button type="button" class="template-dialog-close" title="关闭" aria-label="关闭" @click="closeTemplateDialog">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>
        <div class="template-dialog-body">
          <MinutesTemplatePicker
            v-model="templateDialogSelection"
            show-actions
            :active-template="selectedTemplate"
            :has-version="templateHasVersion"
            :busy="regenerating || isMinutesGenerating"
            @generate="handleTemplateGenerate"
            @switch="handleTemplateSwitch"
          />
        </div>
      </div>
    </div>
  </DefaultLayout>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.detail-page {
  height: 100%;
  min-height: 0;
  // 缩小内边距：detail-page 与 detail-columns 之间的间隙更紧凑
  padding: 6px;
  display: flex;
  flex-direction: column;
  // 间隙填充色
  background: rgb(223, 225, 229);
}

// 绝对定位布局：平移 / 缩小切换时对 left/top/width/height 做过渡动画
.detail-columns {
  --gap: 6px;
  // 左右两侧 60% / 40%
  --left-width: calc((100% - var(--gap)) * 0.6);
  --right-width: calc(100% - var(--gap) - var(--left-width));
  --notes-collapsed-height: 54px;
  --minutes-collapsed-height: 58px;
  --transcript-shrunk-height: clamp(176px, 24vh, 220px);
  position: relative;
  flex: 1;
  min-height: 0;
  // 平移 / 缩小状态切换时的卡片位置与尺寸动画
  .pane {
    position: absolute;
    transition:
      left 0.36s cubic-bezier(0.22, 1, 0.36, 1),
      top 0.36s cubic-bezier(0.22, 1, 0.36, 1),
      width 0.36s cubic-bezier(0.22, 1, 0.36, 1),
      height 0.36s cubic-bezier(0.22, 1, 0.36, 1);
    will-change: left, top, width, height;
  }

  // 默认态（右侧，未缩小）：纪要通栏；笔记折叠为右上标题条；转录区占右下
  .pane-minutes {
    left: 0;
    top: 0;
    width: var(--left-width);
    height: 100%;
  }

  .pane-notes {
    left: calc(var(--left-width) + var(--gap));
    top: 0;
    width: var(--right-width);
    height: var(--notes-collapsed-height);
  }

  .pane-transcript {
    left: calc(var(--left-width) + var(--gap));
    top: calc(var(--notes-collapsed-height) + var(--gap));
    width: var(--right-width);
    height: calc(100% - var(--notes-collapsed-height) - var(--gap));
  }

  // 缩小（右侧）：笔记区域自动扩展，转录区收缩为右下底部卡片
  &.is-shrunk:not(.transcript-left) {
    .pane-notes {
      height: calc(100% - var(--transcript-shrunk-height) - var(--gap));
    }

    .pane-transcript {
      left: calc(var(--left-width) + var(--gap));
      top: calc(100% - var(--transcript-shrunk-height));
      width: var(--right-width);
      height: var(--transcript-shrunk-height);
    }
  }

  // 平移至左侧：纪要压缩为左上标题栏，转录区占左下，笔记占右侧整列
  &.transcript-left {
    .pane-minutes {
      height: var(--minutes-collapsed-height);
    }

    .pane-transcript {
      left: 0;
      top: calc(var(--minutes-collapsed-height) + var(--gap));
      width: var(--left-width);
      height: calc(100% - var(--minutes-collapsed-height) - var(--gap));
    }

    .pane-notes {
      left: calc(var(--left-width) + var(--gap));
      top: 0;
      width: var(--right-width);
      height: 100%;
    }
  }

  // 平移 + 缩小：转录区收缩为左下底部卡片，纪要占左上
  &.transcript-left.is-shrunk {
    .pane-minutes {
      height: calc(100% - var(--transcript-shrunk-height) - var(--gap));
    }

    .pane-transcript {
      left: 0;
      top: calc(100% - var(--transcript-shrunk-height));
      width: var(--left-width);
      height: var(--transcript-shrunk-height);
    }
  }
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

.pane-minutes {
  background: #FFFFFF;
}

.pane-notes {
  // 笔记书写区背景色
  background: rgb(247, 246, 243);
  padding: 14px 18px 12px;
}

.pane-transcript {
  padding: 14px 18px 12px;
}

// 默认态/平移态：笔记区域折叠为标题栏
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

// 平移态：纪要区域被压缩为一条标题栏，仅保留顶部切换与操作
.pane-minutes.collapsed {
  .minutes-pane,
  .minutes-chat {
    display: none;
  }

  // 折叠态只保留顶部切换与模板按钮，隐藏复制/导出图标
  .minutes-actions .round-btn,
  .template-switch-btn .template-switch-label,
  .template-switch-btn svg:last-child {
    display: none;
  }

  .minutes-header {
    height: 100%;
    padding: 0 16px;
    border-bottom: none;
    display: flex;
    align-items: center;
  }

  .minutes-top {
    width: 100%;
    padding-bottom: 0;
  }
}

.pane-transcript.shrunk {
  padding-bottom: 8px;

  .transcript-scroll {
    min-height: 0;
  }

  .audio-player {
    margin-top: 4px;
    padding: 4px 0 0;
    border-top: none;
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

.title-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.dot-blue { background: #4B7FE3; }
.dot-amber { background: #F5B400; }
.dot-cyan { background: #06B6D4; }
.dot-green { background: #10B981; }

// ============================================================
// 左侧：纪要 / Chat
// ============================================================
.minutes-header {
  flex-shrink: 0;
  padding: 12px 16px;
  background: #FFFFFF;
  border-bottom: 1px solid var(--color-stone-100);
}

.minutes-top {
  display: flex;
  align-items: center;
  gap: 8px;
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

// 「纪要 / Chat」视图切换
.view-tabs {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: 999px;
  background: var(--color-stone-100);
  flex-shrink: 0;
}

.view-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border: none;
  border-radius: 999px;
  background: transparent;
  color: var(--color-stone-500);
  font-size: 13px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.18s ease, color 0.18s ease, box-shadow 0.18s ease;

  .view-tab-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--color-stone-300);
    transition: background 0.18s ease;
  }

  &:hover {
    color: var(--color-stone-800);
  }

  &.active {
    background: #FFFFFF;
    color: var(--color-stone-900);
    box-shadow: 0 1px 3px rgba(16, 18, 22, 0.12);

    .view-tab-dot { background: #4B7FE3; }
  }
}

.minutes-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  min-width: 0;
}

// ---- 模板切换按钮（纪要面板右上角，样式参考设计稿：文档图标 + 模板名 + 下拉箭头） ----
.template-switch-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  max-width: 260px;
  padding: 0 10px;
  margin-left: 0;
  margin-right: 2px;
  border: 1px solid var(--color-stone-200);
  border-radius: 9px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-family: var(--font-body);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;

  &:hover:not(:disabled) {
    border-color: var(--color-stone-400);
    background: var(--color-stone-50);
    color: var(--color-stone-900);
  }

  &:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }
}

.template-switch-label {
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

// ---- 模板选择弹窗（与创建会议弹窗同款；页面内使用 fixed 定位，不依赖 scope 样式） ----
.template-dialog-overlay {
  position: fixed;
  inset: 0;
  z-index: 1200;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(16, 18, 22, 0.42);
  backdrop-filter: blur(3px);
}

.template-dialog {
  width: min(860px, 100%);
  max-height: calc(100vh - 48px);
  display: flex;
  flex-direction: column;
  border-radius: 18px;
  background: #FFFFFF;
  box-shadow: var(--shadow-xl);
  overflow: hidden;
  animation: modalIn 0.2s ease-out;
}

.template-dialog-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 24px 14px;
}

.template-dialog-title {
  display: flex;
  align-items: center;
  gap: 10px;

  h2 {
    margin: 0;
    font-family: var(--font-body);
    font-size: 18px;
    font-weight: 700;
    color: var(--color-stone-800);
  }
}

.template-dialog-close {
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--color-stone-500);
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-800);
  }
}

.template-dialog-body {
  padding: 4px 24px 22px;
  overflow-y: auto;
}

.minutes-chat {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.minutes-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 22px 28px;
}

// ---- 纪要状态按钮（空态/失败重试） ----
.toolbar-btn {
  height: 32px;
  padding: 0 14px;
  border: 1px solid var(--color-stone-200);
  border-radius: 9px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-family: var(--font-body);
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-50);
    border-color: var(--color-stone-300);
  }

  &.primary {
    background: var(--color-stone-800);
    border-color: var(--color-stone-800);
    color: #FFFFFF;

    &:hover:not(:disabled) {
      background: var(--color-stone-900);
      border-color: var(--color-stone-900);
    }
  }

  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

// ---- 纪要状态（生成中 / 失败 / 空） ----
.minutes-pane {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.minutes-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 36px 16px 28px;
  text-align: center;

  :deep(.el-skeleton) {
    width: 100%;
    max-width: 520px;
    margin-bottom: 8px;
  }
}

.state-icon {
  width: 46px;
  height: 46px;
  border-radius: 14px;
  background: var(--color-stone-100);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  margin-bottom: 2px;

  &.state-icon-error {
    background: var(--color-error-bg);
    color: var(--color-error);
  }
}

.state-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.state-text {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-stone-700);
}

.state-hint {
  font-size: 13px;
  color: var(--color-stone-400);
  line-height: 1.6;
}

.state-error {
  max-width: 560px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--color-error);
  word-break: break-word;
  white-space: pre-wrap;
}

.regenerate-error {
  margin-top: 10px;
  padding: 8px 12px;
  border-radius: 9px;
  background: var(--color-error-bg);
  color: var(--color-error);
  font-size: 13px;
  line-height: 1.6;
  word-break: break-word;
}

// ---- 模板切换按钮（窄屏时仅显示图标） ----
@media (max-width: 640px) {
  .template-switch-btn {
    max-width: 140px;
    padding: 0 8px;
  }
}

// ============================================================
// 笔记 + 转录 + 播放器
// ============================================================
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

// 转录顶部：仅会议标题 + 会议时间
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
  font-size: 15px;
  font-weight: 700;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.transcript-date {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--color-stone-400);
  white-space: nowrap;
}

.transcript-tools {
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

  &:active {
    transform: scale(0.94);
  }
}

// ---- 笔记 ----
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

// ---- 转录列表（彩色说话人 + 灰色时间 + 正文） ----
.transcript-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 0;
  padding-right: 2px;
}

.transcript-line {
  padding: 10px 8px;
  border-radius: 10px;
  border-left: 3px solid transparent;
  transition: background 0.2s ease, border-color 0.2s ease;

  &.plain {
    .tl-text { color: var(--color-stone-600); }
  }

  &.clickable {
    cursor: pointer;

    &:hover {
      background: var(--color-stone-50);
    }
  }

  // 当前播放句高亮
  &.active {
    background: #F2F6FE;
    border-left-color: #4B7FE3;

    .tl-text {
      color: var(--color-stone-900);
    }
  }

  // 点击定位后的闪烁高亮
  &.flash {
    animation: transcript-flash 0.5s ease-in-out 2;
  }
}

@keyframes transcript-flash {
  0%, 100% { background: #F2F6FE; }
  50% { background: #DCE9FF; }
}

.tl-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
  margin-bottom: 4px;
}

.tl-speaker-name {
  flex-shrink: 0;
  max-width: 60%;
  font-size: 14px;
  line-height: 21px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.tl-time {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 21px;
  color: var(--color-stone-400);
}

.tl-text {
  font-size: 14px;
  line-height: 1.7;
  color: var(--color-stone-800);
  white-space: pre-wrap;
  word-wrap: break-word;
  word-break: break-word;
}

.transcript-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 12px;
  color: var(--color-stone-400);
  font-size: 13px;
  text-align: center;
}

// ---- 音频播放器 ----
.audio-player {
  flex-shrink: 0;
  margin-top: 6px;
  padding: 8px 0 0;
  border-top: 1px solid var(--color-stone-100);
  background: #FFFFFF;
}

.player-progress {
  display: flex;
  align-items: center;
}

.player-range {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 4px;
  margin: 8px 0;
  border-radius: 999px;
  outline: none;
  cursor: pointer;
  background: linear-gradient(
    to right,
    var(--color-stone-800) var(--progress, 0%),
    var(--color-stone-200) var(--progress, 0%)
  );

  &::-webkit-slider-thumb {
    -webkit-appearance: none;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: var(--color-stone-800);
    border: 2px solid #FFFFFF;
    box-shadow: 0 1px 4px rgba(16, 18, 22, 0.25);
    cursor: pointer;
  }

  &::-moz-range-thumb {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--color-stone-800);
    border: 2px solid #FFFFFF;
    cursor: pointer;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.5;
  }
}

.player-controls {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  gap: 10px;
}

.player-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.player-time {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--color-stone-500);
  white-space: nowrap;
}

.player-hint {
  font-size: 11px;
  color: var(--color-stone-400);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.player-main {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
}

.player-skip {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: none;
  background: transparent;
  color: var(--color-stone-600);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }
}

.player-play {
  width: 40px;
  height: 40px;
  border-radius: 50%;
  border: none;
  background: var(--color-stone-800);
  color: #FFFFFF;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.15s ease, transform 0.15s ease;

  &:hover:not(:disabled) { background: var(--color-stone-900); }
  &:active:not(:disabled) { transform: scale(0.95); }
  &:disabled {
    background: var(--color-stone-300);
    cursor: not-allowed;
  }
}

.player-rate {
  justify-self: end;
  padding: 4px 10px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  font-family: var(--font-body);
  font-size: 12px;
  font-weight: 600;
  color: var(--color-stone-700);
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    border-color: var(--color-stone-300);
  }

  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

.player-audio {
  display: none;
}

// ============================================================
// 响应式：窄屏改为纵向堆叠（取消绝对定位，避免布局重叠）
// ============================================================
@include respond-to(lg) {
  .detail-page {
    height: auto;
    min-height: 100%;
  }

  .detail-columns {
    display: flex;
    flex-direction: column;
    gap: 6px;

    .pane {
      position: static;
      width: 100%;
      transition: none;
    }

    .pane-minutes { order: 1; height: 480px; }
    .pane-notes { order: 2; height: 280px; }
    .pane-transcript { order: 3; height: 420px; }

    .pane-minutes.collapsed { height: auto; }
    .pane-notes.collapsed { height: auto; }

    // 平移态：转录区排在纪要之后、笔记之前
    &.transcript-left {
      .pane-transcript { order: 2; height: 420px; }
      .pane-notes { order: 3; }
    }

    // 缩小态：转录区高度收缩
    &.is-shrunk {
      .pane-transcript { height: 260px; }
    }
  }
}

@include respond-to(md) {
  .detail-page {
    padding: 6px 8px 8px;
  }

  .minutes-header {
    padding: 12px 16px;
  }

  .minutes-body {
    padding: 14px 16px 22px;
  }

  .pane-notes,
  .pane-transcript {
    padding: 12px 16px 10px;
  }

  .audio-player {
    padding: 8px 0 0;
  }
}

@include respond-to(sm) {
  .detail-page {
    padding: 6px;
  }

  .detail-columns {
    .pane-minutes { height: auto; }
    .pane-notes { height: 220px; }
    .pane-transcript { height: 340px; }

    &.is-shrunk .pane-transcript { height: 220px; }
  }

  .pane-minutes .minutes-body {
    overflow-y: visible;
  }

  .player-skip {
    width: 28px;
    height: 28px;
  }

  .player-main {
    gap: 8px;
  }
}
</style>
