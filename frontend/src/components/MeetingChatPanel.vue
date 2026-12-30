<script setup lang="ts">
// ============================================================
// MeetingChatPanel — 会议详情内嵌对话（scope = meeting_minutes）
// 固定当前会议为上下文（不可更换）；支持知识库、思考开关、新建会话、
// 会话记录（纪要页会话 + 该会议会中默认会话）与引用来源展示
// ============================================================
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getAccessToken } from '@/api/request'
import { chatApi, knowledgeApi } from '@/api'
import { generateChatSessionId } from '@/api/modules/chat'
import type { ChatScope, ChatSession, ChatSource, KnowledgeItem, SSEChatMessage } from '@/api/types'
import { renderMarkdown } from '@/utils/markdown'
import ChatSourcesBlock from '@/components/ChatSourcesBlock.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'

const props = defineProps<{
  meetingId: string
  meetingName?: string
}>()

interface LocalChatMessage {
  role: 'user' | 'assistant'
  content: string
  timestamp: string
  streaming?: boolean
  sources?: ChatSource[]
}

// ---- 会话状态 ----
const messages = ref<LocalChatMessage[]>([])
const inputText = ref('')
const isStreaming = ref(false)
const sessionId = ref<string | null>(null)
/** 当前对话所属 scope（默认为纪要页；查看会中默认会话时为 meeting_live） */
const activeScope = ref<ChatScope>('meeting_minutes')
/** 思考开关（会话级持久化，默认关闭） */
const enableThinking = ref(false)
const thinkingSaving = ref(false)
const chatScrollRef = ref<HTMLElement | null>(null)
const inputAreaRef = ref<HTMLTextAreaElement | null>(null)
let controller: AbortController | null = null
let retryTimer: ReturnType<typeof setTimeout> | null = null
let retryAttempts = 0
const MAX_RETRY = 2
let lastRequest: { question: string; knowledgeIds: string[]; clientMsgId: string } | null = null

// ---- 会话记录（纪要页会话 + 该会议会中默认会话；弹窗展示，每页 8 条） ----
const sessionsOpen = ref(false)
const sessionsLoading = ref(false)
const sessionList = ref<ChatSession[]>([])
const showDeleteConfirm = ref(false)
const deleteTarget = ref<ChatSession | null>(null)
const SESSION_PAGE_SIZE = 8
const sessionPage = ref(1)

// 展示用：按更新时间倒序
const mergedSessions = computed(() =>
  [...sessionList.value].sort((a, b) => (b.update_time || '').localeCompare(a.update_time || ''))
)
const sessionPages = computed(() =>
  Math.max(1, Math.ceil(mergedSessions.value.length / SESSION_PAGE_SIZE))
)
/** 当前页展示的会话记录 */
const pagedSessions = computed(() => {
  const page = Math.min(Math.max(1, sessionPage.value), sessionPages.value)
  const start = (page - 1) * SESSION_PAGE_SIZE
  return mergedSessions.value.slice(start, start + SESSION_PAGE_SIZE)
})

function handleSessionPageChange(page: number) {
  if (page < 1 || page > sessionPages.value) return
  sessionPage.value = page
}

function openSessions() {
  sessionPage.value = 1
  sessionsOpen.value = !sessionsOpen.value
  if (sessionsOpen.value) loadSessionRecords()
}

// ---- 知识库选择 ----
const selectedKnowledgeIds = ref<string[]>([])
const knowledgeMetaMap = ref<Record<string, KnowledgeItem>>({})
const kbModalOpen = ref(false)
const kbSearch = ref('')
const kbOptions = ref<KnowledgeItem[]>([])
const kbTotal = ref(0)
const kbPage = ref(1)
const kbLoading = ref(false)
const draftKnowledgeIds = ref<string[]>([])
const KB_PAGE_SIZE = 8

const kbPages = computed(() => Math.max(1, Math.ceil(kbTotal.value / KB_PAGE_SIZE)))
const canSend = computed(() => !!inputText.value.trim() && !isStreaming.value)

const quickQuestions = [
  '总结这场会议的核心内容',
  '提取会议中的行动项',
  '会议讨论了哪些主题？',
]

// ---- 展示格式化 ----
function formatTimeOfDay(): string {
  return new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

function formatMeetingTime(time: string | null | undefined): string {
  if (!time) return '--'
  return time.length > 16 ? time.slice(0, 16) : time
}

// ---- 滚动 ----
function scrollToBottom() {
  nextTick(() => {
    const el = chatScrollRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

watch(() => messages.value.length, scrollToBottom)
watch(
  () => {
    const list = messages.value
    return list.length > 0 ? list[list.length - 1].content : ''
  },
  scrollToBottom
)

// ---- 知识库列表 ----
async function loadKnowledgeOptions() {
  kbLoading.value = true
  try {
    const data = await knowledgeApi.list(kbPage.value, KB_PAGE_SIZE, kbSearch.value.trim() || undefined)
    kbOptions.value = data.items || []
    kbTotal.value = data.total || 0
    kbOptions.value.forEach((k) => {
      if (draftKnowledgeIds.value.includes(k.id)) {
        knowledgeMetaMap.value[k.id] = k
      }
    })
  } catch {
    kbOptions.value = []
    kbTotal.value = 0
  } finally {
    kbLoading.value = false
  }
}

/** 会话恢复时补全已选知识库名称 */
async function ensureKnowledgeMeta() {
  const missing = selectedKnowledgeIds.value.filter((id) => !knowledgeMetaMap.value[id])
  if (missing.length === 0) return
  try {
    const data = await knowledgeApi.list(1, 100)
    ;(data.items || []).forEach((k) => {
      if (missing.includes(k.id)) knowledgeMetaMap.value[k.id] = k
    })
  } catch {
    // 补全失败时标签回退显示为知识库 ID
  }
}

function openKbModal() {
  draftKnowledgeIds.value = [...selectedKnowledgeIds.value]
  kbSearch.value = ''
  kbPage.value = 1
  kbModalOpen.value = true
  loadKnowledgeOptions()
}

function closeKbModal() {
  kbModalOpen.value = false
}

function handleKbSearch() {
  kbPage.value = 1
  loadKnowledgeOptions()
}

function handleKbPageChange(page: number) {
  if (page < 1 || page > kbPages.value) return
  kbPage.value = page
  loadKnowledgeOptions()
}

function toggleDraftKnowledge(id: string) {
  const idx = draftKnowledgeIds.value.indexOf(id)
  if (idx === -1) {
    if (draftKnowledgeIds.value.length >= 5) {
      ElMessage.warning('最多只能选择 5 个知识库')
      return
    }
    draftKnowledgeIds.value.push(id)
    const found = kbOptions.value.find((k) => k.id === id)
    if (found) knowledgeMetaMap.value[id] = found
  } else {
    draftKnowledgeIds.value.splice(idx, 1)
  }
}

function confirmKbSelection() {
  selectedKnowledgeIds.value = [...draftKnowledgeIds.value]
  const nextMap: Record<string, KnowledgeItem> = {}
  for (const id of selectedKnowledgeIds.value) {
    const cached = knowledgeMetaMap.value[id]
    if (cached) nextMap[id] = cached
  }
  knowledgeMetaMap.value = nextMap
  kbModalOpen.value = false
}

function handleKbKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && kbModalOpen.value) kbModalOpen.value = false
}

watch(kbModalOpen, (val) => {
  if (val) document.addEventListener('keydown', handleKbKeydown)
  else document.removeEventListener('keydown', handleKbKeydown)
})

// ---- 会话记录 ----
/** 加载该会议的会话记录：纪要页会话（meeting_minutes）+ 会中默认会话（meeting_live / is_default） */
async function loadSessionRecords() {
  sessionsLoading.value = true
  try {
    const [minutesData, liveData] = await Promise.all([
      chatApi.getSessionList(1, 50, { scope: 'meeting_minutes', meeting_id: props.meetingId }),
      chatApi.getSessionList(1, 50, { scope: 'meeting_live', meeting_id: props.meetingId }),
    ])
    const liveDefault = (liveData.items || []).filter((s) => s.is_default)
    const seen = new Set<string>()
    const merged: ChatSession[] = []
    for (const s of [...(minutesData.items || []), ...liveDefault]) {
      if (seen.has(s.session_id)) continue
      seen.add(s.session_id)
      merged.push(s)
    }
    sessionList.value = merged
    // 刷新后页码收敛到有效范围
    if (sessionPage.value > sessionPages.value) sessionPage.value = sessionPages.value
  } catch {
    // 加载失败保留原列表
  } finally {
    sessionsLoading.value = false
  }
}

/** 切换到指定会话（加载历史消息 + 恢复知识库与思考开关） */
async function applySession(session: ChatSession) {
  cancelRequest()
  sessionId.value = session.session_id
  activeScope.value = session.scope === 'meeting_live' ? 'meeting_live' : 'meeting_minutes'
  enableThinking.value = !!session.enable_thinking
  selectedKnowledgeIds.value = [...(session.knowledge_ids || [])]
  await ensureKnowledgeMeta()
  try {
    const history = await chatApi.getChatList(session.session_id, 1, 100)
    messages.value = (history.items || []).map((item) => ({
      role: item.role,
      content: item.content,
      timestamp: item.create_time || formatTimeOfDay(),
      sources: item.sources || [],
    }))
    scrollToBottom()
  } catch {
    messages.value = []
  }
}

async function selectSessionRecord(session: ChatSession) {
  sessionsOpen.value = false
  await applySession(session)
}

function handleDeleteSession(session: ChatSession) {
  deleteTarget.value = session
  showDeleteConfirm.value = true
}

async function confirmDeleteSession() {
  const target = deleteTarget.value
  showDeleteConfirm.value = false
  deleteTarget.value = null
  if (!target) return
  try {
    await chatApi.deleteSession(target.session_id)
    sessionList.value = sessionList.value.filter((s) => s.session_id !== target.session_id)
    if (sessionPage.value > sessionPages.value) sessionPage.value = sessionPages.value
    ElMessage.success('会话已删除')
    if (sessionId.value === target.session_id) {
      startNewChat()
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '删除失败')
  }
}

// ---- 会话恢复：默认进入空白新对话；有历史记录时在会话记录中展示 ----
async function restoreSession() {
  await loadSessionRecords()
  // 不自动恢复旧对话，保持"新建会话"语义；用户可在会话记录中切换
}

// ---- 新对话（新建纪要页会话） ----
function startNewChat() {
  cancelRequest()
  sessionId.value = null
  activeScope.value = 'meeting_minutes'
  enableThinking.value = false
  messages.value = []
  inputText.value = ''
  lastRequest = null
  nextTick(() => inputAreaRef.value?.focus())
}

// ---- 思考开关 ----
async function handleToggleThinking() {
  const next = enableThinking.value
  const sid = sessionId.value
  const persisted = !!sid && sessionList.value.some((s) => s.session_id === sid && !!s.update_time)
  if (persisted && sid && !thinkingSaving.value) {
    thinkingSaving.value = true
    try {
      await chatApi.updateSession({ session_id: sid, enable_thinking: next })
      const found = sessionList.value.find((s) => s.session_id === sid)
      if (found) found.enable_thinking = next
    } catch (e: any) {
      enableThinking.value = !next
      ElMessage.error(e?.message || '思考开关保存失败')
    } finally {
      thinkingSaving.value = false
    }
  }
}

// ---- 发送消息 ----
function handleQuickQuestion(question: string) {
  if (isStreaming.value) return
  inputText.value = question
  void handleSendMessage()
}

async function handleSendMessage() {
  const text = inputText.value.trim()
  if (!text || isStreaming.value) return

  const token = getAccessToken()
  if (!token) {
    ElMessage.error('请先登录')
    return
  }

  if (!sessionId.value) {
    // 新建纪要页会话（首次发送 SSE 时后端建 ChatSession）
    sessionId.value = generateChatSessionId()
    activeScope.value = 'meeting_minutes'
  }

  inputText.value = ''
  messages.value.push({
    role: 'user',
    content: text,
    timestamp: formatTimeOfDay(),
  })
  scrollToBottom()

  lastRequest = {
    question: text,
    knowledgeIds: [...selectedKnowledgeIds.value],
    clientMsgId: `cm_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`,
  }
  retryAttempts = 0
  await runStream(token, sessionId.value, text, [...selectedKnowledgeIds.value], lastRequest.clientMsgId)
}

async function runStream(
  token: string,
  sid: string,
  question: string,
  knowledgeIds: string[],
  clientMsgId?: string,
) {
  cancelRequest()
  const ctrl = new AbortController()
  controller = ctrl
  isStreaming.value = true
  messages.value.push({
    role: 'assistant',
    content: '',
    timestamp: formatTimeOfDay(),
    streaming: true,
    sources: [],
  })
  scrollToBottom()

  const scope: ChatScope = activeScope.value
  try {
    const response = await fetch('/api/v1/chat/sse/chat', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({
        question,
        session_id: sid,
        scope,
        meeting_id: props.meetingId,
        meeting_ids: [props.meetingId],
        knowledge_ids: knowledgeIds,
        enable_thinking: enableThinking.value,
        client_msg_id: clientMsgId || lastRequest?.clientMsgId,
      }),
      signal: ctrl.signal,
    })

    if (!response.ok) {
      finishStream()
      if (response.status === 401) {
        ElMessage.error('认证失败，请重新登录')
        return
      }
      let detail = `请求失败: ${response.status}`
      try {
        const payload = await response.json()
        if (payload?.detail) detail = typeof payload.detail === 'string' ? payload.detail : detail
      } catch {
        // 非 JSON 响应体
      }
      // 客户端错误（400/403 等）不重试
      ElMessage.error(detail)
      return
    }

    const reader = response.body?.getReader()
    if (!reader) throw new Error('无法读取响应流')

    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const events = buffer.split('\n\n')
      buffer = events.pop() || ''
      for (const eventStr of events) {
        let eventData = ''
        for (const line of eventStr.split('\n')) {
          if (line.startsWith('data:')) eventData += line.slice(5).trim()
        }
        if (!eventData) continue
        try {
          const msg = JSON.parse(eventData) as SSEChatMessage
          handleStreamMessage(msg)
        } catch {
          // 忽略解析失败的消息
        }
      }
    }
    finishStream()
    // 会话已落库：刷新会话记录（补全 session_name / update_time）
    void loadSessionRecords()
  } catch (err: any) {
    if (err?.name === 'AbortError') return
    console.error('[MeetingChat] 请求失败:', err)
    ElMessage.error(`请求失败: ${err?.message || '未知错误'}`)
    finishStream()
    if (lastRequest && retryAttempts < MAX_RETRY) {
      retryAttempts++
      // 重试前移除空的助手占位，避免出现多个空气泡
      const last = messages.value[messages.value.length - 1]
      if (last && last.role === 'assistant' && !last.content) {
        messages.value.pop()
      }
      retryTimer = setTimeout(() => {
        if (lastRequest && sessionId.value) {
          void runStream(
            token,
            sessionId.value,
            lastRequest.question,
            lastRequest.knowledgeIds,
            lastRequest.clientMsgId,
          )
        }
      }, 2000 * retryAttempts)
    }
  }
}

function handleStreamMessage(msg: SSEChatMessage) {
  const last = messages.value[messages.value.length - 1]
  switch (msg.status) {
    case 'start':
      break
    case 'streaming':
      if (last && last.role === 'assistant') last.content += msg.text || ''
      scrollToBottom()
      break
    case 'done':
      if (last && last.role === 'assistant') {
        if (!last.content && msg.text) last.content = msg.text
        if (msg.sources && msg.sources.length > 0) last.sources = msg.sources
        last.streaming = false
      }
      break
    case 'error':
      ElMessage.error(msg.message || 'AI 回答失败')
      if (last && last.role === 'assistant') last.streaming = false
      break
  }
}

function finishStream() {
  isStreaming.value = false
  const last = messages.value[messages.value.length - 1]
  if (last && last.role === 'assistant') last.streaming = false
}

function cancelRequest() {
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
  if (controller) {
    controller.abort()
    controller = null
  }
  isStreaming.value = false
}

onMounted(() => {
  restoreSession()
})

onUnmounted(() => {
  cancelRequest()
  document.removeEventListener('keydown', handleKbKeydown)
})
</script>

<template>
  <div class="meeting-chat">
    <!-- 顶部：新建会话 / 会话记录 -->
    <div class="mc-toolbar">
      <div class="mc-context"></div>
      <div class="mc-toolbar-actions">
        <button type="button" class="mc-tool-btn" title="新建会话" @click="startNewChat">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
            <path d="M12 5v14M5 12h14" />
          </svg>
        </button>
        <button
          type="button"
          class="mc-tool-btn"
          :class="{ active: sessionsOpen }"
          title="会话记录"
          @click="openSessions"
        >
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M3 12a9 9 0 1 0 3-6.7" />
            <path d="M3 4v5h5" />
            <path d="M12 8v5l3 2" />
          </svg>
        </button>
      </div>
    </div>

    <!-- 消息区 -->
    <div ref="chatScrollRef" class="mc-scroll">
      <div v-if="messages.length === 0" class="mc-welcome">
        <div class="mc-welcome-icon">
          <svg width="26" height="26" viewBox="0 0 48 48" fill="none">
            <rect x="8" y="10" width="32" height="24" rx="8" fill="#262A30" />
            <circle cx="18" cy="22" r="2.4" fill="#FFFFFF" />
            <circle cx="30" cy="22" r="2.4" fill="#FFFFFF" />
            <path d="M18 27.5c2.4 2 9.6 2 12 0" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" />
            <path d="M24 34v4M18 40h12" stroke="#A5AAB4" stroke-width="2" stroke-linecap="round" />
          </svg>
        </div>
        <p class="mc-welcome-title">Hi 我是你的AI助手小析</p>
        <p class="mc-welcome-desc">已固定当前会议为上下文，可直接提问或选择知识库；{{ activeScope === 'meeting_live' ? '当前查看的是会中对话记录' : '纪要全文与转录均可检索' }}</p>
      </div>

      <div
        v-for="(msg, idx) in messages"
        :key="idx"
        class="mc-msg-row"
        :class="msg.role"
      >
        <div class="mc-msg-avatar" :class="msg.role">
          <span v-if="msg.role === 'assistant'">AI</span>
          <span v-else>我</span>
        </div>
        <div class="mc-msg-content">
          <div
            v-if="msg.role === 'assistant'"
            class="mc-msg-bubble"
            :class="{ streaming: msg.streaming }"
            v-html="renderMarkdown(msg.content)"
          />
          <div v-else class="mc-msg-bubble">{{ msg.content }}</div>
          <ChatSourcesBlock
            v-if="msg.role === 'assistant' && (msg.sources?.length || 0) > 0"
            :sources="msg.sources"
            compact
          />
        </div>
      </div>
    </div>

    <!-- 输入区 -->
    <div class="mc-input-area">
      <div v-if="messages.length === 0" class="mc-quick-questions">
        <button
          v-for="q in quickQuestions"
          :key="q"
          type="button"
          class="mc-qq-chip"
          @click="handleQuickQuestion(q)"
        >{{ q }}</button>
      </div>
      <div class="mc-input-box" :class="{ focused: !!inputText }">
        <textarea
          ref="inputAreaRef"
          v-model="inputText"
          class="mc-input"
          placeholder="基于当前会议提问，可添加知识库..."
          rows="1"
          :disabled="isStreaming"
          @keydown.enter.exact.prevent="handleSendMessage"
        />
        <div class="mc-input-actions">
          <button
            type="button"
            class="mc-kb-select-btn"
            :class="{ active: kbModalOpen, selected: selectedKnowledgeIds.length > 0 }"
            :title="selectedKnowledgeIds.length > 0 ? `选择知识库（已选 ${selectedKnowledgeIds.length} 个）` : '选择知识库'"
            aria-label="选择知识库"
            @click="openKbModal"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
              <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
            </svg>
            <span v-if="selectedKnowledgeIds.length > 0" class="mc-kb-badge">{{ selectedKnowledgeIds.length }}</span>
          </button>
          <!-- 深度思考开关（位于输入栏右侧、发送按钮左侧） -->
          <button
            type="button"
            class="mc-thinking-btn"
            :class="{ active: enableThinking, saving: thinkingSaving }"
            :disabled="isStreaming || thinkingSaving"
            :title="enableThinking ? '深度思考已开启（回答更深入，但首字会更慢）' : '开启深度思考'"
            aria-label="深度思考"
            @click="enableThinking = !enableThinking; handleToggleThinking()"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
              <path d="M9 18h6M10 21h4" />
              <path d="M12 3a6 6 0 0 0-3.5 10.9c.6.45 1 1.15 1 1.9V16h5v-.2c0-.75.4-1.45 1-1.9A6 6 0 0 0 12 3z" />
            </svg>
          </button>
          <button
            type="button"
            class="mc-send-btn"
            :disabled="!canSend"
            title="发送"
            @click="handleSendMessage"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
              <path d="M5 12h14M13 6l6 6-6 6" />
            </svg>
          </button>
        </div>
      </div>
    </div>

    <!-- 知识库选择弹窗 -->
    <Teleport to="body">
      <div v-if="kbModalOpen" class="mc-modal-overlay" @click.self="closeKbModal">
        <div class="mc-modal">
          <div class="mc-modal-header">
            <h2 class="mc-modal-title">选择知识库</h2>
            <button type="button" class="mc-modal-close" title="关闭" @click="closeKbModal">✕</button>
          </div>
          <div class="mc-modal-search">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input
              v-model="kbSearch"
              type="text"
              placeholder="搜索知识库名称..."
              @keyup.enter="handleKbSearch"
            />
          </div>
          <div class="mc-modal-body">
            <div v-if="kbLoading && kbOptions.length === 0" class="mc-modal-empty">加载中...</div>
            <div v-else-if="kbOptions.length === 0" class="mc-modal-empty">暂无可选的知识库</div>
            <template v-else>
              <button
                v-for="k in kbOptions"
                :key="k.id"
                type="button"
                class="mc-kb-row"
                :class="{ selected: draftKnowledgeIds.includes(k.id) }"
                @click="toggleDraftKnowledge(k.id)"
              >
                <span class="mc-kb-check" :class="{ checked: draftKnowledgeIds.includes(k.id) }">
                  <svg v-if="draftKnowledgeIds.includes(k.id)" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                </span>
                <span class="mc-kb-info">
                  <span class="mc-kb-name">{{ k.name }}</span>
                  <span class="mc-kb-meta">{{ formatMeetingTime(k.create_time) }} · {{ k.file_count ?? 0 }} 个文件</span>
                </span>
              </button>
              <div v-if="kbPages > 1" class="mc-pagination">
                <button
                  type="button"
                  class="mc-page-btn"
                  :disabled="kbPage <= 1 || kbLoading"
                  @click="handleKbPageChange(kbPage - 1)"
                >‹</button>
                <span class="mc-page-text">{{ kbPage }} / {{ kbPages }}</span>
                <button
                  type="button"
                  class="mc-page-btn"
                  :disabled="kbPage >= kbPages || kbLoading"
                  @click="handleKbPageChange(kbPage + 1)"
                >›</button>
              </div>
            </template>
          </div>
          <div class="mc-modal-footer">
            <span class="mc-modal-tip">
              {{ draftKnowledgeIds.length > 0 ? `已选 ${draftKnowledgeIds.length} 个知识库` : '未选择知识库时仅基于当前会议回答' }}
            </span>
            <div class="mc-modal-actions">
              <button type="button" class="mc-modal-btn cancel" @click="closeKbModal">取消</button>
              <button type="button" class="mc-modal-btn confirm" @click="confirmKbSelection">确定</button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- 会话记录弹窗（居中，每页 8 条分页） -->
    <Teleport to="body">
      <div v-if="sessionsOpen" class="mc-sessions-overlay" @click.self="sessionsOpen = false">
        <div class="mc-sessions-modal" role="dialog" aria-modal="true" aria-label="会话记录" @click.stop>
          <div class="mc-sessions-header">
            <h2 class="mc-sessions-title">会话记录</h2>
            <button type="button" class="mc-modal-close" title="关闭" aria-label="关闭" @click="sessionsOpen = false">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>
          <div class="mc-sessions-body">
            <div v-if="sessionsLoading && mergedSessions.length === 0" class="mc-modal-empty">加载中...</div>
            <div v-else-if="mergedSessions.length === 0" class="mc-modal-empty">暂无会话记录，提问后将自动保存</div>
            <template v-else>
              <div
                v-for="s in pagedSessions"
                :key="s.session_id"
                class="mc-session-item"
                :class="{ active: s.session_id === sessionId }"
                @click="selectSessionRecord(s)"
              >
                <div class="mc-session-info">
                  <div class="mc-session-name">
                    {{ s.session_name || '新会话' }}
                    <span v-if="s.scope === 'meeting_live'" class="mc-session-tag live">会中对话</span>
                  </div>
                  <div class="mc-session-meta">
                    {{ (s.update_time || s.create_time || '').slice(0, 16) || '刚刚' }}
                    <template v-if="s.knowledge_ids?.length"> · {{ s.knowledge_ids.length }} 个知识库</template>
                  </div>
                </div>
                <button
                  type="button"
                  class="mc-session-delete"
                  title="删除会话"
                  @click.stop="handleDeleteSession(s)"
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13" />
                  </svg>
                </button>
              </div>
            </template>
          </div>
          <div v-if="sessionPages > 1" class="mc-session-pagination">
            <button
              type="button"
              class="mc-page-btn"
              :disabled="sessionPage <= 1 || sessionsLoading"
              aria-label="上一页"
              @click="handleSessionPageChange(sessionPage - 1)"
            >‹</button>
            <button
              v-for="p in sessionPages"
              :key="p"
              type="button"
              class="mc-page-num"
              :class="{ active: p === sessionPage }"
              :disabled="sessionsLoading"
              :aria-current="p === sessionPage ? 'page' : undefined"
              @click="handleSessionPageChange(p)"
            >{{ p }}</button>
            <button
              type="button"
              class="mc-page-btn"
              :disabled="sessionPage >= sessionPages || sessionsLoading"
              aria-label="下一页"
              @click="handleSessionPageChange(sessionPage + 1)"
            >›</button>
          </div>
        </div>
      </div>
    </Teleport>

    <ConfirmDialog
      :visible="showDeleteConfirm"
      title="删除会话"
      :message="`确定要删除会话「${deleteTarget?.session_name || '新会话'}」吗？`"
      :highlight-text="deleteTarget?.session_name || '新会话'"
      confirm-text="删除"
      cancel-text="取消"
      type="danger"
      @close="showDeleteConfirm = false; deleteTarget = null"
      @confirm="confirmDeleteSession"
    />
  </div>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.meeting-chat {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

// ---- 顶部工具条 ----
.mc-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 0 10px;
}

.mc-context {
  flex: 1;
  min-width: 0;
}

.mc-toolbar-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.mc-tool-btn {
  position: relative;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--color-stone-500);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover,
  &.active {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }
}

.mc-count {
  position: absolute;
  top: -2px;
  right: -2px;
  min-width: 15px;
  height: 15px;
  padding: 0 3px;
  border-radius: 8px;
  background: #2563EB;
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 600;
  line-height: 15px;
  text-align: center;
}

// ---- 消息区 ----
.mc-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  padding: 4px 2px 8px;
}

.mc-welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 20px 12px;
}

.mc-welcome-icon {
  width: 58px;
  height: 58px;
  border-radius: 18px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  box-shadow: var(--shadow-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 14px;
}

.mc-welcome-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--color-stone-800);
  margin-bottom: 6px;
}

.mc-welcome-desc {
  font-size: 12.5px;
  color: var(--color-stone-400);
  line-height: 1.6;
}

.mc-msg-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 14px;
  animation: mcFadeIn 0.25s ease-out;

  &.user {
    flex-direction: row-reverse;
  }
}

@keyframes mcFadeIn {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}

.mc-msg-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 700;

  &.assistant {
    background: var(--color-stone-900);
    color: #FFFFFF;
  }

  &.user {
    background: var(--color-stone-200);
    color: var(--color-stone-700);
  }
}

.mc-msg-content {
  max-width: 82%;
  min-width: 0;
}

.mc-msg-bubble {
  padding: 10px 13px;
  border-radius: 14px;
  font-size: 13.5px;
  line-height: 1.7;
  word-break: break-word;

  .user & {
    background: var(--color-stone-800);
    color: #FFFFFF;
    border-bottom-right-radius: 4px;
    white-space: pre-wrap;
  }

  .assistant & {
    background: var(--color-stone-50);
    color: var(--color-stone-800);
    border: 1px solid var(--color-stone-200);
    border-bottom-left-radius: 4px;
  }

  .assistant & :deep(h1),
  .assistant & :deep(h2),
  .assistant & :deep(h3) {
    margin: 10px 0 6px;
    font-size: 14px;
    color: var(--color-stone-800);

    &:first-child { margin-top: 0; }
  }

  .assistant & :deep(p) { margin-bottom: 8px; }
  .assistant & :deep(p:last-child) { margin-bottom: 0; }
  .assistant & :deep(ul),
  .assistant & :deep(ol) { margin: 6px 0 10px; padding-left: 18px; }
  .assistant & :deep(li) { margin-bottom: 4px; }
  .assistant & :deep(code) {
    font-family: var(--font-mono);
    font-size: 12px;
    background: var(--color-stone-100);
    padding: 1px 5px;
    border-radius: 4px;
  }
  .assistant & :deep(pre) {
    background: var(--color-stone-900);
    color: var(--color-stone-100);
    padding: 12px 14px;
    border-radius: 10px;
    overflow-x: auto;
    margin: 10px 0;
    font-family: var(--font-mono);
    font-size: 12px;
    line-height: 1.6;

    code { background: transparent; padding: 0; color: inherit; }
  }
  .assistant & :deep(blockquote) {
    border-left: 3px solid var(--color-stone-300);
    background: var(--color-stone-50);
    padding: 8px 12px;
    margin: 10px 0;
    border-radius: 0 8px 8px 0;
  }
}

.mc-msg-bubble.streaming {
  > :last-child::after,
  &:empty::after {
    content: '';
    display: inline-block;
    width: 2px;
    height: 1em;
    background: var(--color-stone-900);
    margin-left: 2px;
    animation: mcBlink 0.8s infinite;
    vertical-align: text-bottom;
  }
}

@keyframes mcBlink {
  0%, 50% { opacity: 1; }
  51%, 100% { opacity: 0; }
}

// ---- 输入区 ----
.mc-input-area {
  flex-shrink: 0;
  padding-top: 4px;
}

.mc-quick-questions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.mc-qq-chip {
  display: inline-flex;
  align-items: center;
  padding: 5px 11px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-size: 12px;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s ease;

  &:hover {
    border-color: var(--color-stone-400);
    background: var(--color-stone-50);
  }
}

.mc-input-box {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  padding: 8px 8px 8px 14px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 18px;
  box-shadow: var(--shadow-sm);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;

  &:focus-within,
  &.focused {
    border-color: var(--color-stone-400);
    box-shadow: 0 4px 14px rgba(16, 18, 22, 0.06);
  }
}

.mc-input {
  flex: 1;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  font-size: 13.5px;
  font-family: var(--font-body);
  color: var(--color-stone-800);
  line-height: 1.6;
  min-height: 24px;
  max-height: 100px;
  padding: 4px 0;

  &::placeholder { color: var(--color-stone-400); }
}

.mc-input-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

// 深度思考开关（位于输入栏内、发送按钮左侧）
.mc-thinking-btn {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: var(--color-stone-500);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.active {
    background: #EEF2FF;
    color: #4338CA;
  }

  &.saving {
    opacity: 0.6;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.6;
  }
}

.mc-kb-select-btn {
  position: relative;
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 50%;
  background: transparent;
  color: var(--color-stone-500);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover,
  &.active {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.selected {
    color: #1D4ED8;
  }
}

.mc-kb-badge {
  position: absolute;
  top: -1px;
  right: -1px;
  min-width: 15px;
  height: 15px;
  padding: 0 3px;
  border-radius: 8px;
  background: #2563EB;
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 600;
  line-height: 15px;
  text-align: center;
}

.mc-send-btn {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 50%;
  background: var(--color-stone-900);
  color: #FFFFFF;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.15s ease;

  &:hover:not(:disabled) { background: var(--color-stone-700); }
  &:disabled {
    background: var(--color-stone-200);
    cursor: not-allowed;
  }
}

// ---- 知识库弹窗 ----
.mc-modal-overlay {
  position: fixed;
  inset: 0;
  z-index: 1500;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(16, 18, 22, 0.42);
  backdrop-filter: blur(3px);
}

.mc-modal {
  width: 100%;
  max-width: 480px;
  max-height: 78vh;
  display: flex;
  flex-direction: column;
  background: #FFFFFF;
  border-radius: 18px;
  box-shadow: var(--shadow-xl);
  overflow: hidden;
  animation: mcModalIn 0.18s ease-out;
}

@keyframes mcModalIn {
  from { opacity: 0; transform: scale(0.96) translateY(6px); }
  to { opacity: 1; transform: scale(1) translateY(0); }
}

.mc-modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px 10px;
  flex-shrink: 0;
}

.mc-modal-title {
  font-family: var(--font-body);
  font-size: 17px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.mc-modal-close {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--color-stone-500);
  cursor: pointer;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-800);
  }
}

.mc-modal-search {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 18px 10px;
  padding: 7px 12px;
  border: 1px solid var(--color-stone-200);
  border-radius: 10px;
  background: var(--color-stone-50);
  color: var(--color-stone-400);

  &:focus-within {
    border-color: var(--color-stone-400);
    background: #FFFFFF;
  }

  input {
    flex: 1;
    min-width: 0;
    border: none;
    outline: none;
    background: transparent;
    font-size: 13px;
    font-family: var(--font-body);
    color: var(--color-stone-800);

    &::placeholder { color: var(--color-stone-400); }
  }
}

.mc-modal-body {
  flex: 1;
  min-height: 180px;
  overflow-y: auto;
  padding: 2px 12px 12px;
}

.mc-modal-empty {
  text-align: center;
  padding: 40px 12px;
  font-size: 13px;
  color: var(--color-stone-400);
}

.mc-kb-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 8px;
  border: none;
  border-bottom: 1px solid var(--color-stone-100);
  background: transparent;
  text-align: left;
  font-family: var(--font-body);
  cursor: pointer;
  transition: background 0.15s ease;

  &:hover { background: var(--color-stone-50); }

  &.selected {
    background: #F5F8FF;
    .mc-kb-name { color: #1D4ED8; font-weight: 600; }
  }
}

.mc-kb-check {
  width: 17px;
  height: 17px;
  border-radius: 5px;
  border: 1.5px solid var(--color-stone-300);
  background: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #FFFFFF;
  flex-shrink: 0;
  transition: all 0.15s ease;

  &.checked {
    background: #2563EB;
    border-color: #2563EB;
  }
}

.mc-kb-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mc-kb-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mc-kb-meta {
  font-size: 12px;
  color: var(--color-stone-400);
}

.mc-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding-top: 12px;
}

.mc-page-btn {
  width: 26px;
  height: 26px;
  border: 1px solid var(--color-stone-200);
  border-radius: 7px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  cursor: pointer;

  &:hover:not(:disabled) { background: var(--color-stone-50); }
  &:disabled { opacity: 0.4; cursor: not-allowed; }
}

.mc-page-text {
  font-size: 12px;
  color: var(--color-stone-500);
}

.mc-modal-footer {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  border-top: 1px solid var(--color-stone-100);
}

.mc-modal-tip {
  font-size: 12px;
  color: var(--color-stone-500);
}

.mc-modal-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.mc-modal-btn {
  min-width: 70px;
  padding: 7px 14px;
  border-radius: 9px;
  font-size: 13px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s ease;

  &.cancel {
    border: 1px solid var(--color-stone-200);
    background: #FFFFFF;
    color: var(--color-stone-700);

    &:hover { background: var(--color-stone-50); }
  }

  &.confirm {
    border: none;
    background: #2563EB;
    color: #FFFFFF;

    &:hover { background: #1D4ED8; }
  }
}

// ---- 会话记录弹窗（居中，每页 8 条分页） ----
.mc-sessions-overlay {
  position: fixed;
  inset: 0;
  z-index: 1500;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(16, 18, 22, 0.42);
  backdrop-filter: blur(3px);
}

.mc-sessions-modal {
  width: min(560px, 100%);
  max-height: min(640px, calc(100vh - 48px));
  display: flex;
  flex-direction: column;
  background: #FFFFFF;
  border-radius: 18px;
  box-shadow: var(--shadow-xl);
  overflow: hidden;
  animation: mcModalIn 0.2s ease-out;
}

@keyframes mcModalIn {
  from { opacity: 0; transform: scale(0.96) translateY(8px); }
  to { opacity: 1; transform: scale(1) translateY(0); }
}

.mc-sessions-header {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 18px 20px 12px;
  border-bottom: 1px solid var(--color-stone-100);
}

.mc-sessions-title {
  font-family: var(--font-body);
  font-size: 16px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.mc-sessions-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 10px 14px 12px;
}

.mc-session-pagination {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 12px 16px 14px;
  border-top: 1px solid var(--color-stone-100);
}

.mc-page-num {
  min-width: 30px;
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--color-stone-200);
  border-radius: 8px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  font-family: var(--font-body);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-50);
    border-color: var(--color-stone-300);
  }

  &.active {
    background: var(--color-stone-800);
    border-color: var(--color-stone-800);
    color: #FFFFFF;
  }

  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

.mc-session-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 10px;
  border-radius: 10px;
  cursor: pointer;
  transition: background 0.15s ease;

  &:hover {
    background: var(--color-stone-50);

    .mc-session-delete { opacity: 1; }
  }

  &.active { background: var(--color-stone-100); }
}

.mc-session-info {
  flex: 1;
  min-width: 0;
}

.mc-session-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mc-session-tag {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 10.5px;
  font-weight: 600;

  &.live {
    background: #ECFDF5;
    color: #047857;
  }
}

.mc-session-meta {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--color-stone-400);
}

.mc-session-delete {
  flex-shrink: 0;
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--color-stone-400);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  opacity: 0;
  transition: all 0.15s ease;

  &:hover {
    background: #FEF2F2;
    color: var(--color-error);
  }
}
</style>
