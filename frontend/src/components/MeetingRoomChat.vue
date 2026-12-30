<script setup lang="ts">
// ============================================================
// MeetingRoomChat — 会议进行中 AI 对话（scope = meeting_live）
// - 仅使用当前会议的"会中默认会话"（每用户每会议唯一，无新建会话）
// - 对话信息源：本会议实时转录（后端读取最近 20 句）+ 所选知识库
// - 后端 /chat/temp/question（NDJSON 流，持久化默认会话）
// - 支持知识库选择、深度思考开关、停止生成、错误重试、引用来源展示
// ============================================================
import { ref, computed, nextTick, watch, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { chatApi, knowledgeApi } from '@/api'
import { generateChatSessionId } from '@/api/modules/chat'
import type { ChatSession, ChatSource, KnowledgeItem } from '@/api/types'
import { useMeetingStore } from '@/stores'
import { useTempChat } from '@/composables/useTempChat'
import ChatSourcesBlock from '@/components/ChatSourcesBlock.vue'
import { renderMarkdown } from '@/utils/markdown'

// 兼容旧调用方传入的 context（不再用于请求，后端直接读取实时转录）
// enable-thinking：由父组件（会议页头部右上角）控制的深度思考开关，双向同步
const props = defineProps<{
  context?: string
  enableThinking?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:enableThinking', value: boolean): void
  (e: 'thinking-change', value: boolean): void
  (e: 'streaming-change', value: boolean): void
}>()

interface ChatMsg {
  role: 'user' | 'assistant'
  content: string
  time: string
  streaming?: boolean
  sources?: ChatSource[]
}

const route = useRoute()
const meetingStore = useMeetingStore()
const { streaming, sessionId: defaultSessionId, ask, abort } = useTempChat()

// 当前会议 ID：优先路由参数，回退 meeting store
const meetingId = computed(() => {
  const fromRoute = route.params.meetingId
  if (typeof fromRoute === 'string' && fromRoute) return fromRoute
  return meetingStore.currentMeetingId || ''
})

const messages = ref<ChatMsg[]>([])
const inputText = ref('')
const scrollRef = ref<HTMLElement | null>(null)
const inputRef = ref<HTMLTextAreaElement | null>(null)
const retryQuestion = ref<string | null>(null)
/** 重试时复用上次的 clientMsgId，避免后端重复落库用户消息 */
const retryClientMsgId = ref<string | null>(null)
/** 当前会中默认会话 ID（服务端返回的实际会话 ID 优先） */
const activeSessionId = ref<string | null>(null)
/** 思考开关（默认关闭；会中默认会话持久化；与父组件双向同步） */
const enableThinking = ref(false)
const historyLoading = ref(false)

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
const selectedKnowledge = computed(() =>
  selectedKnowledgeIds.value
    .map((id) => knowledgeMetaMap.value[id])
    .filter((k): k is KnowledgeItem => !!k)
)
const kbCount = computed(() => selectedKnowledgeIds.value.length)
const canSend = computed(() => !!inputText.value.trim() && !streaming.value)

const quickQuestions = [
  '总结当前讨论要点',
  '目前的核心议题是什么？',
  '提取一下提到的行动项',
]

function formatTime(): string {
  return new Date().toLocaleTimeString('zh-CN', { hour12: false })
}

function formatMeetingTime(time: string | null | undefined): string {
  if (!time) return '--'
  return time.length > 16 ? time.slice(0, 16) : time
}

function scrollToBottom() {
  nextTick(() => {
    const el = scrollRef.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

watch(() => messages.value.length, scrollToBottom)
watch(
  () => {
    const list = messages.value
    return list.length > 0 ? list[list.length - 1].content : ''
  },
  scrollToBottom,
)

// ---- 会中默认会话加载 ----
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

/** 加载当前会议的会中默认会话（含历史消息、知识库、思考开关） */
async function restoreDefaultLiveSession() {
  const mid = meetingId.value
  if (!mid) return
  historyLoading.value = true
  try {
    const data = await chatApi.getSessionList(1, 20, { scope: 'meeting_live', meeting_id: mid })
    const session: ChatSession | undefined = (data.items || []).find((s) => s.is_default)
    if (!session) return
    activeSessionId.value = session.session_id
    defaultSessionId.value = session.session_id
    syncThinking(!!session.enable_thinking)
    selectedKnowledgeIds.value = [...(session.knowledge_ids || [])]
    await ensureKnowledgeMeta()
    const history = await chatApi.getChatList(session.session_id, 1, 100)
    messages.value = (history.items || []).map((item) => ({
      role: item.role,
      content: item.content,
      time: item.create_time || formatTime(),
      sources: item.sources || [],
    }))
    scrollToBottom()
  } catch {
    // 加载失败时保持空白会话（首次提问时后端自动创建默认会话）
  } finally {
    historyLoading.value = false
  }
}

// ---- 思考开关（输入栏内按钮触发；变更后同步给父组件并持久化到默认会话） ----
function syncThinking(value: boolean) {
  enableThinking.value = value
  emit('update:enableThinking', value)
  emit('thinking-change', value)
}

async function handleToggleThinking(value: boolean) {
  const sid = activeSessionId.value
  if (!sid) return
  try {
    await chatApi.updateSession({ session_id: sid, enable_thinking: value })
  } catch (e: any) {
    syncThinking(!value)
    ElMessage.error(e?.message || '思考开关保存失败')
  }
}

/** 输入栏深度思考按钮：本地切换并持久化 */
function toggleThinking() {
  if (streaming.value) return
  const next = !enableThinking.value
  syncThinking(next)
  void handleToggleThinking(next)
}

// 父组件显式传入的 enableThinking 变化时同步到本地（本地点击已经通过 syncThinking 同步，这里避免重复持久化）
watch(
  () => props.enableThinking,
  (val) => {
    if (typeof val !== 'boolean' || val === enableThinking.value) return
    enableThinking.value = val
  },
)

// 流式状态同步给父组件（用于禁用相关按钮等）
watch(streaming, (val) => emit('streaming-change', !!val))

// ---- 知识库弹窗 ----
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

function removeKnowledge(id: string) {
  selectedKnowledgeIds.value = selectedKnowledgeIds.value.filter((x) => x !== id)
}

function handleKbKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && kbModalOpen.value) kbModalOpen.value = false
}

watch(kbModalOpen, (val) => {
  if (val) document.addEventListener('keydown', handleKbKeydown)
  else document.removeEventListener('keydown', handleKbKeydown)
})

async function sendMessage(questionOverride?: string, reusedClientMsgId?: string) {
  const question = (questionOverride ?? inputText.value).trim()
  const clientMsgId = reusedClientMsgId
  if (!question || streaming.value) return
  const mid = meetingId.value
  if (!mid) {
    ElMessage.error('未获取到当前会议ID')
    return
  }

  messages.value.push({
    role: 'user',
    content: question,
    time: formatTime(),
  })
  messages.value.push({
    role: 'assistant',
    content: '',
    time: formatTime(),
    streaming: true,
    sources: [],
  })
  if (questionOverride === undefined) inputText.value = ''
  retryQuestion.value = null

  const aiMsg = messages.value[messages.value.length - 1]

  const clientMsgIdRef = clientMsgId || `cm_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
  const result = await ask({
    meetingId: mid,
    question,
    knowledgeIds: [...selectedKnowledgeIds.value],
    // 尚未拿到服务端默认会话 ID 时传前端生成 id，由服务端首行 session 事件回传实际 ID
    sessionId: activeSessionId.value || generateChatSessionId(),
    enableThinking: enableThinking.value,
    clientMsgId: clientMsgIdRef,
    onSession: (sid) => {
      activeSessionId.value = sid
      defaultSessionId.value = sid
    },
    onToken: (token) => {
      aiMsg.content += token
    },
    onDone: (sources) => {
      aiMsg.streaming = false
      if (sources && sources.length > 0) aiMsg.sources = sources
      if (!aiMsg.content.trim()) {
        aiMsg.content = '（未获取到回复内容）'
      }
    },
    onError: (message) => {
      aiMsg.streaming = false
      if (!aiMsg.content.trim()) {
        // 无任何输出的失败气泡移除，便于重试
        const idx = messages.value.indexOf(aiMsg)
        if (idx !== -1) messages.value.splice(idx, 1)
      }
      retryQuestion.value = question
      retryClientMsgId.value = clientMsgIdRef
      ElMessage.error(message)
    },
  })
  if (result.sources.length > 0 && !aiMsg.sources?.length) {
    aiMsg.sources = result.sources
  }
}

function handleQuickQuestion(question: string) {
  if (streaming.value) return
  void sendMessage(question)
}

function retryLast() {
  if (!retryQuestion.value || streaming.value) return
  const q = retryQuestion.value
  const reusedId = retryClientMsgId.value || undefined
  // 移除上一轮失败后残留的用户消息（若最后一条仍是该问题）
  const last = messages.value[messages.value.length - 1]
  if (last && last.role === 'user' && last.content === q) {
    messages.value.pop()
  }
  retryQuestion.value = null
  retryClientMsgId.value = null
  void sendMessage(q, reusedId)
}

function stopStream() {
  abort()
  const last = messages.value[messages.value.length - 1]
  if (last && last.role === 'assistant' && last.streaming) {
    last.streaming = false
  }
}

onMounted(() => {
  void restoreDefaultLiveSession()
})

onUnmounted(() => {
  abort()
  document.removeEventListener('keydown', handleKbKeydown)
})
</script>

<template>
  <div class="room-chat">
    <!-- 消息区 -->
    <div ref="scrollRef" class="rc-scroll">
      <div v-if="messages.length === 0" class="rc-welcome">
        <div class="rc-welcome-icon">
          <svg width="24" height="24" viewBox="0 0 48 48" fill="none">
            <rect x="8" y="10" width="32" height="24" rx="8" fill="#262A30" />
            <circle cx="18" cy="22" r="2.4" fill="#FFFFFF" />
            <circle cx="30" cy="22" r="2.4" fill="#FFFFFF" />
            <path d="M18 27.5c2.4 2 9.6 2 12 0" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" />
            <path d="M24 34v4M18 40h12" stroke="#A5AAB4" stroke-width="2" stroke-linecap="round" />
          </svg>
        </div>
        <p class="rc-welcome-title">Hi 我是你的AI助手小析</p>
        <p class="rc-welcome-desc">{{ historyLoading ? '正在加载会中对话记录...' : '可以随时问我当前会议的讨论内容' }}</p>
      </div>

      <div
        v-for="(msg, idx) in messages"
        :key="idx"
        class="rc-msg-row"
        :class="msg.role"
      >
        <div class="rc-avatar" :class="msg.role">
          <span v-if="msg.role === 'assistant'">AI</span>
          <span v-else>我</span>
        </div>
        <div class="rc-msg-content">
          <div
            v-if="msg.role === 'assistant'"
            class="rc-bubble"
            :class="{ streaming: msg.streaming }"
            v-html="renderMarkdown(msg.content)"
          />
          <div v-else class="rc-bubble">{{ msg.content }}</div>
          <ChatSourcesBlock
            v-if="msg.role === 'assistant' && (msg.sources?.length || 0) > 0"
            :sources="msg.sources"
            compact
          />
        </div>
      </div>

      <div v-if="retryQuestion && !streaming" class="rc-retry">
        <span>回答失败</span>
        <button type="button" class="rc-retry-btn" @click="retryLast">重试</button>
      </div>
    </div>

    <!-- 知识库标签 -->
    <div v-if="selectedKnowledge.length > 0" class="rc-kb-tags">
      <span v-for="k in selectedKnowledge" :key="k.id" class="rc-kb-chip" :title="k.name">
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
        </svg>
        <span class="rc-kb-chip-name">{{ k.name }}</span>
        <button type="button" class="rc-kb-chip-remove" title="移除知识库" @click="removeKnowledge(k.id)">×</button>
      </span>
    </div>

    <!-- 输入区 -->
    <div class="rc-input-area">
      <div v-if="messages.length === 0" class="rc-quick-questions">
        <button
          v-for="q in quickQuestions"
          :key="q"
          type="button"
          class="rc-qq-chip"
          :disabled="streaming"
          @click="handleQuickQuestion(q)"
        >{{ q }}</button>
      </div>
      <div class="rc-input-box" :class="{ focused: !!inputText }">
        <textarea
          ref="inputRef"
          v-model="inputText"
          class="rc-input"
          placeholder="基于当前会议内容提问..."
          rows="1"
          :disabled="streaming"
          @keydown.enter.exact.prevent="sendMessage()"
        />
        <div class="rc-input-actions">
          <button
            type="button"
            class="rc-kb-btn"
            :class="{ active: kbModalOpen, selected: kbCount > 0 }"
            :title="kbCount > 0 ? `选择知识库（已选 ${kbCount} 个）` : '选择知识库'"
            aria-label="选择知识库"
            @click="openKbModal"
          >
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
              <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
            </svg>
            <span v-if="kbCount > 0" class="rc-kb-badge">{{ kbCount }}</span>
          </button>
          <!-- 深度思考开关（位于输入栏右侧、发送按钮左侧） -->
          <button
            type="button"
            class="rc-thinking-btn"
            :class="{ active: enableThinking }"
            :disabled="streaming"
            :title="enableThinking ? '深度思考已开启（回答更深入，但首字会更慢）' : '开启深度思考'"
            aria-label="深度思考"
            @click="toggleThinking"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
              <path d="M9 18h6M10 21h4" />
              <path d="M12 3a6 6 0 0 0-3.5 10.9c.6.45 1 1.15 1 1.9V16h5v-.2c0-.75.4-1.45 1-1.9A6 6 0 0 0 12 3z" />
            </svg>
          </button>
          <button
            v-if="streaming"
            type="button"
            class="rc-stop-btn"
            title="停止回答"
            aria-label="停止回答"
            @click="stopStream"
          >
            <span></span>
          </button>
          <button
            v-else
            type="button"
            class="rc-send-btn"
            :disabled="!canSend"
            title="发送"
            aria-label="发送"
            @click="sendMessage()"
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
      <div v-if="kbModalOpen" class="rc-modal-overlay" @click.self="closeKbModal">
        <div class="rc-modal">
          <div class="rc-modal-header">
            <h2 class="rc-modal-title">选择知识库</h2>
            <button type="button" class="rc-modal-close" title="关闭" @click="closeKbModal">✕</button>
          </div>
          <div class="rc-modal-search">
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
          <div class="rc-modal-body">
            <div v-if="kbLoading && kbOptions.length === 0" class="rc-modal-empty">加载中...</div>
            <div v-else-if="kbOptions.length === 0" class="rc-modal-empty">暂无可选的知识库</div>
            <template v-else>
              <button
                v-for="k in kbOptions"
                :key="k.id"
                type="button"
                class="rc-kb-row"
                :class="{ selected: draftKnowledgeIds.includes(k.id) }"
                @click="toggleDraftKnowledge(k.id)"
              >
                <span class="rc-kb-check" :class="{ checked: draftKnowledgeIds.includes(k.id) }">
                  <svg v-if="draftKnowledgeIds.includes(k.id)" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                </span>
                <span class="rc-kb-info">
                  <span class="rc-kb-name">{{ k.name }}</span>
                  <span class="rc-kb-meta">{{ formatMeetingTime(k.create_time) }} · {{ k.file_count ?? 0 }} 个文件</span>
                </span>
              </button>
              <div v-if="kbPages > 1" class="rc-pagination">
                <button
                  type="button"
                  class="rc-page-btn"
                  :disabled="kbPage <= 1 || kbLoading"
                  @click="handleKbPageChange(kbPage - 1)"
                >‹</button>
                <span class="rc-page-text">{{ kbPage }} / {{ kbPages }}</span>
                <button
                  type="button"
                  class="rc-page-btn"
                  :disabled="kbPage >= kbPages || kbLoading"
                  @click="handleKbPageChange(kbPage + 1)"
                >›</button>
              </div>
            </template>
          </div>
          <div class="rc-modal-footer">
            <span class="rc-modal-tip">
              {{ draftKnowledgeIds.length > 0 ? `已选 ${draftKnowledgeIds.length} 个知识库` : '未选择知识库时仅基于当前会议回答' }}
            </span>
            <div class="rc-modal-actions">
              <button type="button" class="rc-modal-btn cancel" @click="closeKbModal">取消</button>
              <button type="button" class="rc-modal-btn confirm" @click="confirmKbSelection">确定</button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.room-chat {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

// ---- 消息区 ----
.rc-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  padding: 2px 2px 8px;
}

.rc-welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 16px 12px;
}

.rc-welcome-icon {
  width: 52px;
  height: 52px;
  border-radius: 16px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  box-shadow: var(--shadow-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 12px;
}

.rc-welcome-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-stone-800);
  margin-bottom: 4px;
}

.rc-welcome-desc {
  font-size: 12.5px;
  color: var(--color-stone-400);
  line-height: 1.6;
}

.rc-msg-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 12px;
  animation: rcFadeIn 0.25s ease-out;

  &.user {
    flex-direction: row-reverse;
  }
}

@keyframes rcFadeIn {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}

.rc-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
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

.rc-msg-content {
  max-width: 82%;
  min-width: 0;
}

.rc-bubble {
  padding: 9px 12px;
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

.rc-bubble.streaming {
  > :last-child::after,
  &:empty::after {
    content: '';
    display: inline-block;
    width: 2px;
    height: 1em;
    background: var(--color-stone-900);
    margin-left: 2px;
    animation: rcBlink 0.8s infinite;
    vertical-align: text-bottom;
  }
}

@keyframes rcBlink {
  0%, 50% { opacity: 1; }
  51%, 100% { opacity: 0; }
}

.rc-retry {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 2px 0 8px;
  font-size: 12px;
  color: var(--color-stone-400);
}

.rc-retry-btn {
  padding: 3px 10px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-size: 12px;
  font-family: var(--font-body);
  cursor: pointer;

  &:hover {
    background: var(--color-stone-100);
  }
}

// ---- 知识库标签 ----
.rc-kb-tags {
  flex-shrink: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 0 8px;
}

.rc-kb-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 190px;
  padding: 3px 8px;
  border-radius: 999px;
  background: #EFF6FF;
  color: #1D4ED8;
  font-size: 12px;
  font-weight: 500;

  svg { flex-shrink: 0; }
}

.rc-kb-chip-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rc-kb-chip-remove {
  border: none;
  background: transparent;
  color: inherit;
  cursor: pointer;
  font-size: 13px;
  line-height: 1;
  padding: 0 1px;
  opacity: 0.7;

  &:hover { opacity: 1; }
}

// ---- 输入区 ----
.rc-input-area {
  flex-shrink: 0;
  padding-top: 4px;
}

.rc-quick-questions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.rc-qq-chip {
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

  &:hover:not(:disabled) {
    border-color: var(--color-stone-400);
    background: var(--color-stone-50);
  }

  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

.rc-input-box {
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

.rc-input {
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

.rc-input-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

// 深度思考开关（位于输入栏内、发送按钮左侧）
.rc-thinking-btn {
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

  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

.rc-kb-btn {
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

.rc-kb-badge {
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

.rc-send-btn,
.rc-stop-btn {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.15s ease;
}

.rc-send-btn {
  background: var(--color-stone-900);
  color: #FFFFFF;

  &:hover:not(:disabled) { background: var(--color-stone-700); }
  &:disabled {
    background: var(--color-stone-200);
    cursor: not-allowed;
  }
}

.rc-stop-btn {
  background: var(--color-stone-800);
  color: #FFFFFF;

  span {
    width: 9px;
    height: 9px;
    border-radius: 2px;
    background: currentColor;
    display: block;
  }

  &:hover { background: var(--color-stone-900); }
}

// ---- 知识库弹窗 ----
.rc-modal-overlay {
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

.rc-modal {
  width: 100%;
  max-width: 480px;
  max-height: 78vh;
  display: flex;
  flex-direction: column;
  background: #FFFFFF;
  border-radius: 18px;
  box-shadow: var(--shadow-xl);
  overflow: hidden;
  animation: rcModalIn 0.18s ease-out;
}

@keyframes rcModalIn {
  from { opacity: 0; transform: scale(0.96) translateY(6px); }
  to { opacity: 1; transform: scale(1) translateY(0); }
}

.rc-modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 18px 10px;
  flex-shrink: 0;
}

.rc-modal-title {
  font-family: var(--font-body);
  font-size: 17px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.rc-modal-close {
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

.rc-modal-search {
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

.rc-modal-body {
  flex: 1;
  min-height: 180px;
  overflow-y: auto;
  padding: 2px 12px 12px;
}

.rc-modal-empty {
  text-align: center;
  padding: 40px 12px;
  font-size: 13px;
  color: var(--color-stone-400);
}

.rc-kb-row {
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
    .rc-kb-name { color: #1D4ED8; font-weight: 600; }
  }
}

.rc-kb-check {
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

.rc-kb-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.rc-kb-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rc-kb-meta {
  font-size: 12px;
  color: var(--color-stone-400);
}

.rc-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding-top: 12px;
}

.rc-page-btn {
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

.rc-page-text {
  font-size: 12px;
  color: var(--color-stone-500);
}

.rc-modal-footer {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  border-top: 1px solid var(--color-stone-100);
}

.rc-modal-tip {
  font-size: 12px;
  color: var(--color-stone-500);
}

.rc-modal-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.rc-modal-btn {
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

// 深度思考开关位于 AI 对话区输入栏内、发送按钮左侧（rc-thinking-btn）
</style>
