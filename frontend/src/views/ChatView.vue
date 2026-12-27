<script setup lang="ts">
// ============================================================
// ChatView — AI 对话
// 布局：中间 ICON 与提示语 / 右上角新增对话与对话历史按钮
//      底部输入框 + 会议/知识库选择按钮（选择后才能开始对话）
// ============================================================
import { ref, computed, onMounted, nextTick, watch, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import { useChatStore } from '@/stores/chat'
import { useChatSSE } from '@/composables/useChatSSE'
import { renderMarkdown } from '@/utils/markdown'
import type { ChatSession, MeetingItem, KnowledgeItem } from '@/api/types'
import { MeetingStatus } from '@/api/types'
import { useAuthStore } from '@/stores'
import { meetingApi, knowledgeApi } from '@/api'

const chatStore = useChatStore()
const chatSSE = useChatSSE()
const auth = useAuthStore()

// ===== DOM 引用 =====
const chatScrollRef = ref<HTMLElement>()
const inputTextareaRef = ref<HTMLTextAreaElement>()

// ===== 上下文选择（会议 / 知识库） =====
const selectedMeetingIds = ref<string[]>([])
const selectedKnowledgeIds = ref<string[]>([])
const contextPanelOpen = ref(false)
const contextTab = ref<'meeting' | 'knowledge'>('meeting')
const contextSearch = ref('')

const meetingOptions = ref<MeetingItem[]>([])
const knowledgeOptions = ref<KnowledgeItem[]>([])
const optionsLoading = ref(false)

const hasContext = computed(
  () => selectedMeetingIds.value.length > 0 || selectedKnowledgeIds.value.length > 0
)
const contextCount = computed(
  () => selectedMeetingIds.value.length + selectedKnowledgeIds.value.length
)

const selectedMeetings = computed(() =>
  meetingOptions.value.filter((m) => selectedMeetingIds.value.includes(m.id))
)
const selectedKnowledge = computed(() =>
  knowledgeOptions.value.filter((k) => selectedKnowledgeIds.value.includes(k.id))
)

// ===== 历史会话抽屉 =====
const historyOpen = ref(false)
const sessionSearch = ref('')

const filteredSessions = computed(() => {
  const kw = sessionSearch.value.trim().toLowerCase()
  if (!kw) return chatStore.sessionList
  return chatStore.sessionList.filter((s) =>
    (s.session_name || '新会话').toLowerCase().includes(kw)
  )
})

// ===== 计算属性 =====
const currentSession = computed(() => chatStore.currentSession)
const canSend = computed(
  () => hasContext.value && !!inputText.value.trim() && !chatStore.isStreaming
)

// ===== 上下文面板 =====
async function loadContextOptions() {
  optionsLoading.value = true
  try {
    const [meetings, kbs] = await Promise.all([
      meetingApi.list(1, 50, contextSearch.value.trim() || undefined, MeetingStatus.FINISH),
      knowledgeApi.list(1, 50, contextSearch.value.trim() || undefined),
    ])
    meetingOptions.value = meetings.data || []
    knowledgeOptions.value = kbs.items || []
  } catch {
    meetingOptions.value = []
    knowledgeOptions.value = []
  } finally {
    optionsLoading.value = false
  }
}

function toggleContextPanel() {
  contextPanelOpen.value = !contextPanelOpen.value
  if (contextPanelOpen.value) {
    loadContextOptions()
  }
}

function toggleMeetingSelection(id: string) {
  const idx = selectedMeetingIds.value.indexOf(id)
  if (idx === -1) selectedMeetingIds.value.push(id)
  else selectedMeetingIds.value.splice(idx, 1)
}

function toggleKnowledgeSelection(id: string) {
  const idx = selectedKnowledgeIds.value.indexOf(id)
  if (idx === -1) selectedKnowledgeIds.value.push(id)
  else selectedKnowledgeIds.value.splice(idx, 1)
}

function removeContext(kind: 'meeting' | 'knowledge', id: string) {
  if (kind === 'meeting') {
    selectedMeetingIds.value = selectedMeetingIds.value.filter((x) => x !== id)
  } else {
    selectedKnowledgeIds.value = selectedKnowledgeIds.value.filter((x) => x !== id)
  }
}

function closeContextPanel() {
  contextPanelOpen.value = false
}

// ===== 会话列表操作 =====
async function loadSessions() {
  await chatStore.loadSessions()
}

async function selectSession(session: ChatSession) {
  chatStore.setCurrentSession(session)
  chatStore.restoreSelectionFromSession(session)
  selectedMeetingIds.value = [...(session.meeting_ids || [])]
  selectedKnowledgeIds.value = [...(session.knowledge_ids || [])]
  historyOpen.value = false
  await chatStore.loadHistory(session.session_id)
}

// ===== 删除会话 =====
const showDeleteConfirmDialog = ref(false)
const deleteTargetSessionId = ref('')
const deleteTargetSessionName = ref('')

function handleDeleteSession(sessionId: string, sessionName?: string) {
  deleteTargetSessionId.value = sessionId
  deleteTargetSessionName.value = sessionName || '新会话'
  showDeleteConfirmDialog.value = true
}

async function confirmDeleteSession() {
  const sessionId = deleteTargetSessionId.value
  showDeleteConfirmDialog.value = false
  try {
    await chatStore.deleteSession(sessionId)
    ElMessage.success('会话已删除')
    if (!chatStore.currentSession) {
      selectedMeetingIds.value = []
      selectedKnowledgeIds.value = []
    }
  } catch (e: any) {
    ElMessage.error(e.message || '删除失败')
  }
}

// ===== 新建对话 =====
function startNewChat() {
  chatStore.currentSession = null
  chatStore.clearMessages()
  chatStore.clearSelection()
  selectedMeetingIds.value = []
  selectedKnowledgeIds.value = []
  contextPanelOpen.value = false
  historyOpen.value = false
  inputText.value = ''
  nextTick(() => inputTextareaRef.value?.focus())
}

function openHistory() {
  historyOpen.value = !historyOpen.value
  contextPanelOpen.value = false
  if (historyOpen.value) loadSessions()
}

// ===== 消息发送 =====
const inputText = ref('')

async function handleSendMessage() {
  const text = inputText.value.trim()
  if (!text) return
  if (chatStore.isStreaming) return

  if (!hasContext.value) {
    ElMessage.warning('请先选择会议或知识库')
    contextPanelOpen.value = true
    return
  }

  // 无当前会话时，以本次选择创建本地会话（首次发消息后由后端落库）
  if (!currentSession.value) {
    const sessionId = `session_${Date.now()}_${Math.random().toString(36).slice(2, 9)}`
    chatStore.createLocalSession(
      sessionId,
      [...selectedMeetingIds.value],
      [...selectedKnowledgeIds.value],
      selectedKnowledgeIds.value.length > 0
    )
  } else {
    // 同步可能变化的上下文到会话
    chatStore.needKb = selectedKnowledgeIds.value.length > 0
    await chatStore.syncSessionContext(
      currentSession.value.session_id,
      [...selectedMeetingIds.value],
      [...selectedKnowledgeIds.value]
    )
  }

  inputText.value = ''
  scrollToBottom()

  chatStore.addUserMessage(text)

  const session = currentSession.value!
  await chatSSE.sendQuestion(
    session.session_id,
    text,
    selectedMeetingIds.value,
    selectedKnowledgeIds.value,
    selectedKnowledgeIds.value.length > 0
  )
}

function handleQuickQuestion(question: string) {
  if (!hasContext.value) {
    ElMessage.warning('请先选择会议或知识库')
    contextPanelOpen.value = true
    return
  }
  inputText.value = question
  handleSendMessage()
}

// ===== 滚动控制 =====
function scrollToBottom() {
  nextTick(() => {
    if (chatScrollRef.value) {
      chatScrollRef.value.scrollTop = chatScrollRef.value.scrollHeight
    }
  })
}

watch(() => chatStore.messages.length, () => {
  scrollToBottom()
})

watch(() => {
  const msgs = chatStore.messages
  return msgs.length > 0 ? msgs[msgs.length - 1].content : ''
}, () => {
  scrollToBottom()
})

function onDocClick(e: MouseEvent) {
  const target = e.target as HTMLElement | null
  if (!target) return
  if (target.closest('.context-popover') || target.closest('.input-context-btn')) return
  if (contextPanelOpen.value) contextPanelOpen.value = false
}

onMounted(async () => {
  await loadSessions()
  loadContextOptions()
  document.addEventListener('click', onDocClick)
})

onUnmounted(() => {
  document.removeEventListener('click', onDocClick)
})
</script>

<template>
  <DefaultLayout>
    <div class="chat-page">
      <!-- ========== 顶部操作区：新增对话 / 对话历史 ========== -->
      <div class="chat-topbar">
        <button type="button" class="topbar-icon-btn" title="新增对话" @click="startNewChat">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M12 5v14M5 12h14" />
          </svg>
        </button>
        <button
          type="button"
          class="topbar-icon-btn"
          :class="{ active: historyOpen }"
          title="对话历史"
          @click="openHistory"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M3 12a9 9 0 1 0 3-6.7" />
            <path d="M3 4v5h5" />
            <path d="M12 8v5l3 2" />
          </svg>
        </button>
      </div>

      <!-- ========== 消息滚动区 ========== -->
      <div ref="chatScrollRef" class="chat-scroll">
        <div v-if="chatStore.messages.length === 0" class="chat-welcome">
          <div class="welcome-glow"></div>
          <div class="welcome-icon">
            <svg width="34" height="34" viewBox="0 0 48 48" fill="none">
              <rect x="8" y="10" width="32" height="24" rx="8" fill="#262A30" />
              <circle cx="18" cy="22" r="2.4" fill="#FFFFFF" />
              <circle cx="30" cy="22" r="2.4" fill="#FFFFFF" />
              <path d="M18 27.5c2.4 2 9.6 2 12 0" stroke="#FFFFFF" stroke-width="1.8" stroke-linecap="round" />
              <path d="M24 34v4M18 40h12" stroke="#A5AAB4" stroke-width="2" stroke-linecap="round" />
            </svg>
          </div>
          <h2 class="welcome-title">
            <span class="wave">👋</span> Hi 我是你的AI助手小析
          </h2>
          <p class="welcome-desc">
            {{ currentSession ? '已开始新对话，继续向我提问吧' : '选择会议或知识库后，开始你的提问' }}
          </p>
        </div>

        <div
          v-for="(msg, idx) in chatStore.messages"
          :key="idx"
          class="msg-row"
          :class="msg.role"
        >
          <div class="msg-avatar" :class="msg.role">
            <span v-if="msg.role === 'assistant'">AI</span>
            <span v-else>{{ auth.username?.charAt(0) || '我' }}</span>
          </div>
          <div class="msg-content">
            <div
              v-if="msg.role === 'assistant'"
              class="msg-bubble"
              :class="{ streaming: msg.streaming }"
              v-html="renderMarkdown(msg.content)"
            />
            <div v-else class="msg-bubble">{{ msg.content }}</div>
            <div class="msg-meta">{{ msg.timestamp }}</div>
          </div>
        </div>
      </div>

      <!-- ========== 底部输入区 ========== -->
      <div class="chat-input-area">
        <div v-if="hasContext" class="context-tags">
          <span v-for="m in selectedMeetings" :key="`m-${m.id}`" class="context-tag">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M4 5h16v11H8l-4 3V5z" />
            </svg>
            {{ m.meeting_name }}
            <button type="button" class="tag-remove" @click="removeContext('meeting', m.id)">×</button>
          </span>
          <span v-for="k in selectedKnowledge" :key="`k-${k.id}`" class="context-tag kb">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
            </svg>
            {{ k.name }}
            <button type="button" class="tag-remove" @click="removeContext('knowledge', k.id)">×</button>
          </span>
        </div>

        <div v-if="chatStore.messages.length === 0" class="quick-questions">
          <button type="button" class="qq-chip" @click="handleQuickQuestion('帮我总结会议的核心内容')">
            帮我总结会议的核心内容
            <span class="qq-arrow">→</span>
          </button>
          <button type="button" class="qq-chip" @click="handleQuickQuestion('请整理会议待办')">
            请整理会议待办
            <span class="qq-arrow">→</span>
          </button>
          <button type="button" class="qq-chip" @click="handleQuickQuestion('为我写一份会议纪要，要求正式、规范')">
            为我写一份会议纪要，要求正式、规范
            <span class="qq-arrow">→</span>
          </button>
        </div>

        <div class="input-box" :class="{ focused: !!inputText }">
          <textarea
            ref="inputTextareaRef"
            v-model="inputText"
            class="chat-input"
            placeholder="直接发送消息或者添加更多文件"
            rows="1"
            :disabled="chatStore.isStreaming"
            @keydown.enter.exact.prevent="handleSendMessage"
          />
          <div class="input-actions">
            <div class="context-select-wrap">
              <button
                type="button"
                class="input-context-btn"
                :class="{ active: contextPanelOpen, selected: hasContext }"
                :title="'选择会议和知识库' + (hasContext ? `（已选 ${contextCount} 项）` : '')"
                @click.stop="toggleContextPanel"
              >
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                  <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" />
                  <circle cx="17.5" cy="16.5" r="4.2" fill="#FFFFFF" stroke="currentColor" stroke-width="1.9" />
                  <path d="M17.5 14.4v4.2M15.4 16.5h4.2" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" />
                </svg>
                <span v-if="hasContext" class="context-badge">{{ contextCount }}</span>
              </button>

              <div v-if="contextPanelOpen" class="context-popover" @click.stop>
                <div class="popover-header">
                  <div class="popover-tabs">
                    <button
                      type="button"
                      class="popover-tab"
                      :class="{ active: contextTab === 'meeting' }"
                      @click="contextTab = 'meeting'"
                    >
                      会议
                      <span v-if="selectedMeetingIds.length" class="tab-count">{{ selectedMeetingIds.length }}</span>
                    </button>
                    <button
                      type="button"
                      class="popover-tab"
                      :class="{ active: contextTab === 'knowledge' }"
                      @click="contextTab = 'knowledge'"
                    >
                      知识库
                      <span v-if="selectedKnowledgeIds.length" class="tab-count">{{ selectedKnowledgeIds.length }}</span>
                    </button>
                  </div>
                  <input
                    v-model="contextSearch"
                    type="text"
                    class="popover-search"
                    placeholder="搜索名称..."
                    @keyup.enter="loadContextOptions"
                  />
                </div>

                <div class="popover-body">
                  <div v-if="optionsLoading" class="popover-empty">加载中...</div>
                  <template v-else-if="contextTab === 'meeting'">
                    <div v-if="meetingOptions.length === 0" class="popover-empty">暂无可选的会议</div>
                    <button
                      v-for="m in meetingOptions"
                      :key="m.id"
                      type="button"
                      class="option-row"
                      :class="{ selected: selectedMeetingIds.includes(m.id) }"
                      @click="toggleMeetingSelection(m.id)"
                    >
                      <span class="option-check" :class="{ checked: selectedMeetingIds.includes(m.id) }">
                        <svg v-if="selectedMeetingIds.includes(m.id)" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                      </span>
                      <span class="option-info">
                        <span class="option-name">{{ m.meeting_name || '未命名会议' }}</span>
                        <span class="option-meta">{{ (m.create_time || '').slice(0, 16) || '--' }}</span>
                      </span>
                    </button>
                  </template>
                  <template v-else>
                    <div v-if="knowledgeOptions.length === 0" class="popover-empty">暂无可选的知识库</div>
                    <button
                      v-for="k in knowledgeOptions"
                      :key="k.id"
                      type="button"
                      class="option-row"
                      :class="{ selected: selectedKnowledgeIds.includes(k.id) }"
                      @click="toggleKnowledgeSelection(k.id)"
                    >
                      <span class="option-check" :class="{ checked: selectedKnowledgeIds.includes(k.id) }">
                        <svg v-if="selectedKnowledgeIds.includes(k.id)" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                      </span>
                      <span class="option-info">
                        <span class="option-name">{{ k.name }}</span>
                        <span class="option-meta">{{ k.file_count ?? 0 }} 个文件</span>
                      </span>
                    </button>
                  </template>
                </div>

                <div class="popover-footer">
                  <span class="popover-tip">
                    {{ hasContext ? `已选 ${contextCount} 项` : '请至少选择一个会议或知识库' }}
                  </span>
                  <button type="button" class="popover-confirm-btn" @click="closeContextPanel">完成</button>
                </div>
              </div>
            </div>

            <button
              type="button"
              class="chat-send-btn"
              :disabled="!canSend"
              title="发送"
              @click="handleSendMessage"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                <path d="M5 12h14M13 6l6 6-6 6" />
              </svg>
            </button>
          </div>
        </div>
      </div>

      <!-- ========== 历史会话抽屉 ========== -->
      <Transition name="drawer-fade">
        <div v-if="historyOpen" class="history-overlay" @click="historyOpen = false" />
      </Transition>
      <Transition name="drawer-slide">
        <aside v-if="historyOpen" class="history-drawer" @click.stop>
          <div class="history-header">
            <h2 class="history-title">对话历史</h2>
            <button type="button" class="history-close" @click="historyOpen = false">✕</button>
          </div>
          <div class="history-search">
            <input v-model="sessionSearch" type="text" placeholder="搜索对话..." />
          </div>
          <div class="history-list">
            <div v-if="chatStore.sessionLoading" class="history-empty">加载中...</div>
            <div v-else-if="filteredSessions.length === 0" class="history-empty">暂无对话记录</div>
            <template v-else>
              <div
                v-for="session in filteredSessions"
                :key="session.session_id"
                class="history-item"
                :class="{ active: currentSession?.session_id === session.session_id }"
                @click="selectSession(session)"
              >
                <div class="history-item-info">
                  <div class="history-item-title">{{ session.session_name || '新会话' }}</div>
                  <div class="history-item-meta">{{ session.update_time || '刚刚' }}</div>
                  <div class="history-item-tags">
                    <span v-if="session.meeting_ids?.length" class="history-tag">
                      {{ session.meeting_ids.length }} 个会议
                    </span>
                    <span v-if="session.knowledge_ids?.length" class="history-tag kb">
                      {{ session.knowledge_ids.length }} 个知识库
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  class="history-item-delete"
                  title="删除会话"
                  @click.stop="handleDeleteSession(session.session_id, session.session_name || undefined)"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13" />
                  </svg>
                </button>
              </div>
            </template>
          </div>
        </aside>
      </Transition>
    </div>

    <ConfirmDialog
      :visible="showDeleteConfirmDialog"
      title="删除会话"
      :message="`确定要删除会话「${deleteTargetSessionName}」吗？`"
      :highlight-text="deleteTargetSessionName"
      confirm-text="删除"
      cancel-text="取消"
      type="danger"
      @close="showDeleteConfirmDialog = false"
      @confirm="confirmDeleteSession"
    />
  </DefaultLayout>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.chat-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  position: relative;
  background: transparent;
}

// ============================================================
// 顶部操作区
// ============================================================
.chat-topbar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 18px 28px 0;
  flex-shrink: 0;
}

.topbar-icon-btn {
  width: 38px;
  height: 38px;
  border-radius: 50%;
  border: 1px solid var(--color-stone-200);
  background: #FFFFFF;
  color: var(--color-stone-600);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all var(--transition-fast);

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.active {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
    color: #FFFFFF;
  }
}

// ============================================================
// 消息滚动区
// ============================================================
.chat-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 20px 32px;
  display: flex;
  flex-direction: column;
}

.chat-welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  position: relative;
  padding-bottom: 40px;
  animation: fadeSlideIn 0.4s ease-out;
}

@keyframes fadeSlideIn {
  from { opacity: 0; transform: translateY(10px); }
  to { opacity: 1; transform: translateY(0); }
}

.welcome-glow {
  position: absolute;
  top: 50%;
  left: 50%;
  width: 520px;
  height: 320px;
  transform: translate(-50%, -58%);
  background: radial-gradient(ellipse at center, rgba(255, 255, 255, 0.95) 0%, rgba(244, 245, 247, 0) 70%);
  pointer-events: none;
}

.welcome-icon {
  position: relative;
  width: 76px;
  height: 76px;
  border-radius: 24px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  box-shadow: var(--shadow-md);
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 22px;
}

.welcome-title {
  position: relative;
  font-family: var(--font-body);
  font-size: 24px;
  font-weight: 700;
  color: var(--color-stone-800);
  margin-bottom: 8px;

  .wave {
    display: inline-block;
    margin-right: 4px;
  }
}

.welcome-desc {
  position: relative;
  font-size: 14px;
  color: var(--color-stone-400);
}

.msg-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 18px;
  width: 100%;
  max-width: 960px;
  margin-left: auto;
  margin-right: auto;
  animation: fadeSlideIn 0.3s ease-out;

  &.user {
    flex-direction: row-reverse;
  }
}

.msg-avatar {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 700;
  font-family: var(--font-body);

  &.assistant {
    background: var(--color-stone-900);
    color: #FFFFFF;
  }

  &.user {
    background: var(--color-stone-200);
    color: var(--color-stone-700);
  }
}

.msg-content {
  max-width: 76%;
  min-width: 0;
}

.msg-bubble {
  padding: 13px 16px;
  border-radius: 16px;
  font-size: 15px;
  line-height: 1.7;
  word-break: break-word;
  transition: padding 0.15s ease;

  .user & {
    background: var(--color-stone-800);
    color: #FFFFFF;
    border-bottom-right-radius: 5px;
    white-space: pre-wrap;
  }

  .assistant & {
    background: #FFFFFF;
    color: var(--color-stone-800);
    border: 1px solid var(--color-stone-200);
    border-bottom-left-radius: 5px;
  }

  .assistant & :deep(h1), .assistant & :deep(h2), .assistant & :deep(h3) {
    margin: 14px 0 8px;
    color: var(--color-stone-800);

    &:first-child { margin-top: 0; }
  }

  .assistant & :deep(p) { margin-bottom: 10px; }
  .assistant & :deep(p:last-child) { margin-bottom: 0; }

  .assistant & :deep(ul), .assistant & :deep(ol) {
    margin: 8px 0 12px;
    padding-left: 20px;
  }

  .assistant & :deep(li) { margin-bottom: 6px; }

  .assistant & :deep(code) {
    font-family: var(--font-mono);
    font-size: 13px;
    background: var(--color-stone-100);
    padding: 2px 6px;
    border-radius: 4px;
  }

  .assistant & :deep(pre) {
    background: var(--color-stone-900);
    color: var(--color-stone-100);
    padding: 14px 16px;
    border-radius: 10px;
    overflow-x: auto;
    margin: 12px 0;
    font-family: var(--font-mono);
    font-size: 13px;
    line-height: 1.6;
  }

  .assistant & :deep(pre code) {
    background: transparent;
    padding: 0;
    color: inherit;
  }

  .assistant & :deep(blockquote) {
    border-left: 3px solid var(--color-stone-300);
    background: var(--color-stone-50);
    padding: 10px 14px;
    margin: 12px 0;
    border-radius: 0 10px 10px 0;
  }
}

.msg-meta {
  font-size: 12px;
  color: var(--color-stone-400);
  margin-top: 6px;
  padding: 0 4px;

  .user & { text-align: right; }
}

.msg-bubble.streaming {
  > :last-child::after {
    content: '';
    display: inline-block;
    width: 2px;
    height: 1em;
    background: var(--color-stone-900);
    margin-left: 2px;
    animation: blink 0.8s infinite;
    vertical-align: text-bottom;
  }

  &:empty::after {
    content: '';
    display: inline-block;
    width: 2px;
    height: 1em;
    background: var(--color-stone-900);
    margin-left: 0;
    animation: blink 0.8s infinite;
    vertical-align: text-bottom;
  }
}

@keyframes blink {
  0%, 50% { opacity: 1; }
  51%, 100% { opacity: 0; }
}

// ============================================================
// 底部输入区
// ============================================================
.chat-input-area {
  flex-shrink: 0;
  padding: 0 32px 28px;
  width: 100%;
  max-width: 880px;
  margin: 0 auto;
}

.context-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.context-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: 20px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  font-size: 13px;
  color: var(--color-stone-700);
  max-width: 240px;

  svg { flex-shrink: 0; color: var(--color-stone-400); }
}

.tag-remove {
  border: none;
  background: transparent;
  color: var(--color-stone-400);
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
  padding: 0 1px;

  &:hover { color: var(--color-error); }
}

.quick-questions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.qq-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 14px;
  border: 1px solid var(--color-stone-200);
  border-radius: 20px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-size: 13px;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  .qq-arrow {
    color: var(--color-stone-400);
    transition: transform 0.15s;
  }

  &:hover {
    border-color: var(--color-stone-400);
    background: var(--color-stone-50);

    .qq-arrow { transform: translateX(2px); color: var(--color-stone-700); }
  }
}

.input-box {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  padding: 12px 14px 12px 18px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 22px;
  box-shadow: var(--shadow-sm);
  transition: all 0.2s;

  &:focus-within,
  &.focused {
    border-color: var(--color-stone-400);
    box-shadow: 0 4px 16px rgba(16, 18, 22, 0.06);
  }
}

.chat-input {
  flex: 1;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  font-size: 15px;
  font-family: var(--font-body);
  color: var(--color-stone-800);
  line-height: 1.6;
  min-height: 30px;
  max-height: 140px;
  padding: 5px 0;

  &::placeholder { color: var(--color-stone-400); }
}

.input-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.context-select-wrap {
  position: relative;
}

.input-context-btn {
  position: relative;
  width: 38px;
  height: 38px;
  border-radius: 50%;
  border: none;
  background: transparent;
  color: var(--color-stone-500);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.15s;

  &:hover,
  &.active {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.selected {
    color: var(--color-stone-900);
  }
}

.context-badge {
  position: absolute;
  top: 0;
  right: 0;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 8px;
  background: var(--color-stone-900);
  color: #FFFFFF;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  text-align: center;
}

.context-popover {
  position: absolute;
  right: 0;
  bottom: 50px;
  width: 330px;
  max-height: 420px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 16px;
  box-shadow: var(--shadow-xl);
  display: flex;
  flex-direction: column;
  z-index: 80;
  overflow: hidden;
  animation: popIn 0.16s ease-out;
}

@keyframes popIn {
  from { opacity: 0; transform: translateY(8px) scale(0.98); }
  to { opacity: 1; transform: translateY(0) scale(1); }
}

.popover-header {
  padding: 12px 14px 10px;
  border-bottom: 1px solid var(--color-stone-100);
}

.popover-tabs {
  display: flex;
  gap: 4px;
  padding: 3px;
  border-radius: 10px;
  background: var(--color-stone-100);
  margin-bottom: 10px;
}

.popover-tab {
  flex: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 7px 0;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--color-stone-500);
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  &.active {
    background: #FFFFFF;
    color: var(--color-stone-900);
    font-weight: 600;
    box-shadow: var(--shadow-sm);
  }
}

.tab-count {
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 8px;
  background: var(--color-stone-900);
  color: #FFFFFF;
  font-size: 11px;
  line-height: 16px;
  text-align: center;
}

.popover-search {
  width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--color-stone-200);
  border-radius: 9px;
  background: var(--color-stone-50);
  font-size: 13px;
  font-family: var(--font-body);
  color: var(--color-stone-800);
  outline: none;

  &:focus {
    border-color: var(--color-stone-400);
    background: #FFFFFF;
  }

  &::placeholder { color: var(--color-stone-400); }
}

.popover-body {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  min-height: 120px;
}

.popover-empty {
  text-align: center;
  padding: 32px 12px;
  font-size: 13px;
  color: var(--color-stone-400);
}

.option-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: none;
  border-radius: 10px;
  background: transparent;
  cursor: pointer;
  text-align: left;
  transition: background 0.15s;

  &:hover { background: var(--color-stone-50); }
  &.selected { background: var(--color-stone-100); }
}

.option-check {
  width: 18px;
  height: 18px;
  border-radius: 5px;
  border: 1.5px solid var(--color-stone-300);
  background: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #FFFFFF;
  flex-shrink: 0;
  transition: all 0.15s;

  &.checked {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
  }
}

.option-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.option-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.option-meta {
  font-size: 12px;
  color: var(--color-stone-400);
}

.popover-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  border-top: 1px solid var(--color-stone-100);
  background: var(--color-stone-50);
}

.popover-tip {
  font-size: 12px;
  color: var(--color-stone-500);
}

.popover-confirm-btn {
  padding: 6px 16px;
  border: none;
  border-radius: 8px;
  background: var(--color-stone-800);
  color: #FFFFFF;
  font-size: 13px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;

  &:hover { background: var(--color-stone-900); }
}

.chat-send-btn {
  width: 38px;
  height: 38px;
  border: none;
  border-radius: 50%;
  background: var(--color-stone-900);
  color: #FFFFFF;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s;
  flex-shrink: 0;

  &:hover:not(:disabled) {
    background: var(--color-stone-700);
  }

  &:disabled {
    background: var(--color-stone-200);
    color: #FFFFFF;
    cursor: not-allowed;
  }
}

// ============================================================
// 历史会话抽屉
// ============================================================
.history-overlay {
  position: fixed;
  inset: 0;
  background: rgba(16, 18, 22, 0.28);
  z-index: 90;
}

.history-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: min(360px, 92vw);
  background: #FFFFFF;
  border-left: 1px solid var(--color-stone-200);
  box-shadow: var(--shadow-xl);
  z-index: 91;
  display: flex;
  flex-direction: column;
}

.drawer-fade-enter-active { transition: opacity 0.2s ease; }
.drawer-fade-leave-active { transition: opacity 0.18s ease; }
.drawer-fade-enter-from,
.drawer-fade-leave-to { opacity: 0; }

.drawer-slide-enter-active { transition: transform 0.24s cubic-bezier(0.16, 1, 0.3, 1); }
.drawer-slide-leave-active { transition: transform 0.2s cubic-bezier(0.16, 1, 0.3, 1); }
.drawer-slide-enter-from,
.drawer-slide-leave-to { transform: translateX(100%); }

.history-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 20px 12px;
}

.history-title {
  font-family: var(--font-body);
  font-size: 17px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.history-close {
  width: 30px;
  height: 30px;
  border: none;
  border-radius: 8px;
  background: var(--color-stone-100);
  color: var(--color-stone-500);
  cursor: pointer;
  font-size: 14px;

  &:hover {
    background: var(--color-stone-200);
    color: var(--color-stone-800);
  }
}

.history-search {
  padding: 0 20px 12px;

  input {
    width: 100%;
    padding: 9px 12px;
    border: 1px solid var(--color-stone-200);
    border-radius: 10px;
    background: var(--color-stone-50);
    font-size: 14px;
    font-family: var(--font-body);
    color: var(--color-stone-800);
    outline: none;

    &:focus {
      border-color: var(--color-stone-400);
      background: #FFFFFF;
    }

    &::placeholder { color: var(--color-stone-400); }
  }
}

.history-list {
  flex: 1;
  overflow-y: auto;
  padding: 0 12px 16px;
}

.history-empty {
  text-align: center;
  padding: 40px 16px;
  font-size: 14px;
  color: var(--color-stone-400);
}

.history-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px;
  border-radius: 12px;
  cursor: pointer;
  transition: background 0.15s;
  margin-bottom: 2px;

  &:hover {
    background: var(--color-stone-50);

    .history-item-delete { opacity: 1; }
  }

  &.active {
    background: var(--color-stone-100);
  }
}

.history-item-info {
  flex: 1;
  min-width: 0;
}

.history-item-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.history-item-meta {
  font-size: 12px;
  color: var(--color-stone-400);
  margin-top: 3px;
}

.history-item-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-top: 6px;
}

.history-tag {
  font-size: 11px;
  font-weight: 500;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--color-stone-100);
  color: var(--color-stone-600);

  &.kb {
    background: #EFF6FF;
    color: #3B82F6;
  }
}

.history-item-delete {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--color-stone-400);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  opacity: 0;
  transition: all 0.15s;
  flex-shrink: 0;

  &:hover {
    background: #FEF2F2;
    color: var(--color-error);
  }
}

// ============================================================
// 响应式
// ============================================================
@include respond-to(sm) {
  .chat-page {
    height: calc(100dvh - 64px);
    background: rgb(245, 246, 247);
  }

  .chat-topbar {
    padding: 12px 14px 0;
  }

  .chat-scroll {
    padding: 14px;
  }

  .chat-input-area {
    padding: 0 12px 14px;
  }

  .welcome-title {
    font-size: 20px;
  }

  .msg-content {
    max-width: 86%;
  }

  .qq-chip {
    padding: 7px 11px;
    font-size: 12px;
  }

  .context-popover {
    width: min(330px, calc(100vw - 40px));
    right: -52px;
  }
}
</style>
