// ============================================================
// Chat Store — Session-based AI 对话状态管理
// 管理会话列表（按 scope/meeting_id）/ 当前会话消息（含 sources）/ 流式输出状态
// 注意：need_kb 已移除，知识库按 knowledge_ids 非空决定是否检索
// ============================================================

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { chatApi, knowledgeApi, meetingApi } from '@/api'
import type {
  ChatSession,
  ChatMessageItem,
  ChatScope,
  ChatSource,
  KnowledgeItem,
  MeetingItem,
  SessionListFilter,
} from '@/api/types'
import { MeetingStatus } from '@/api/types'

/** 单条会话最多可选的会议 / 知识库数量（与后端上限一致） */
export const MAX_CONTEXT_MEETINGS = 5
export const MAX_CONTEXT_KNOWLEDGE = 5

export interface ChatMessage {
  chat_id?: number
  role: 'user' | 'assistant'
  content: string
  timestamp: string
  streaming?: boolean
  /** 引用来源（assistant 消息，后端结构化 sources） */
  sources?: ChatSource[]
}

export const useChatStore = defineStore('chat', () => {
  // ===== 会话列表 =====
  const sessionList = ref<ChatSession[]>([])
  const sessionTotal = ref(0)
  const sessionPage = ref(1)
  const sessionPageSize = ref(20)
  const sessionLoading = ref(false)
  const sessionSearch = ref('')
  /** 当前列表过滤条件（对话页固定 scope=global） */
  const sessionScopeFilter = ref<ChatScope | null>(null)
  const sessionMeetingIdFilter = ref<string | null>(null)

  // ===== 当前会话 =====
  const currentSession = ref<ChatSession | null>(null)
  const messages = ref<ChatMessage[]>([])
  const isStreaming = ref(false)

  // ===== 可用选项（新建会话弹窗用）=====
  const availableMeetings = ref<MeetingItem[]>([])
  const availableKnowledge = ref<KnowledgeItem[]>([])
  const meetingPage = ref(1)
  const knowledgePage = ref(1)
  const meetingTotal = ref(0)
  const knowledgeTotal = ref(0)
  const meetingSearch = ref('')
  const knowledgeSearch = ref('')
  const meetingsLoading = ref(false)
  const knowledgeLoading = ref(false)

  // ===== 已选项（新建/修改讨论范围）=====
  const selectedMeetingIds = ref<string[]>([])
  const selectedKnowledgeIds = ref<string[]>([])

  // ===== 计算属性 =====
  const currentSessionId = computed(() => currentSession.value?.session_id || null)
  const hasSelection = computed(
    () => selectedMeetingIds.value.length > 0 || selectedKnowledgeIds.value.length > 0,
  )

  // ===== Actions: 会话列表 =====

  /**
   * 获取会话列表
   * @param page 页码
   * @param filter 过滤 { scope?, meeting_id? }（未传沿用上次过滤；都未传返回全部）
   */
  async function loadSessions(page = 1, filter?: SessionListFilter): Promise<void> {
    sessionLoading.value = true
    sessionPage.value = page
    if (filter) {
      sessionScopeFilter.value = filter.scope ?? null
      sessionMeetingIdFilter.value = filter.meeting_id ?? null
    }
    const effectiveFilter: SessionListFilter = {
      scope: sessionScopeFilter.value,
      meeting_id: sessionMeetingIdFilter.value,
    }
    try {
      const data = await chatApi.getSessionList(
        sessionPage.value,
        sessionPageSize.value,
        effectiveFilter,
      )
      let items = data.items
      // 前端搜索过滤
      if (sessionSearch.value) {
        const keyword = sessionSearch.value.toLowerCase()
        items = items.filter(s => (s.session_name || '新会话').toLowerCase().includes(keyword))
      }
      sessionList.value = items
      sessionTotal.value = data.total

      // 当前会话不在刷新后的列表中时，仅清理"已落库但已不存在"的会话；
      // 本地预创建（user_id=0 且无 update_time，首条消息尚未发送/未刷新）的会话保留
      if (currentSession.value) {
        const stillExists = items.some(s => s.session_id === currentSession.value!.session_id)
        const isLocalOnly = currentSession.value.user_id === 0 && !currentSession.value.update_time
        if (!stillExists && !isLocalOnly) {
          currentSession.value = null
          messages.value = []
        }
      }
    } finally {
      sessionLoading.value = false
    }
  }

  /** 搜索会话（沿用当前过滤条件） */
  function searchSessions(keyword: string): void {
    sessionSearch.value = keyword
    loadSessions(1)
  }

  /** 选中会话 */
  function setCurrentSession(session: ChatSession): void {
    currentSession.value = session
    messages.value = []
  }

  /** 删除会话 */
  async function deleteSession(sessionId: string): Promise<void> {
    await chatApi.deleteSession(sessionId)
    sessionList.value = sessionList.value.filter(s => s.session_id !== sessionId)
    if (currentSession.value?.session_id === sessionId) {
      currentSession.value = null
      messages.value = []
    }
  }

  // ===== Actions: 可用选项 =====

  /** 加载可用会议列表（分页） */
  async function loadAvailableMeetings(page = 1, search = ''): Promise<void> {
    meetingsLoading.value = true
    meetingPage.value = page
    meetingSearch.value = search
    try {
      // 调用后端分页接口 POST /meeting/list，只拉取「解析完成」的会议
      const data = await meetingApi.list(page, 5, undefined, MeetingStatus.FINISH)
      let items = data.data || []
      // 前端搜索过滤
      if (search) {
        const keyword = search.toLowerCase()
        items = items.filter(m => (m.meeting_name || '').toLowerCase().includes(keyword))
      }
      availableMeetings.value = items
      meetingTotal.value = data.total
    } catch (error: any) {
      availableMeetings.value = []
      meetingTotal.value = 0
      console.error('[ChatStore] 加载会议列表失败:', error)
    } finally {
      meetingsLoading.value = false
    }
  }

  /** 加载可用知识库列表 */
  async function loadAvailableKnowledge(page = 1, search = ''): Promise<void> {
    knowledgeLoading.value = true
    knowledgePage.value = page
    knowledgeSearch.value = search
    try {
      const data = await knowledgeApi.list(page, 5, search)
      availableKnowledge.value = data.items
      knowledgeTotal.value = data.total
    } catch (error: any) {
      availableKnowledge.value = []
      knowledgeTotal.value = 0
      console.error('[ChatStore] 加载知识库列表失败:', error)
    } finally {
      knowledgeLoading.value = false
    }
  }

  /** 加载所有可用选项（新建会话弹窗打开时调用） */
  async function loadAllOptions(): Promise<void> {
    await Promise.all([
      loadAvailableMeetings(),
      loadAvailableKnowledge(),
    ])
  }

  // ===== Actions: 选择管理 =====

  /** 切换会议选择（超过上限时拒绝并返回 false） */
  function toggleMeeting(taskId: string): boolean {
    const idx = selectedMeetingIds.value.indexOf(taskId)
    if (idx === -1) {
      if (selectedMeetingIds.value.length >= MAX_CONTEXT_MEETINGS) return false
      selectedMeetingIds.value.push(taskId)
    } else {
      selectedMeetingIds.value.splice(idx, 1)
    }
    return true
  }

  /** 切换知识库选择（超过上限时拒绝并返回 false） */
  function toggleKnowledge(kbId: string): boolean {
    const idx = selectedKnowledgeIds.value.indexOf(kbId)
    if (idx === -1) {
      if (selectedKnowledgeIds.value.length >= MAX_CONTEXT_KNOWLEDGE) return false
      selectedKnowledgeIds.value.push(kbId)
    } else {
      selectedKnowledgeIds.value.splice(idx, 1)
    }
    return true
  }

  /** 从会话信息恢复已选项 */
  function restoreSelectionFromSession(session: ChatSession): void {
    selectedMeetingIds.value = [...(session.meeting_ids || [])].slice(0, MAX_CONTEXT_MEETINGS)
    selectedKnowledgeIds.value = [...(session.knowledge_ids || [])].slice(0, MAX_CONTEXT_KNOWLEDGE)
  }

  /** 清除选择 */
  function clearSelection(): void {
    selectedMeetingIds.value = []
    selectedKnowledgeIds.value = []
  }

  // ===== Actions: 会话 CRUD =====

  /**
   * 创建本地会话（首次发消息时由后端 SSE 落库）
   * @param scope 会话场景（对话页固定 global）
   */
  function createLocalSession(
    sessionId: string,
    meetingIds: string[] = [],
    knowledgeIds: string[] = [],
    options: { scope?: ChatScope; meetingId?: string | null; enableThinking?: boolean } = {},
  ): void {
    const newSession: ChatSession = {
      session_id: sessionId,
      session_name: null,
      scope: options.scope || 'global',
      meeting_id: options.meetingId ?? null,
      is_default: false,
      enable_thinking: options.enableThinking ?? false,
      meeting_ids: [...meetingIds],
      knowledge_ids: [...knowledgeIds],
      user_id: 0,
      create_time: null,
      update_time: null,
    }
    currentSession.value = newSession
    messages.value = []
    sessionList.value.unshift(newSession)
  }

  /** 更新会话名称 */
  function updateSessionName(sessionId: string, name: string): void {
    const session = sessionList.value.find(s => s.session_id === sessionId)
    if (session) {
      session.session_name = name
    }
    if (currentSession.value?.session_id === sessionId) {
      currentSession.value.session_name = name
    }
  }

  /**
   * 同步修改到后端（meeting_ids / knowledge_ids / enable_thinking）
   * 本地会话尚未落库时仅更新本地状态。
   */
  async function syncSessionContext(
    sessionId: string,
    meetingIds: string[],
    knowledgeIds: string[],
    enableThinking?: boolean,
  ): Promise<void> {
    const applyLocal = () => {
      const session = sessionList.value.find(s => s.session_id === sessionId)
      if (session) {
        session.meeting_ids = meetingIds
        session.knowledge_ids = knowledgeIds
        if (enableThinking !== undefined) session.enable_thinking = enableThinking
      }
      if (currentSession.value?.session_id === sessionId) {
        currentSession.value.meeting_ids = meetingIds
        currentSession.value.knowledge_ids = knowledgeIds
        if (enableThinking !== undefined) currentSession.value.enable_thinking = enableThinking
      }
    }
    const isPersisted = !!currentSession.value?.update_time
      || sessionList.value.some(s => s.session_id === sessionId && !!s.update_time)
    if (!isPersisted) {
      applyLocal()
      return
    }
    await chatApi.updateSession({
      session_id: sessionId,
      meeting_ids: meetingIds,
      knowledge_ids: knowledgeIds,
      enable_thinking: enableThinking,
    })
    applyLocal()
  }

  /** 更新会话思考开关（持久化到后端，若会话已存在） */
  async function updateEnableThinking(sessionId: string, enable: boolean): Promise<void> {
    const isPersisted = !!currentSession.value?.update_time
      || sessionList.value.some(s => s.session_id === sessionId && !!s.update_time)
    if (isPersisted) {
      await chatApi.updateSession({ session_id: sessionId, enable_thinking: enable })
    }
    const session = sessionList.value.find(s => s.session_id === sessionId)
    if (session) session.enable_thinking = enable
    if (currentSession.value?.session_id === sessionId) {
      currentSession.value.enable_thinking = enable
    }
  }

  // ===== Actions: 消息管理 =====

  /** 添加用户消息 */
  function addUserMessage(content: string): void {
    messages.value.push({
      role: 'user',
      content,
      timestamp: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
    })
  }

  /** 添加 AI 消息（流式开始） */
  function startAiMessage(): void {
    isStreaming.value = true
    messages.value.push({
      role: 'assistant',
      content: '',
      timestamp: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      streaming: true,
      sources: [],
    })
  }

  /** 追加流式文本 */
  function appendAiText(text: string): void {
    const lastMsg = messages.value[messages.value.length - 1]
    if (lastMsg && lastMsg.role === 'assistant') {
      lastMsg.content += text
    }
  }

  /** 完成流式输出（可附带 sources 引用来源） */
  function finishAiMessage(sources?: ChatSource[]): void {
    isStreaming.value = false
    const lastMsg = messages.value[messages.value.length - 1]
    if (lastMsg && lastMsg.role === 'assistant') {
      lastMsg.streaming = false
      if (sources && sources.length > 0) {
        lastMsg.sources = sources
      }
    }
  }

  /** 为指定会话设置/更新来源（用于 SSE done 事件晚于消息收尾的场景） */
  function setMessageSources(sources: ChatSource[]): void {
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const msg = messages.value[i]
      if (msg.role === 'assistant') {
        msg.sources = sources
        return
      }
    }
  }

  /** 加载历史消息（映射 sources） */
  async function loadHistory(sessionId: string): Promise<void> {
    const data = await chatApi.getChatList(sessionId, 1, 100)
    messages.value = data.items.map((item: ChatMessageItem) => ({
      chat_id: item.chat_id,
      role: item.role,
      content: item.content,
      timestamp: item.create_time || new Date().toLocaleTimeString('zh-CN', { hour12: false }),
      sources: item.sources || [],
    }))
  }

  /** 清空当前消息 */
  function clearMessages(): void {
    messages.value = []
    isStreaming.value = false
  }

  /**
   * 重置全部对话状态（退出登录 / 切换账号时调用）。
   * 避免上一个账号的当前会话、已选会议/知识库被带到新账号，触发越权访问提示。
   */
  function resetAll(): void {
    sessionList.value = []
    sessionTotal.value = 0
    sessionPage.value = 1
    sessionSearch.value = ''
    sessionScopeFilter.value = null
    sessionMeetingIdFilter.value = null
    currentSession.value = null
    messages.value = []
    isStreaming.value = false
    availableMeetings.value = []
    availableKnowledge.value = []
    meetingPage.value = 1
    knowledgePage.value = 1
    meetingTotal.value = 0
    knowledgeTotal.value = 0
    meetingSearch.value = ''
    knowledgeSearch.value = ''
    selectedMeetingIds.value = []
    selectedKnowledgeIds.value = []
  }

  return {
    // State
    sessionList,
    sessionTotal,
    sessionPage,
    sessionPageSize,
    sessionLoading,
    sessionSearch,
    sessionScopeFilter,
    sessionMeetingIdFilter,
    currentSession,
    messages,
    isStreaming,
    availableMeetings,
    availableKnowledge,
    meetingPage,
    knowledgePage,
    meetingTotal,
    knowledgeTotal,
    meetingSearch,
    knowledgeSearch,
    meetingsLoading,
    knowledgeLoading,
    selectedMeetingIds,
    selectedKnowledgeIds,

    // Computed
    currentSessionId,
    hasSelection,

    // Actions
    loadSessions,
    searchSessions,
    setCurrentSession,
    deleteSession,
    loadAvailableMeetings,
    loadAvailableKnowledge,
    loadAllOptions,
    toggleMeeting,
    toggleKnowledge,
    restoreSelectionFromSession,
    clearSelection,
    createLocalSession,
    updateSessionName,
    syncSessionContext,
    updateEnableThinking,
    addUserMessage,
    startAiMessage,
    appendAiText,
    finishAiMessage,
    setMessageSources,
    loadHistory,
    clearMessages,
    resetAll,
  }
})
