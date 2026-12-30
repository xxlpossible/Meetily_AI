<script setup lang="ts">
// ============================================================
// MeetingDetailView — 会议纪要详情
// 布局：左侧纪要展示（顶栏仅「纪要 / Chat」切换，内嵌模块 Tab），
//       右侧笔记书写区 + 独立实时转录区域（含语音播放器，支持平移/缩小）
// ============================================================
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import MeetingChatPanel from '@/components/MeetingChatPanel.vue'
import { meetingApi } from '@/api'
import { useMeetingStore } from '@/stores'
import type { MeetingResultData } from '@/api/types'
import { renderMarkdown, renderInline } from '@/utils/markdown'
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
const activeModule = ref('summary')
// 左侧区域视图：纪要 / 对话
const activeView = ref<'minutes' | 'chat'>('minutes')

const meetingId = computed(() => route.params.meetingId as string)

// ---- 布局状态 ----
// 实时转录默认位于右侧；平移后移到左侧，纪要区域自动压缩，笔记区域自动扩展
const transcriptSide = ref<'right' | 'left'>('right')
// 实时转录缩小：默认占比更大，缩小后让出空间给笔记区域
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

// ---- 模块定义 ----
interface ModuleDef {
  key: string
  label: string
  icon: string
  iconClass?: string
}

// 是否显示实时转录（need_summary=false，无 AI 纪要）
const showRealtimeTranscript = computed(() => resultData.value?.need_summary === false)

const modules = computed<ModuleDef[]>(() => {
  // 实时转录模式：无 AI 纪要，左侧仅展示空状态，转录在右侧下方
  if (showRealtimeTranscript.value) return []

  // AI 纪要模式：根据 task_result 动态生成模块
  const list: ModuleDef[] = []
  if (getValue('summary')) {
    list.push({ key: 'summary', label: '摘要', icon: '📝', iconClass: 'section-icon-amber' })
  }
  if (getValue('complete_text')) {
    list.push({ key: 'complete_text', label: '完整转写', icon: '📄', iconClass: 'section-icon-blue' })
  }
  if (getActionItems().length > 0) {
    list.push({ key: 'action_items', label: '行动项', icon: '✅', iconClass: 'section-icon-green' })
  }
  if (getThemeSegmentation().length > 0) {
    list.push({ key: 'themes', label: '讨论主题', icon: '🏷', iconClass: 'section-icon-purple' })
  }
  return list
})

const emptyDescription = computed(() =>
  showRealtimeTranscript.value
    ? '本次会议未生成 AI 纪要，可在右侧查看实时转录与笔记'
    : '纪要内容尚未生成或为空'
)

function switchModule(key: string) {
  activeModule.value = key
}

// 从 task_result 解析出的结构化数据
const taskResult = computed(() => {
  const data = resultData.value?.task_result
  if (!data || typeof data === 'string') return { raw: data }
  return data
})

// ---- 辅助方法 ----

/** 从多个可能的 key 获取第一个有值的字符串 */
function getValue(...keys: string[]): string {
  for (const k of keys) {
    const v = taskResult.value[k]
    if (v && typeof v === 'string' && v.trim()) return v.trim()
    if (v && typeof v === 'object') {
      const str = Object.values(v).filter(Boolean).join('\n')
      if (str) return str
    }
  }
  return ''
}

/** 获取时间戳转写句子数组 */
function getSentences(): string[] {
  const s = taskResult.value['sentences_with_time']
  if (Array.isArray(s)) return s
  if (typeof s === 'string') return s.split('\n').filter(Boolean)
  return []
}

/** 获取行动项列表 */
function getActionItems(): string[] {
  const action = taskResult.value['action']
  if (!action) return []
  if (Array.isArray(action)) return action as string[]
  if (typeof action === 'string') {
    const lines = action.split(/[\n\r]+/)
    return lines
      .map((l) => l.replace(/^[\s\-•\d.]+/, '').trim())
      .filter((l) => l.length > 0)
  }
  return []
}

/** 获取主题分割列表 */
function getThemeSegmentation(): string[] {
  const t = taskResult.value['theme_segmentation']
  if (!t) return []
  if (Array.isArray(t)) return t as string[]
  if (typeof t === 'string') {
    return t
      .split(/[\n\r]+/)
      .map((l) => l.replace(/^[\s\-\d.]+/, '').trim())
      .filter((l) => l.length > 0)
  }
  return []
}

/** 行内 Markdown（无包裹 <p>） */
function mdInline(text: string): string {
  try {
    return renderInline(text)
  } catch {
    return escapeHtml(text)
  }
}

/** 获取实时转录文本行列表 */
function getRealtimeLines(): string[] {
  const lines = resultData.value?.realtime_asr_text
  if (Array.isArray(lines) && lines.length > 0) return lines
  return []
}

/**
 * 获取详情页要展示的转录内容。
 * 无纪要会议只使用实时转录；AI 纪要会议优先使用实时转录，缺失时回退到时间戳转写。
 */
function getTranscriptLines(): string[] {
  const realtimeLines = getRealtimeLines()
  if (realtimeLines.length > 0) return realtimeLines
  if (resultData.value?.need_summary === true) return getSentences()
  return []
}

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

// ---- 实时转录条目 ----
interface TranscriptEntry {
  time: string
  speaker: string
  text: string
}

const transcriptEntries = computed<TranscriptEntry[]>(() => {
  const isRealtime = getRealtimeLines().length > 0
  return getTranscriptLines().map((line) => {
    const match = isRealtime
      ? line.match(/^(\[\s*[\d:]+\s*~\s*[\d:]+\])\s*(\[[^\]]+\])\s*:\s*(.*)$/)
      : line.match(/^(\[\s*[\d:]+\s*~\s*[\d:]+\])\s*([^:]+)\s*:\s*(.*)$/)
    if (match) {
      return { time: match[1], speaker: stripSpeakerBrackets(match[2]), text: match[3] }
    }
    return { time: '', speaker: '', text: line }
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

function formatEntryTime(time: string): string {
  return normalizeTranscriptTime(time)
}

const displayName = computed(() => resultData.value?.task_name || resultData.value?.meeting_name || '未命名会议')
const displayDate = computed(() => resultData.value?.create_time || '未知时间')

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
}

function handleSeekInput(event: Event) {
  const audio = audioRef.value
  if (!audio || !audioReady.value) return
  const value = Number((event.target as HTMLInputElement).value)
  if (!Number.isFinite(value)) return
  audio.currentTime = value
  currentTime.value = value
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

// ---- 数据加载 ----
async function loadDetail() {
  const mid = meetingId.value
  if (!mid) {
    ElMessage.error('无效的会议 ID')
    router.push('/dashboard')
    return
  }

  loading.value = true
  try {
    resultData.value = await meetingApi.getResult(mid)

    if (!resultData.value) {
      ElMessage.error('未找到对应的会议记录')
      router.push('/dashboard')
      return
    }

    // 笔记与播放器状态初始化
    clearNoteSaveTimer()
    noteText.value = resultData.value.note || ''
    noteDirty.value = false
    noteSaving.value = false
    noteStatus.value = 'idle'
    audioError.value = false
    isPlaying.value = false
    currentTime.value = 0
    duration.value = 0

    // 如果当前激活的模块在可用模块中不存在，重置为第一个
    if (!modules.value.some((m) => m.key === activeModule.value) && modules.value.length > 0) {
      activeModule.value = modules.value[0].key
    }
    // 记录到左侧栏最近会议快捷入口
    meetingStore.recordRecentMeeting(mid, displayName.value)
  } catch (e: any) {
    ElMessage.error(e.message || '加载失败')
  } finally {
    loading.value = false
  }
}

function copyToClipboard() {
  let text = ''

  if (showRealtimeTranscript.value) {
    // need_summary 为假：复制实时转录
    const lines = getRealtimeLines()
    text = lines.join('\n')
  } else {
    // need_summary 为真：复制摘要
    text = getValue('summary')
  }

  if (!text) {
    ElMessage.warning('暂无可复制的内容')
    return
  }

  // 优先 Clipboard API，失败回退 execCommand
  if (navigator.clipboard) {
    navigator.clipboard.writeText(text).then(
      () => ElMessage.success('已复制到剪贴板'),
      () => fallbackCopy(text)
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
  const lines = [
    `# ${resultData.value?.task_name || resultData.value?.meeting_name || '会议纪要'}`,
    '',
    '## 摘要',
    taskResult.value['summary'] || '*暂无摘要*',
    '',
    '## 完整转写',
    taskResult.value['complete_text'] || '*暂无完整转写*',
    '',
    '## 行动项',
    taskResult.value['action'] || '*暂无行动项*',
    '',
    '## 主题分割',
    taskResult.value['theme_segmentation'] || '*暂无主题分割*',
    '',
    '## 实时转录',
    ...getTranscriptLines(),
  ]

  const md = lines.join('\n')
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
  activeModule.value = 'summary'
  transcriptSide.value = 'right'
  transcriptShrunk.value = false
  loadDetail()
})

onBeforeUnmount(() => {
  clearNoteSaveTimer()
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
            <!-- 模块切换 Tab -->
            <nav v-if="modules.length > 0" class="module-tabs">
              <button
                v-for="mod in modules"
                :key="mod.key"
                :class="['module-tab', { active: activeModule === mod.key }]"
                type="button"
                @click="switchModule(mod.key)"
              >
                <span class="module-tab-icon">{{ mod.icon }}</span>
                <span class="module-tab-label">{{ mod.label }}</span>
                <span v-if="mod.key === 'action_items'" class="module-tab-count">
                  {{ getActionItems().length }}
                </span>
              </button>
            </nav>

            <!-- ========== AI 摘要 ========== -->
            <section
              v-if="getValue('summary')"
              :class="['content-section', 'module-content', { active: activeModule === 'summary' }]"
            >
              <div class="section-header">
                <h2 class="section-title">
                  <span class="section-icon section-icon-amber">📝</span> AI 摘要
                </h2>
              </div>
              <div class="markdown-content" v-html="renderMarkdown(getValue('summary'))"></div>
            </section>

            <!-- ========== 完整转写文本 ========== -->
            <section
              v-if="getValue('complete_text')"
              :class="['content-section', 'module-content', { active: activeModule === 'complete_text' }]"
            >
              <div class="section-header">
                <h2 class="section-title">
                  <span class="section-icon section-icon-blue">📄</span> 完整转写文本
                </h2>
              </div>
              <div class="markdown-content" v-html="renderMarkdown(getValue('complete_text'))"></div>
            </section>

            <!-- ========== 行动项 ========== -->
            <section
              v-if="getActionItems().length > 0"
              :class="['content-section', 'module-content', { active: activeModule === 'action_items' }]"
            >
              <div class="section-header">
                <h2 class="section-title">
                  <span class="section-icon section-icon-green">✅</span> 行动项
                </h2>
                <span class="section-count">{{ getActionItems().length }} 项</span>
              </div>
              <div class="action-items">
                <div v-for="(item, idx) in getActionItems()" :key="idx" class="action-item">
                  <div class="action-checkbox"></div>
                  <div class="action-content">
                    <div class="action-text" v-html="mdInline(item)"></div>
                  </div>
                </div>
              </div>
            </section>

            <!-- ========== 主题分割 ========== -->
            <section
              v-if="getThemeSegmentation().length > 0"
              :class="['content-section', 'module-content', { active: activeModule === 'themes' }]"
            >
              <div class="section-header">
                <h2 class="section-title">
                  <span class="section-icon section-icon-purple">🏷</span> 讨论主题
                </h2>
              </div>
              <div class="theme-list">
                <div v-for="(theme, idx) in getThemeSegmentation()" :key="idx" class="theme-item">
                  <div class="theme-number">{{ idx + 1 }}</div>
                  <div class="theme-name" v-html="mdInline(theme)"></div>
                </div>
              </div>
            </section>

            <!-- ========== 空状态 ========== -->
            <el-empty
              v-if="!loading && modules.length === 0"
              class="minutes-empty"
              :description="emptyDescription"
            />
          </div>

          <!-- Chat 视图：固定当前会议，仅可选知识库 -->
          <div v-if="activeView === 'chat'" class="minutes-chat">
            <MeetingChatPanel :meeting-id="meetingId" :meeting-name="displayName" />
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

        <!-- ========== 实时转录区域（独立圆角矩形，含语音播放器） ========== -->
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
          <div class="transcript-scroll">
            <template v-if="transcriptEntries.length > 0">
              <div
                v-for="(entry, idx) in transcriptEntries"
                :key="idx"
                class="transcript-line"
                :class="{ plain: !entry.speaker }"
              >
                <div v-if="entry.speaker || entry.time" class="tl-head">
                  <span
                    v-if="entry.speaker"
                    class="tl-speaker-name"
                    :style="{ color: getEntrySpeakerColor(entry) }"
                  >{{ entry.speaker }}</span>
                  <span v-if="entry.time" class="tl-time">{{ formatEntryTime(entry.time) }}</span>
                </div>
                <div class="tl-text">{{ entry.text }}</div>
              </div>
            </template>
            <div v-else class="transcript-empty">暂无实时转录内容</div>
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
  --left-width: calc((100% - var(--gap)) * 1.06 / 2.06);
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

  // 默认态（右侧，未缩小）：纪要通栏；笔记折叠为右上标题条；实时转录占右下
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

  // 缩小（右侧）：笔记区域自动扩展，实时转录收缩为右下底部卡片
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

  // 平移至左侧：纪要压缩为左上标题栏，实时转录占左下，笔记占右侧整列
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

  // 平移 + 缩小：实时转录收缩为左下底部卡片，纪要占左上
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
  .module-tabs,
  .minutes-body,
  .minutes-chat {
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

.section-count {
  font-size: 12px;
  color: var(--color-stone-400);
  white-space: nowrap;
}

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
}

// ---- 模块切换 Tab ----
.module-tabs {
  display: flex;
  gap: 6px;
  margin-bottom: 14px;
  overflow-x: auto;
  scrollbar-width: none;

  &::-webkit-scrollbar { display: none; }
}

.minutes-chat {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 14px 16px 12px;
}

.module-tab {
  flex-shrink: 0;
  padding: 7px 14px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  font-size: 13px;
  font-weight: 600;
  font-family: var(--font-body);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.active {
    background: var(--color-stone-800);
    border-color: var(--color-stone-800);
    color: #FFFFFF;
  }
}

.module-tab-icon {
  font-size: 14px;
}

.module-tab-count {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--color-stone-100);
  color: var(--color-stone-600);
}

.module-tab.active .module-tab-count {
  background: rgba(255, 255, 255, 0.18);
  color: #FFFFFF;
}

.minutes-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 20px 22px 28px;
}

.minutes-empty {
  padding: 48px 12px;
}

// ---- 模块内容区域 ----
.module-content {
  display: none;
  animation: fadeIn 0.22s ease-out;

  &.active {
    display: block;
  }
}

@keyframes fadeIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}

// ---- 内容区块（面板内平铺，不再嵌套卡片） ----
.content-section {
  padding: 0;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 16px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--color-stone-100);
}

.section-title {
  font-family: var(--font-body);
  font-size: 16px;
  font-weight: 700;
  color: var(--color-stone-800);
  display: flex;
  align-items: center;
  gap: 8px;
}

.section-icon {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
}

.section-icon-amber { background: var(--color-amber-50); color: var(--color-stone-800); }
.section-icon-green { background: #ECFDF5; color: var(--color-success); }
.section-icon-blue { background: #EFF6FF; color: var(--color-info); }
.section-icon-purple { background: #F3E8FF; color: #8B5CF6; }
.section-icon-cyan { background: #ECFEFF; color: #06B6D4; }

// ---- Markdown 渲染 ----
.markdown-content {
  font-size: 15px;
  line-height: 1.8;
  color: var(--color-stone-700);
  word-break: break-word;

  :deep(h1) {
    font-family: var(--font-display);
    font-size: 22px;
    margin: 26px 0 12px;
    padding-bottom: 8px;
    border-bottom: 2px solid var(--color-amber-200);
    color: var(--color-stone-800);
    &:first-child { margin-top: 0; }
  }
  :deep(h2) {
    font-family: var(--font-display);
    font-size: 19px;
    margin: 22px 0 10px;
    color: var(--color-stone-800);
  }
  :deep(h3) {
    font-size: 16px;
    margin: 18px 0 8px;
    color: var(--color-stone-800);
  }
  :deep(p) { margin-bottom: 12px; }
  :deep(ul), :deep(ol) { margin: 10px 0 14px; padding-left: 22px; }
  :deep(li) { margin-bottom: 6px; }
  :deep(li::marker) { color: var(--color-stone-700); }
  :deep(strong) { color: var(--color-stone-800); font-weight: 600; }
  :deep(blockquote) {
    border-left: 3px solid var(--color-amber-300);
    background: var(--color-amber-50);
    padding: 12px 16px;
    margin: 14px 0;
    border-radius: 0 var(--radius-md) var(--radius-md) 0;
    color: var(--color-stone-700);
  }
  :deep(code) {
    font-family: var(--font-mono);
    font-size: 13px;
    background: var(--color-stone-100);
    padding: 2px 6px;
    border-radius: 4px;
    color: var(--color-stone-800);
  }
  :deep(pre) {
    background: var(--color-stone-900);
    color: var(--color-stone-100);
    padding: 16px;
    border-radius: 12px;
    overflow-x: auto;
    margin: 14px 0;
    font-family: var(--font-mono);
    font-size: 13px;
    line-height: 1.6;
    code { background: transparent; padding: 0; color: inherit; }
  }
  :deep(table) {
    width: 100%;
    border-collapse: collapse;
    margin: 14px 0;
    font-size: 14px;
  }
  :deep(th) {
    background: var(--color-stone-100);
    padding: 8px 12px;
    text-align: left;
    font-weight: 600;
    color: var(--color-stone-700);
    border-bottom: 2px solid var(--color-stone-200);
  }
  :deep(td) { padding: 8px 12px; border-bottom: 1px solid var(--color-stone-100); }
  :deep(tr:hover td) { background: var(--color-stone-50); }
  :deep(hr) { border: none; border-top: 1px solid var(--color-stone-200); margin: 22px 0; }
}

// ---- 行动项 ----
.action-items {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.action-item {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 14px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
}

.action-checkbox {
  width: 18px;
  height: 18px;
  border: 2px solid var(--color-stone-300);
  border-radius: 50%;
  flex-shrink: 0;
  margin-top: 2px;
  cursor: pointer;
  transition: border-color 0.15s ease;

  &:hover { border-color: var(--color-stone-800); }
}

.action-content { flex: 1; min-width: 0; }

.action-text {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-stone-800);
  line-height: 1.6;
}

// ---- 主题列表 ----
.theme-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.theme-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;

  &:hover {
    border-color: var(--color-amber-300);
    box-shadow: var(--shadow-sm);
  }
}

.theme-number {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--color-amber-100);
  color: var(--color-stone-800);
  font-size: 13px;
  font-weight: 700;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.theme-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-stone-800);
  line-height: 1.5;
}

// ============================================================
// 笔记 + 实时转录 + 播放器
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

// 实时转录顶部：仅会议标题 + 会议时间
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

// ---- 实时转录（与实时会议室一致的参考图格式：彩色说话人 + 灰色时间 + 正文） ----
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
  padding: 10px 0;

  &.plain {
    .tl-text { color: var(--color-stone-600); }
  }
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

    // 平移态：实时转录排在纪要之后、笔记之前
    &.transcript-left {
      .pane-transcript { order: 2; height: 420px; }
      .pane-notes { order: 3; }
    }

    // 缩小态：实时转录高度收缩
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
    padding: 16px 16px 22px;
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

  .module-tab {
    padding: 6px 12px;
    font-size: 12px;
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
