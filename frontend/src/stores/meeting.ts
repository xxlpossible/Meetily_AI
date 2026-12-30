// ============================================================
// Meeting Store — 会议状态管理
// 管理当前会议信息 / 参与者列表 / 转写记录
// ============================================================

import { defineStore } from 'pinia'
import { ref, reactive, watch } from 'vue'
import { meetingApi } from '@/api'
import type { MeetingItem, Participant } from '@/api/types'
import { useAuthStore } from './auth'

/** 左侧栏最近会议快捷入口 */
export interface RecentMeeting {
  id: string
  name: string
}

const RECENT_MEETINGS_STORAGE_KEY = 'recent_meetings'
const RECENT_MEETINGS_LIMIT = 13

/** 当前登录用户 ID（从 JWT 解析；用于按用户隔离最近会议记录） */
function resolveCurrentUserId(): string {
  try {
    const auth = useAuthStore()
    if (auth.userId != null) return String(auth.userId)
    const token = auth.accessToken || localStorage.getItem('access_token')
    if (token) {
      const payload = JSON.parse(atob(token.split('.')[1]))
      if (payload?.user_id != null) return String(payload.user_id)
    }
  } catch {
    // 解析失败按匿名处理
  }
  return 'anonymous'
}

function scopedStorageKey(ownerId: string): string {
  return ownerId ? `${RECENT_MEETINGS_STORAGE_KEY}:${ownerId}` : RECENT_MEETINGS_STORAGE_KEY
}

function loadRecentMeetings(ownerId: string): RecentMeeting[] {
  try {
    // 仅读取当前用户作用域的键：旧版本全局键（未关联用户）不再读取，避免串号
    const key = scopedStorageKey(ownerId)
    if (ownerId && ownerId !== 'anonymous') {
      localStorage.removeItem(RECENT_MEETINGS_STORAGE_KEY)
    }
    const raw = localStorage.getItem(key)
    if (!raw) return []
    const list = JSON.parse(raw)
    if (!Array.isArray(list)) return []
    return list
      .filter((item) => item && typeof item.id === 'string' && typeof item.name === 'string')
      .slice(0, RECENT_MEETINGS_LIMIT)
  } catch {
    return []
  }
}

export const useMeetingStore = defineStore('meeting', () => {
  // ---- State ----
  const meetings = ref<MeetingItem[]>([])
  const currentMeetingId = ref<string | null>(null)
  const currentMeetingName = ref<string>('')
  const isHost = ref(false)
  const participants = reactive<Map<number, Participant>>(new Map())
  const speakingSpeakers = reactive<Set<number>>(new Set())
  // 最近会议记录归属的当前用户（按用户隔离存储，避免不同账号互相看到对方的最近会议）
  const recentOwnerId = ref<string>(resolveCurrentUserId())
  // 最近打开/创建/加入的会议（最新在前），用于左侧栏快捷入口
  const recentMeetings = ref<RecentMeeting[]>(loadRecentMeetings(recentOwnerId.value))

  watch(
    recentMeetings,
    (list) => {
      try {
        localStorage.setItem(scopedStorageKey(recentOwnerId.value), JSON.stringify(list))
      } catch {
        // 存储不可用时忽略持久化失败
      }
    },
    { deep: true }
  )

  /**
   * 重新按当前登录用户加载最近会议（登录 / 切换账号后调用）。
   * 若用户发生变化，先丢弃上一个用户的记录，再加载新用户的记录。
   */
  function syncRecentMeetingsOwner(): void {
    const ownerId = resolveCurrentUserId()
    if (ownerId === recentOwnerId.value) return
    recentOwnerId.value = ownerId
    recentMeetings.value = loadRecentMeetings(ownerId)
  }

  // ---- Actions ----

  /**
   * 记录最近访问的会议：
   * - 新会议：插入到列表首位（并限制条数）
   * - 已在列表中：仅同步名称，保持原有位置（点击最近会议列表项不置顶）
   */
  function recordRecentMeeting(meetingId: string, name?: string | null): void {
    if (!meetingId) return
    // 写入前先确保归属当前登录用户（防止旧用户记录被带到新用户）
    const ownerId = resolveCurrentUserId()
    if (ownerId !== recentOwnerId.value) {
      recentOwnerId.value = ownerId
      recentMeetings.value = loadRecentMeetings(ownerId)
    }
    const existing = recentMeetings.value.find((m) => m.id === meetingId)
    const nextName = (name || existing?.name || '未命名会议').trim() || '未命名会议'
    if (existing) {
      if (existing.name !== nextName) existing.name = nextName
      return
    }
    recentMeetings.value = [{ id: meetingId, name: nextName }, ...recentMeetings.value].slice(0, RECENT_MEETINGS_LIMIT)
  }

  /** 同步重命名后的会议名称 */
  function renameRecentMeeting(meetingId: string, name: string): void {
    const target = recentMeetings.value.find((m) => m.id === meetingId)
    if (target) target.name = name
  }

  /** 移除最近会议（会议被删除时调用） */
  function removeRecentMeeting(meetingId: string): void {
    recentMeetings.value = recentMeetings.value.filter((m) => m.id !== meetingId)
  }

  /** 清空最近会议（仅当前用户作用域；旧版本全局键一并清理） */
  function clearRecentMeetings(): void {
    recentMeetings.value = []
    try {
      localStorage.removeItem(scopedStorageKey(recentOwnerId.value))
      localStorage.removeItem(RECENT_MEETINGS_STORAGE_KEY)
    } catch {
      // 存储不可用时忽略
    }
  }

  /** 加载会议列表 */
  async function loadMeetings(): Promise<void> {
    const data = await meetingApi.list()
    meetings.value = data.data
  }

  /** 创建会议 */
  async function createMeeting(name?: string): Promise<string> {
    const data = await meetingApi.create(name)
    currentMeetingId.value = data.meeting_id
    currentMeetingName.value = data.meeting_name
    isHost.value = true
    recordRecentMeeting(data.meeting_id, data.meeting_name)
    return data.meeting_id
  }

  /** 加入会议 */
  async function joinMeeting(meetingId: string): Promise<void> {
    const data = await meetingApi.join(meetingId)
    currentMeetingId.value = data.meeting_id
    currentMeetingName.value = data.meeting_name
    isHost.value = data.is_host
    recordRecentMeeting(data.meeting_id, data.meeting_name)
    // 初始化参与者列表
    participants.clear()
    data.participants.forEach((p) => {
      participants.set(p.id, p)
    })
  }

  /** 设置当前会议（从路由进入时） */
  function setCurrentMeeting(meetingId: string, name: string, host: boolean): void {
    currentMeetingId.value = meetingId
    currentMeetingName.value = name
    isHost.value = host
    recordRecentMeeting(meetingId, name)
  }

  /** 添加参与者 */
  function addParticipant(p: Participant): void {
    participants.set(p.id, p)
  }

  /** 移除参与者 */
  function removeParticipant(userId: number): void {
    participants.delete(userId)
  }

  /** 设置说话状态 */
  function setSpeaking(speakerId: number, speaking: boolean): void {
    if (speaking) {
      speakingSpeakers.add(speakerId)
    } else {
      speakingSpeakers.delete(speakerId)
    }
  }

  /** 重置会议状态 */
  function reset(): void {
    currentMeetingId.value = null
    currentMeetingName.value = ''
    isHost.value = false
    participants.clear()
    speakingSpeakers.clear()
  }

  return {
    meetings,
    currentMeetingId,
    currentMeetingName,
    isHost,
    participants,
    speakingSpeakers,
    recentMeetings,
    loadMeetings,
    createMeeting,
    joinMeeting,
    setCurrentMeeting,
    recordRecentMeeting,
    renameRecentMeeting,
    removeRecentMeeting,
    clearRecentMeetings,
    syncRecentMeetingsOwner,
    addParticipant,
    removeParticipant,
    setSpeaking,
    reset,
  }
})
