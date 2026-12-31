<script setup lang="ts">
// ============================================================
// DashboardView — 首页
// 布局：入口区（开始会议/上传文件/加入会议）→ 会议列表（标题+搜索）
//      → 会议卡片列表（每页10条，支持多选/重命名/删除/下载）→ 总数与分页
// ============================================================
import { ref, reactive, computed, nextTick, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import MinutesTemplatePicker from '@/components/MinutesTemplatePicker.vue'
import { meetingApi } from '@/api'
import { useMeetingStore } from '@/stores'
import type { MeetingItem, MeetingStatusItem, MinutesTemplate } from '@/api/types'
import { MeetingStatus } from '@/api/types'
import {
  DEFAULT_MINUTES_TEMPLATE,
} from '@/config/minutesTemplates'
import { minutesToMarkdown } from '@/utils/minutesMarkdown'
import mascotUrl from '@/assets/mascot.png'

const router = useRouter()
const meetingStore = useMeetingStore()

// ---- 列表状态 ----
const loading = ref(false)
const isFetching = ref(false)
const meetingList = ref<MeetingItem[]>([])
const meetingStatusMap = reactive<Map<string, MeetingStatusItem>>(new Map())
const currentPage = ref(1)
const pageSize = 6
const totalCount = ref(0)
const searchKeyword = ref('')
const searchInput = ref('')
const searchExpanded = ref(false)
const searchInputRef = ref<HTMLInputElement | null>(null)

// ---- 筛选状态 ----
type FilterType = 'all' | 'realtime' | 'upload'
type FilterStatus = 'all' | 'finish' | 'analyzing' | 'error'
const filterType = ref<FilterType>('all')
const filterStatus = ref<FilterStatus>('all')
const filterOpen = ref(false)
const statusCodeMap: Record<Exclude<FilterStatus, 'all'>, number> = {
  finish: MeetingStatus.FINISH,
  analyzing: MeetingStatus.END_AND_ANALYZE,
  error: MeetingStatus.ERROR,
}
const hasActiveFilter = computed(
  () => filterType.value !== 'all' || filterStatus.value !== 'all'
)
const activeFilterCount = computed(
  () => (filterType.value !== 'all' ? 1 : 0) + (filterStatus.value !== 'all' ? 1 : 0)
)

// ---- 多选状态 ----
const selectedIds = ref<string[]>([])
// 多选模式开关：任一 checkbox 被选中即进入，只有点击「取消」才退出
const selectionActive = ref(false)
const selectionMode = computed(() => selectionActive.value)
const allCurrentSelected = computed(
  () => meetingList.value.length > 0 && meetingList.value.every((m) => selectedIds.value.includes(m.id))
)

// ---- 卡片菜单 ----
const openMenuId = ref<string | null>(null)
const menuPos = ref({ top: 0, left: 0 })

// ---- 弹窗状态 ----
const joinDialogVisible = ref(false)
const joinMeetingNumber = ref('')
const joinLoading = ref(false)

const createDialogVisible = ref(false)
const createTemplate = ref<MinutesTemplate>(DEFAULT_MINUTES_TEMPLATE)
const createLoading = ref(false)

// 上传音频：选文件后先弹出模板选择弹窗，确认后再上传（会议名沿用文件名，可会后重命名）
const uploadDialogVisible = ref(false)
const uploadPendingFile = ref<File | null>(null)
const uploadTemplate = ref<MinutesTemplate>(DEFAULT_MINUTES_TEMPLATE)
const uploadLoading = ref(false)

const renameDialogVisible = ref(false)
const renameTarget = ref<MeetingItem | null>(null)
const renameValue = ref('')
const renameLoading = ref(false)

const deleteDialogVisible = ref(false)
const deleteTargets = ref<MeetingItem[]>([])
const deleting = ref(false)

// ---- 轮询 ----
const POLL_INTERVAL = 10000
let pollTimer: ReturnType<typeof setInterval> | null = null

// ---- 计算属性 ----
const hasCurrentPageProcessing = computed(() =>
  meetingList.value.some((m) => {
    const s = resolveStatus(m)
    return s === MeetingStatus.ACTIVE || s === MeetingStatus.END_AND_ANALYZE
  })
)

function resolveStatus(m: MeetingItem): number {
  const latest = meetingStatusMap.get(m.id)
  if (latest !== undefined && latest !== null) return latest.status
  return m.status
}

function getStatusType(m: MeetingItem): 'active' | 'analyzing' | 'finish' | 'error' {
  const s = resolveStatus(m)
  if (s === MeetingStatus.FINISH) return 'finish'
  if (s === MeetingStatus.ERROR) return 'error'
  if (s === MeetingStatus.END_AND_ANALYZE) return 'analyzing'
  return 'active'
}

function getStatusLabel(m: MeetingItem): string {
  switch (getStatusType(m)) {
    case 'finish': return '已完成'
    case 'error': return '解析异常'
    case 'analyzing': return '解析中'
    default: return '进行中'
  }
}

function getSourceType(m: MeetingItem): 'realtime' | 'upload' {
  return m.source === 'upload' ? 'upload' : 'realtime'
}

// ---- 格式化 ----
function formatDuration(seconds?: number | null): string {
  if (seconds === null || seconds === undefined) return '--:--'
  const total = Math.max(0, Math.floor(seconds))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const pad = (n: number) => String(n).padStart(2, '0')
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}

function formatDate(time: string | null): string {
  if (!time) return '--'
  return time.length > 16 ? time.slice(0, 16) : time
}

// ---- 数据加载 ----
async function loadData() {
  if (meetingList.value.length === 0) {
    loading.value = true
  } else {
    isFetching.value = true
  }
  try {
    const listData = await meetingApi.list(
      currentPage.value,
      pageSize,
      searchKeyword.value || undefined,
      filterStatus.value === 'all' ? undefined : statusCodeMap[filterStatus.value],
      filterType.value === 'all' ? undefined : filterType.value
    )
    meetingList.value = listData.data
    totalCount.value = listData.total

    const ids = new Set(listData.data.map((m) => m.id))
    selectedIds.value = selectedIds.value.filter((id) => ids.has(id))

    const meetingIds = listData.data
      .filter((m) => {
        const s = resolveStatus(m)
        return s === MeetingStatus.ACTIVE || s === MeetingStatus.END_AND_ANALYZE
      })
      .map((m) => m.id)
    if (meetingIds.length > 0) {
      await refreshStatuses(meetingIds)
    }
  } catch (e: any) {
    ElMessage.error(e.message || '加载失败，请稍后重试')
  } finally {
    loading.value = false
    isFetching.value = false
    togglePolling()
  }
}

async function refreshStatuses(ids?: string[]) {
  const meetingIds = ids || meetingList.value
    .filter((m) => {
      const s = resolveStatus(m)
      return s === MeetingStatus.ACTIVE || s === MeetingStatus.END_AND_ANALYZE
    })
    .map((m) => m.id)
  if (meetingIds.length === 0) return
  try {
    const statusList = await meetingApi.getStatus(meetingIds)
    statusList.forEach((s) => meetingStatusMap.set(s.meeting_id, s))
  } catch {
    // 状态轮询失败不打断页面
  }
}

function togglePolling() {
  if (hasCurrentPageProcessing.value && !pollTimer) {
    pollTimer = setInterval(async () => {
      if (hasCurrentPageProcessing.value) {
        await refreshStatuses()
      } else {
        stopPolling()
      }
    }, POLL_INTERVAL)
  } else if (!hasCurrentPageProcessing.value && pollTimer) {
    stopPolling()
  }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

// ---- 搜索 ----
function handleSearch() {
  searchKeyword.value = searchInput.value.trim()
  currentPage.value = 1
  selectedIds.value = []
  selectionActive.value = false
  openMenuId.value = null
  loadData()
}

function toggleSearch() {
  if (!searchExpanded.value) {
    searchExpanded.value = true
    nextTick(() => searchInputRef.value?.focus())
    return
  }
  if (searchInput.value.trim() || searchKeyword.value) {
    handleSearch()
    return
  }
  searchExpanded.value = false
}

function closeSearch() {
  if (!searchInput.value.trim()) searchExpanded.value = false
}

function clearSearch() {
  searchInput.value = ''
  if (searchKeyword.value) handleSearch()
  searchExpanded.value = false
}

function handlePageChange() {
  selectedIds.value = []
  selectionActive.value = false
  openMenuId.value = null
  loadData()
}

// ---- 卡片点击 ----
function handleCardClick(m: MeetingItem) {
  if (selectionMode.value) {
    toggleSelect(m.id)
    return
  }
  const type = getStatusType(m)
  if (type === 'active') {
    meetingStore.recordRecentMeeting(m.id, m.meeting_name)
    router.push(`/meeting/room/${m.id}`)
    return
  }
  if (type === 'analyzing') {
    ElMessage.warning('会议正在解析中，请稍后再试')
    return
  }
  if (type === 'error') {
    ElMessage.error('会议解析出错，无法查看详情')
    return
  }
  meetingStore.recordRecentMeeting(m.id, m.meeting_name)
  router.push(`/meeting/detail/${m.id}`)
}

// ---- 多选 ----
function toggleSelect(id: string) {
  const idx = selectedIds.value.indexOf(id)
  if (idx === -1) {
    selectedIds.value.push(id)
  } else {
    selectedIds.value.splice(idx, 1)
  }
  if (selectedIds.value.length > 0) selectionActive.value = true
  openMenuId.value = null
}

function toggleSelectAll() {
  if (allCurrentSelected.value) {
    selectedIds.value = []
  } else {
    selectedIds.value = meetingList.value.map((m) => m.id)
  }
  if (selectedIds.value.length > 0) selectionActive.value = true
}

function cancelSelection() {
  selectedIds.value = []
  selectionActive.value = false
  openMenuId.value = null
}

// ---- 卡片三点菜单 ----
function toggleMenu(id: string, event: MouseEvent) {
  event.stopPropagation()
  if (selectionMode.value) return
  if (openMenuId.value === id) {
    openMenuId.value = null
    return
  }
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const menuWidth = 132
  const menuHeight = 100
  let top = rect.bottom + 6
  let left = rect.right - menuWidth
  if (top + menuHeight > window.innerHeight - 12) top = rect.top - menuHeight - 6
  if (left < 12) left = 12
  if (left + menuWidth > window.innerWidth - 12) left = window.innerWidth - menuWidth - 12
  menuPos.value = { top: Math.max(12, top), left }
  openMenuId.value = id
}

function closeMenu() {
  openMenuId.value = null
  filterOpen.value = false
}

// ---- 筛选 ----
function toggleFilterPanel() {
  filterOpen.value = !filterOpen.value
  if (filterOpen.value) openMenuId.value = null
}

function selectFilterType(value: FilterType) {
  if (filterType.value === value) return
  filterType.value = value
  applyFilter()
}

function selectFilterStatus(value: FilterStatus) {
  if (filterStatus.value === value) return
  filterStatus.value = value
  applyFilter()
}

function applyFilter() {
  currentPage.value = 1
  selectedIds.value = []
  selectionActive.value = false
  openMenuId.value = null
  loadData()
}

function resetFilters() {
  if (!hasActiveFilter.value) return
  filterType.value = 'all'
  filterStatus.value = 'all'
  applyFilter()
}

// ---- 重命名 ----
function openRenameDialog(m: MeetingItem) {
  openMenuId.value = null
  renameTarget.value = m
  renameValue.value = m.meeting_name || ''
  renameDialogVisible.value = true
}

async function confirmRename() {
  const name = renameValue.value.trim()
  if (!renameTarget.value) return
  if (!name) {
    ElMessage.warning('会议名称不能为空')
    return
  }
  renameLoading.value = true
  try {
    await meetingApi.renameMeeting(renameTarget.value.id, name)
    ElMessage.success('重命名成功')
    renameDialogVisible.value = false
    const target = meetingList.value.find((m) => m.id === renameTarget.value!.id)
    if (target) target.meeting_name = name
    meetingStore.renameRecentMeeting(renameTarget.value.id, name)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '重命名失败')
  } finally {
    renameLoading.value = false
  }
}

// ---- 删除 ----
function openDeleteDialog(m: MeetingItem) {
  openMenuId.value = null
  deleteTargets.value = [m]
  deleteDialogVisible.value = true
}

function openBatchDeleteDialog() {
  deleteTargets.value = meetingList.value.filter((m) => selectedIds.value.includes(m.id))
  if (deleteTargets.value.length === 0) return
  deleteDialogVisible.value = true
}

async function confirmDelete() {
  if (deleteTargets.value.length === 0) return
  deleting.value = true
  const targets = [...deleteTargets.value]
  let success = 0
  let lastError = ''
  for (const m of targets) {
    try {
      await meetingApi.deleteMeeting(m.id)
      meetingStore.removeRecentMeeting(m.id)
      success++
    } catch (e: any) {
      lastError = e?.response?.data?.detail || e.message || '删除失败'
    }
  }
  deleting.value = false
  deleteDialogVisible.value = false
  deleteTargets.value = []
  if (success > 0) {
    ElMessage.success(targets.length > 1 ? `已删除 ${success} 个会议` : '会议已删除')
    selectedIds.value = []
    selectionActive.value = false
    if (meetingList.value.length === success && currentPage.value > 1) {
      currentPage.value -= 1
    }
    loadData()
  } else {
    ElMessage.error(lastError || '删除失败')
  }
}

// ---- 下载 ----
function triggerDownload(href: string, filename?: string) {
  const a = document.createElement('a')
  a.href = href
  if (filename) a.download = filename
  a.style.display = 'none'
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
}

function safeFileName(name: string) {
  return (name || '会议').replace(/[\\/:*?"<>|]/g, '_')
}

async function downloadMeeting(m: MeetingItem) {
  const baseName = safeFileName(m.meeting_name)
  const result = await meetingApi.getResult(m.id)
  if (result.file_url) {
    triggerDownload(result.file_url, `${baseName}.mp3`)
    return
  }
  const parts: string[] = [`# ${m.meeting_name || '会议记录'}`, `开始时间：${formatDate(m.create_time)}`]
  const minutes = result.minutes
  if (minutes && minutes.status === 'complete' && minutes.content) {
    parts.push(minutesToMarkdown(minutes.template, minutes.content))
  } else if (result.sentences_with_time?.length) {
    parts.push('## 完整转写', ...result.sentences_with_time)
  } else if (result.segments?.length) {
    parts.push(
      '## 完整转写',
      ...result.segments.map((seg) => {
        const start = formatDuration((seg.start_ms ?? 0) / 1000)
        return `[ ${start} ] ${seg.speaker_name || '未知发言人'} : ${seg.text}`
      }),
    )
  } else if (minutes?.error_message) {
    parts.push(`纪要生成失败：${minutes.error_message}`)
  }
  const blob = new Blob([parts.join('\n\n')], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  triggerDownload(url, `${baseName}.txt`)
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function handleBatchDownload() {
  const targets = meetingList.value.filter((m) => selectedIds.value.includes(m.id))
  if (targets.length === 0) return
  let ok = 0
  for (const m of targets) {
    try {
      await downloadMeeting(m)
      ok++
    } catch {
      // 单个失败继续下载其余
    }
  }
  if (ok > 0) ElMessage.success(`已开始下载 ${ok} 个会议`)
}

// ---- 入口操作 ----
function handleCreateMeeting() {
  createTemplate.value = DEFAULT_MINUTES_TEMPLATE
  createDialogVisible.value = true
}

async function handleCreateConfirm() {
  try {
    createLoading.value = true
    // 会议名称由后端按默认格式生成：{创建人}_{创建日期}_{随机四位字符}
    const data = await meetingApi.create(undefined, createTemplate.value)
    createDialogVisible.value = false
    ElMessage.success('会议已创建')
    meetingStore.recordRecentMeeting(data.meeting_id, data.meeting_name)
    router.push(`/meeting/room/${data.meeting_id}`)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '创建会议失败')
  } finally {
    createLoading.value = false
  }
}

function openJoinDialog() {
  joinMeetingNumber.value = ''
  joinDialogVisible.value = true
}

function handleJoinNumberInput(e: Event) {
  const input = e.target as HTMLInputElement
  const digits = input.value.replace(/\D/g, '').slice(0, 9)
  joinMeetingNumber.value = digits
  if (input.value !== digits) input.value = digits
}

async function handleJoinMeeting() {
  const number = joinMeetingNumber.value.trim()
  if (!/^\d{9}$/.test(number)) {
    ElMessage.warning('请输入 9 位数字会议号')
    return
  }
  if (joinLoading.value) return
  joinLoading.value = true
  try {
    const data = await meetingApi.joinByNumber(number)
    joinDialogVisible.value = false
    joinMeetingNumber.value = ''
    meetingStore.recordRecentMeeting(data.meeting_id, data.meeting_name)
    router.push(`/meeting/room/${data.meeting_id}`)
  } catch (e: any) {
    if (!e?.response?.data?.detail) {
      ElMessage.error(e?.message || '加入会议失败')
    }
  } finally {
    joinLoading.value = false
  }
}

/** el-upload before-upload：不立即上传，先打开模板选择弹窗 */
function handleUploadAudio(uploadFile: File) {
  uploadPendingFile.value = uploadFile
  uploadTemplate.value = DEFAULT_MINUTES_TEMPLATE
  uploadDialogVisible.value = true
  return false
}

function cancelUploadDialog() {
  if (uploadLoading.value) return
  uploadDialogVisible.value = false
  uploadPendingFile.value = null
}

async function confirmUploadAudio() {
  const file = uploadPendingFile.value
  if (!file) return
  try {
    uploadLoading.value = true
    // 会议名称沿用上传文件名（可会后重命名）
    const meetingName = file.name
    await meetingApi.uploadFile(file, meetingName, uploadTemplate.value)
    uploadDialogVisible.value = false
    uploadPendingFile.value = null
    ElMessage.success('文件已上传，正在解析中...')
    currentPage.value = 1
    await loadData()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e.message || '上传失败')
  } finally {
    uploadLoading.value = false
  }
}

onMounted(() => {
  loadData()
  document.addEventListener('click', closeMenu)
})

onUnmounted(() => {
  stopPolling()
  document.removeEventListener('click', closeMenu)
})
</script>

<template>
  <DefaultLayout>
    <div class="home-page" @click="closeMenu">
      <!-- ========== 欢迎区：动漫形象 + 大小标题 ========== -->
      <section class="hero">
        <div class="hero-mascot">
          <span class="hero-mascot-glow" aria-hidden="true"></span>
          <img :src="mascotUrl" alt="言有迹助手" class="hero-mascot-img" />
        </div>
        <div class="hero-text">
          <p class="hero-eyebrow">HELLO, 欢迎回来</p>
          <h1 class="hero-title">
            言有迹
            <span class="hero-title-accent">让每一次交流都有迹可循</span>
          </h1>
          <p class="hero-subtitle">
            实时记录会议、智能整理纪要、一键沉淀知识库，让沟通留痕，让灵感回响。
          </p>
        </div>
        <span class="hero-deco hero-deco-1" aria-hidden="true"></span>
        <span class="hero-deco hero-deco-2" aria-hidden="true"></span>
      </section>

      <!-- ========== 第一块：会议入口 ========== -->
      <section class="entry-row">
        <button type="button" class="entry-card entry-dark" @click="handleCreateMeeting">
          <span class="entry-text">
            <span class="entry-title">开始会议</span>
            <span class="entry-desc">实时录音并生成纪要</span>
          </span>
          <span class="entry-art" aria-hidden="true">
            <span class="art-doc art-doc-back"></span>
            <span class="art-doc art-doc-front">
              <span class="art-lines">
                <i></i>
                <i class="short"></i>
              </span>
              <span class="art-mic">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
                  <rect x="9" y="2" width="6" height="11" rx="3" fill="currentColor" stroke="none" />
                  <path d="M6 11a6 6 0 0 0 12 0M12 17v4M9 21h6" stroke-linecap="round" />
                </svg>
              </span>
            </span>
          </span>
        </button>

        <button type="button" class="entry-card entry-light" @click="openJoinDialog">
          <span class="entry-text">
            <span class="entry-title">加入会议</span>
            <span class="entry-desc">通过会议号进入会议</span>
          </span>
          <span class="entry-art" aria-hidden="true">
            <span class="art-doc art-doc-join">
              <span class="art-card-badge">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" />
                  <path d="M10 17l5-5-5-5M15 12H3" />
                </svg>
              </span>
              <span class="art-lines">
                <i></i>
                <i class="short"></i>
              </span>
            </span>
          </span>
        </button>

        <el-upload
          class="entry-upload"
          :show-file-list="false"
          :before-upload="handleUploadAudio"
          accept=".mp3,.wav,.m4a,.ogg,.flac"
        >
          <button type="button" class="entry-card entry-light">
            <span class="entry-text">
              <span class="entry-title">上传文件</span>
              <span class="entry-desc">上传录音，AI 自动整理</span>
            </span>
            <span class="entry-art" aria-hidden="true">
              <span class="art-doc art-doc-upload">
                <span class="art-arrow">
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M12 4v11M7 10l5 5 5-5" />
                    <path d="M5 20h14" />
                  </svg>
                </span>
                <span class="art-lines">
                  <i></i>
                  <i class="short"></i>
                </span>
              </span>
            </span>
          </button>
        </el-upload>
      </section>

      <!-- ========== 第二块：会议列表标题 + 搜索 + 筛选 ========== -->
      <section class="list-head">
        <h2 class="list-title">会议列表</h2>
        <div class="list-head-actions">
          <div class="search-box" :class="{ expanded: searchExpanded }">
            <div class="search-input-wrap">
              <input
                ref="searchInputRef"
                v-model="searchInput"
                type="text"
                placeholder="搜索会议名称"
                tabindex="0"
                :aria-hidden="!searchExpanded"
                @keyup.enter="handleSearch"
                @blur="closeSearch"
              />
            </div>
            <button
              type="button"
              class="search-btn"
              aria-label="搜索会议名称"
              @mousedown.prevent
              @click="toggleSearch"
            >
              <svg v-if="!searchExpanded" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <circle cx="11" cy="11" r="7" />
                <path d="m20 20-3.2-3.2" />
              </svg>
              <svg v-else-if="searchInput.trim()" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" @click.stop="clearSearch">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
              <svg v-else width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                <circle cx="11" cy="11" r="7" />
                <path d="m20 20-3.2-3.2" />
              </svg>
            </button>
          </div>

          <!-- 筛选按钮 + 下拉面板 -->
          <div class="filter-wrap">
            <button
              type="button"
              class="filter-btn"
              :class="{ active: filterOpen, 'has-filter': hasActiveFilter }"
              aria-label="筛选会议"
              title="筛选"
              @click.stop="toggleFilterPanel"
            >
              <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                <path d="M3 5h18l-7 8.2V19l-4 2v-7.8L3 5z" />
              </svg>
              <span v-if="hasActiveFilter" class="filter-badge">{{ activeFilterCount }}</span>
            </button>

            <Transition name="filter-pop">
              <div v-if="filterOpen" class="filter-panel" @click.stop>
                <div class="filter-panel-head">
                  <span class="filter-panel-title">筛选</span>
                  <button
                    type="button"
                    class="filter-reset"
                    :disabled="!hasActiveFilter"
                    @click="resetFilters"
                  >
                    重置
                  </button>
                </div>

                <div class="filter-group">
                  <div class="filter-group-label">类型</div>
                  <div class="filter-options">
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterType === 'all' }"
                      @click="selectFilterType('all')"
                    >全部</button>
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterType === 'realtime' }"
                      @click="selectFilterType('realtime')"
                    >实时会议</button>
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterType === 'upload' }"
                      @click="selectFilterType('upload')"
                    >语音文件</button>
                  </div>
                </div>

                <div class="filter-group">
                  <div class="filter-group-label">解析状态</div>
                  <div class="filter-options">
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterStatus === 'all' }"
                      @click="selectFilterStatus('all')"
                    >全部</button>
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterStatus === 'finish' }"
                      @click="selectFilterStatus('finish')"
                    >完成</button>
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterStatus === 'analyzing' }"
                      @click="selectFilterStatus('analyzing')"
                    >解析中</button>
                    <button
                      type="button"
                      class="filter-option"
                      :class="{ selected: filterStatus === 'error' }"
                      @click="selectFilterStatus('error')"
                    >解析失败</button>
                  </div>
                </div>
              </div>
            </Transition>
          </div>
        </div>
      </section>

      <!-- ========== 第三块：会议列表 ========== -->
      <section class="meeting-list" :class="{ 'selection-mode': selectionMode }">
        <div v-if="isFetching" class="fetching-bar"></div>

        <div v-if="loading" class="skeleton-list">
          <div v-for="i in 4" :key="i" class="skeleton-card">
            <el-skeleton :rows="2" animated />
          </div>
        </div>

        <div v-else-if="meetingList.length === 0" class="empty-state">
          <div class="empty-icon">
            <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
              <rect x="3" y="5" width="18" height="16" rx="3" />
              <path d="M8 3v4M16 3v4M3 10h18" />
            </svg>
          </div>
          <h3>{{ searchKeyword ? '没有找到相关会议' : '暂无会议记录' }}</h3>
          <p>{{ searchKeyword ? '换个关键词试试' : '点击上方“开始会议”或“上传文件”开始' }}</p>
        </div>

        <div v-else class="card-list">
          <article
            v-for="item in meetingList"
            :key="item.id"
            class="meeting-card"
            :class="[`source-${getSourceType(item)}`, `status-${getStatusType(item)}`, { selected: selectedIds.includes(item.id) }]"
            @click="handleCardClick(item)"
          >
            <!-- 卡片背景装饰：按来源区分 -->
            <span class="card-bg" aria-hidden="true">
              <template v-if="getSourceType(item) === 'realtime'">
                <span class="card-bg-doc card-bg-doc--realtime">
                  <span class="card-bg-wave">
                    <i></i><i></i><i></i><i></i><i></i>
                  </span>
                </span>
              </template>
              <template v-else>
                <span class="card-bg-sheet card-bg-sheet--back"></span>
                <span class="card-bg-doc card-bg-doc--upload">
                  <span class="card-bg-fold"></span>
                  <span class="card-bg-file-tag">FILE</span>
                  <span class="card-bg-lines">
                    <b></b>
                    <b></b>
                    <b class="short"></b>
                  </span>
                </span>
              </template>
            </span>

            <div class="card-check" @click.stop="toggleSelect(item.id)">
              <span class="check-circle" :class="{ checked: selectedIds.includes(item.id) }">
                <svg v-if="selectedIds.includes(item.id)" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2">
                  <polyline points="20 6 9 17 4 12" />
                </svg>
              </span>
            </div>

            <div class="card-body">
              <div class="card-title-row">
                <span class="card-icon" :class="getSourceType(item) === 'realtime' ? 'icon-realtime' : 'icon-upload'">
                  <svg v-if="getSourceType(item) === 'realtime'" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <rect x="9" y="2.5" width="6" height="11" rx="3" />
                    <path d="M6 11a6 6 0 0 0 12 0M12 17v4M9 21h6" stroke-linecap="round" />
                  </svg>
                  <svg v-else width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9">
                    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                    <path d="M14 3v5h5" />
                  </svg>
                </span>
                <h3 class="card-title">{{ item.meeting_name || '未命名会议' }}</h3>
                <span v-if="getStatusType(item) !== 'finish'" class="status-text" :class="`text-${getStatusType(item)}`">
                  {{ getStatusLabel(item) }}
                </span>
              </div>
              <div class="card-meta">
                <span class="meta-item">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <circle cx="12" cy="12" r="9" />
                    <path d="M12 7v5l3 2" />
                  </svg>
                  {{ formatDuration(item.duration_seconds) }}
                </span>
                <span class="meta-sep"></span>
                <span class="meta-item">
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <rect x="3" y="5" width="18" height="16" rx="3" />
                    <path d="M8 3v4M16 3v4M3 10h18" />
                  </svg>
                  {{ formatDate(item.create_time) }}
                </span>
              </div>
            </div>

            <div class="card-menu-wrap" @click.stop>
              <button
                type="button"
                class="card-menu-btn"
                :disabled="selectionMode"
                title="更多操作"
                @click.stop="toggleMenu(item.id, $event)"
              >
                <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor">
                  <circle cx="5" cy="12" r="1.8" />
                  <circle cx="12" cy="12" r="1.8" />
                  <circle cx="19" cy="12" r="1.8" />
                </svg>
              </button>
              <Teleport to="body">
                <div
                  v-if="openMenuId === item.id"
                  class="card-menu"
                  :style="{ top: `${menuPos.top}px`, left: `${menuPos.left}px` }"
                  @click.stop
                >
                  <button type="button" class="card-menu-item" @click="openRenameDialog(item)">重命名</button>
                  <button type="button" class="card-menu-item danger" @click="openDeleteDialog(item)">删除</button>
                </div>
              </Teleport>
            </div>
          </article>
        </div>
      </section>

      <!-- ========== 第四块：分页（仅多页时展示，居右） ========== -->
      <section v-if="!loading && Math.ceil(totalCount / pageSize) > 1" class="list-footer">
        <el-pagination
          v-model:current-page="currentPage"
          :total="totalCount"
          :page-size="pageSize"
          layout="total, prev, pager, next"
          background
          @current-change="handlePageChange"
        />
      </section>

      <!-- ========== 底部多选操作区 ========== -->
      <Transition name="sel-bar">
        <div v-if="selectionMode" class="selection-bar" @click.stop>
          <div class="selection-info">已选：{{ selectedIds.length }} 个会议</div>
          <div class="selection-actions">
            <button type="button" class="sel-btn" @click="toggleSelectAll">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="3" y="3" width="18" height="18" rx="4" />
                <polyline points="8 12 11 15 16 9" />
              </svg>
              <span>{{ allCurrentSelected ? '取消全选' : '全选' }}</span>
            </button>
            <button type="button" class="sel-btn" @click="handleBatchDownload">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M12 4v11M7 11l5 5 5-5" />
                <path d="M4 19h16" />
              </svg>
              <span>下载</span>
            </button>
            <button type="button" class="sel-btn danger" @click="openBatchDeleteDialog">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v6M14 11v6" />
              </svg>
              <span>删除</span>
            </button>
            <button type="button" class="sel-btn" @click="cancelSelection">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
              <span>取消</span>
            </button>
          </div>
        </div>
      </Transition>
    </div>

    <!-- ========== 加入会议弹窗 ========== -->
    <div v-if="joinDialogVisible" class="modal-overlay" @click.self="joinDialogVisible = false">
      <div class="modal">
        <div class="modal-header">
          <div>
            <h2 class="modal-title">加入会议</h2>
            <p class="modal-subtitle">输入 9 位数字会议号加入已有会议</p>
          </div>
          <button class="modal-close" @click="joinDialogVisible = false">✕</button>
        </div>
        <div class="modal-body">
          <div class="form-group">
            <label class="form-label">会议号</label>
            <input
              :value="joinMeetingNumber"
              type="text"
              inputmode="numeric"
              maxlength="9"
              placeholder="请输入 9 位数字会议号"
              class="form-input"
              @input="handleJoinNumberInput($event)"
              @keyup.enter="handleJoinMeeting"
            />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" :disabled="joinLoading" @click="joinDialogVisible = false">取消</button>
          <button class="btn-primary" :disabled="joinLoading" @click="handleJoinMeeting">
            {{ joinLoading ? '加入中...' : '加入' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ========== 开始会议弹窗（选择模板） ========== -->
    <div v-if="createDialogVisible" class="modal-overlay" @click.self="createDialogVisible = false">
      <div class="modal template-modal">
        <div class="modal-header">
          <div class="template-modal-title">
            <h2 class="modal-title">选择模板</h2>
          </div>
          <div class="template-modal-actions">
            <button type="button" class="template-modal-icon-btn" title="关闭" aria-label="关闭" @click="createDialogVisible = false">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>
        </div>
        <div class="modal-body template-modal-body">
          <MinutesTemplatePicker v-model="createTemplate" />
        </div>
        <div class="modal-footer template-modal-footer">
          <button class="btn-primary" :disabled="createLoading" @click="handleCreateConfirm">
            {{ createLoading ? '创建中...' : '使用该模板' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ========== 上传音频弹窗（选文件后选择模板） ========== -->
    <div v-if="uploadDialogVisible" class="modal-overlay" @click.self="cancelUploadDialog">
      <div class="modal template-modal">
        <div class="modal-header">
          <div class="template-modal-title">
            <h2 class="modal-title">选择模板</h2>
          </div>
          <div class="template-modal-actions">
            <button
              type="button"
              class="template-modal-icon-btn"
              :disabled="uploadLoading"
              title="关闭"
              aria-label="关闭"
              @click="cancelUploadDialog"
            >
              <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <path d="M6 6l12 12M18 6L6 18" />
              </svg>
            </button>
          </div>
        </div>
        <div class="modal-body template-modal-body">
          <div v-if="uploadPendingFile" class="upload-file-info">
            <span class="upload-file-icon" aria-hidden="true">🎵</span>
            <span class="upload-file-name" :title="uploadPendingFile.name">{{ uploadPendingFile.name }}</span>
          </div>
          <MinutesTemplatePicker v-model="uploadTemplate" />
        </div>
        <div class="modal-footer template-modal-footer">
          <button class="btn-primary" :disabled="uploadLoading" @click="confirmUploadAudio">
            {{ uploadLoading ? '上传中...' : '使用该模板' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ========== 重命名弹窗 ========== -->
    <div v-if="renameDialogVisible" class="modal-overlay" @click.self="renameDialogVisible = false">
      <div class="modal modal-sm">
        <div class="modal-header">
          <div>
            <h2 class="modal-title">重命名会议</h2>
            <p class="modal-subtitle">修改该会议显示的名称</p>
          </div>
          <button class="modal-close" @click="renameDialogVisible = false">✕</button>
        </div>
        <div class="modal-body">
          <div class="form-group">
            <label class="form-label">会议名称</label>
            <input
              v-model="renameValue"
              type="text"
              placeholder="请输入会议名称"
              class="form-input"
              @keyup.enter="confirmRename"
            />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="renameDialogVisible = false">取消</button>
          <button class="btn-primary" :disabled="renameLoading" @click="confirmRename">
            {{ renameLoading ? '保存中...' : '保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- ========== 删除确认弹窗 ========== -->
    <div v-if="deleteDialogVisible" class="modal-overlay" @click.self="deleteDialogVisible = false">
      <div class="modal modal-sm">
        <div class="modal-header">
          <div>
            <h2 class="modal-title">删除会议</h2>
            <p class="modal-subtitle">此操作不可恢复，请确认</p>
          </div>
          <button class="modal-close" @click="deleteDialogVisible = false">✕</button>
        </div>
        <div class="modal-body">
          <p v-if="deleteTargets.length === 1" class="delete-text">
            确定要删除会议「<span class="delete-name">{{ deleteTargets[0].meeting_name }}</span>」吗？删除后将无法恢复。
          </p>
          <p v-else class="delete-text">
            确定要删除选中的 <span class="delete-name">{{ deleteTargets.length }}</span> 个会议吗？删除后将无法恢复。
          </p>
        </div>
        <div class="modal-footer">
          <button class="btn-secondary" @click="deleteDialogVisible = false">取消</button>
          <button class="btn-danger" :disabled="deleting" @click="confirmDelete">
            {{ deleting ? '删除中...' : '删除' }}
          </button>
        </div>
      </div>
    </div>
  </DefaultLayout>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.home-page {
  max-width: 980px;
  margin: 0 auto;
  padding: 28px 32px 120px;
  position: relative;
}

// ============================================================
// 欢迎区：动漫形象 + 大小标题
// ============================================================
.hero {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 18px 6px 6px;
  margin-bottom: 16px;
  min-height: 146px;
  overflow: hidden;
}

.hero-mascot {
  position: relative;
  flex-shrink: 0;
  width: 162px;
  height: 146px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.hero-mascot-glow {
  position: absolute;
  inset: 6px 2px;
  border-radius: 50%;
  background: radial-gradient(circle at 50% 46%, rgba(59, 130, 246, 0.16) 0%, rgba(59, 130, 246, 0.05) 46%, rgba(59, 130, 246, 0) 72%);
  filter: blur(2px);
  pointer-events: none;
}

.hero-mascot-img {
  position: relative;
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  filter: drop-shadow(0 14px 22px rgba(16, 18, 22, 0.14));
  animation: mascotFloat 4.6s ease-in-out infinite;
}

@keyframes mascotFloat {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-5px); }
}

.hero-text {
  flex: 1;
  min-width: 0;
  padding-left: 6px;
}

.hero-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.16em;
  color: #4B7FE3;
  margin-bottom: 8px;

  &::before {
    content: '';
    width: 20px;
    height: 2.5px;
    border-radius: 2px;
    background: #4B7FE3;
  }
}

.hero-title {
  font-family: var(--font-body);
  font-size: 26px;
  font-weight: 800;
  line-height: 1.25;
  color: var(--color-stone-900);
  letter-spacing: 0.01em;
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 0 12px;
}

.hero-title-accent {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-stone-500);
  letter-spacing: 0.02em;
}

.hero-subtitle {
  margin-top: 6px;
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--color-stone-500);
  max-width: 560px;
}

.hero-deco {
  position: absolute;
  border-radius: 50%;
  pointer-events: none;
}

.hero-deco-1 {
  right: 26px;
  top: 14px;
  width: 9px;
  height: 9px;
  background: rgba(75, 127, 227, 0.28);
}

.hero-deco-2 {
  right: 78px;
  bottom: 20px;
  width: 5px;
  height: 5px;
  background: rgba(75, 127, 227, 0.22);
}

// ============================================================
// 入口区
// ============================================================
.entry-row {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
  margin-bottom: 28px;
}

.entry-upload {
  display: block;
  width: 100%;

  :deep(.el-upload) {
    display: block;
    width: 100%;
  }
}

.entry-card {
  position: relative;
  width: 100%;
  height: 106px;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 0 0 22px;
  border-radius: 20px;
  border: 1px solid transparent;
  background: #FFFFFF;
  cursor: pointer;
  text-align: left;
  transition: all var(--transition-fast);
  font-family: var(--font-body);
  overflow: hidden;
  isolation: isolate;

  &:hover {
    box-shadow: var(--shadow-md);
    transform: translateY(-1px);
  }

  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
}

// 开始会议：深炭灰渐变 + 右侧麦克风文档插画
.entry-dark {
  background: linear-gradient(120deg, #16181C 0%, #20242A 55%, #2B3038 100%);
  border-color: rgba(255, 255, 255, 0.06);
  box-shadow: 0 6px 18px rgba(16, 18, 22, 0.18);

  &::before {
    content: '';
    position: absolute;
    top: -40px;
    left: -30px;
    width: 160px;
    height: 160px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(255, 255, 255, 0.10) 0%, rgba(255, 255, 255, 0) 70%);
    pointer-events: none;
  }

  &:hover {
    box-shadow: 0 10px 24px rgba(16, 18, 22, 0.24);
  }

  .entry-title { color: #FFFFFF; }
  .entry-desc { color: rgba(255, 255, 255, 0.78); }

  .art-doc-back {
    background: rgba(255, 255, 255, 0.10);
    border-color: rgba(255, 255, 255, 0.12);
  }

  .art-doc-front {
    background: linear-gradient(165deg, #FFFFFF 0%, #EDEFF2 100%);
    box-shadow: 0 8px 18px rgba(0, 0, 0, 0.35);
  }

  .art-lines i {
    background: #E3E6EA;
  }

  .art-mic {
    background: #3B82F6;
    box-shadow: 0 4px 10px rgba(59, 130, 246, 0.45);
  }
}

// 加入会议 / 上传文件：加深灰渐变 + 右侧图标文档插画
.entry-light {
  background: linear-gradient(135deg, #E7E9EC 0%, #DCE0E4 55%, #D1D6DB 100%);
  border-color: rgb(207, 212, 218);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.45), 0 2px 6px rgba(16, 18, 22, 0.05);

  &::before {
    content: '';
    position: absolute;
    right: -28px;
    bottom: -46px;
    width: 140px;
    height: 140px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(255, 255, 255, 0.35) 0%, rgba(255, 255, 255, 0) 70%);
    pointer-events: none;
  }

  &:hover {
    background: linear-gradient(135deg, #E1E4E8 0%, #D6DADF 55%, #CBD0D6 100%);
    border-color: rgb(198, 204, 210);
  }

  .art-doc-front,
  .art-doc-upload,
  .art-doc-join {
    background: linear-gradient(165deg, #FFFFFF 0%, #F6F7F8 100%);
    border-color: rgb(234, 236, 238);
    box-shadow: 0 8px 16px rgba(16, 18, 22, 0.10);
  }

  .art-lines i {
    background: #E6E9ED;
  }

  .art-arrow,
  .art-card-badge {
    background: #3B82F6;
    box-shadow: 0 4px 10px rgba(59, 130, 246, 0.38);
  }
}

.entry-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  position: relative;
  z-index: 2;
}

.entry-title {
  font-size: 19px;
  font-weight: 700;
  color: var(--color-stone-900);
  letter-spacing: 0.01em;
}

.entry-desc {
  font-size: 14px;
  font-weight: 500;
  color: #59616B;
}

// ---------------- 右侧插画 ----------------
.entry-art {
  position: absolute;
  right: 0;
  top: 0;
  bottom: 0;
  width: 54%;
  pointer-events: none;
  z-index: 1;
}

.art-doc {
  position: absolute;
  display: block;
  border-radius: 14px;
  box-sizing: border-box;
}

// 开始会议：两层叠放的文档 + 麦克风圆徽标
.art-doc-back {
  right: 22px;
  bottom: -12px;
  width: 84px;
  height: 70px;
  border: 1px solid transparent;
  transform: rotate(-7deg);
}

.art-doc-front {
  right: -26px;
  bottom: -14px;
  width: 118px;
  height: 86px;
  border-radius: 16px;
  display: flex;
  align-items: center;
  padding: 0 14px;
  transform: rotate(-2deg);
}

.art-doc-front .art-lines {
  flex: 1;
  padding-left: 40px;
}

.art-mic {
  position: absolute;
  left: 14px;
  top: 50%;
  transform: translateY(-50%);
  width: 28px;
  height: 28px;
  border-radius: 50%;
  color: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
}

// 上传文件：带箭头徽标的文档
.art-doc-upload {
  right: -14px;
  bottom: -12px;
  width: 112px;
  height: 84px;
  border-radius: 16px;
  border: 1px solid transparent;
  display: flex;
  align-items: center;
  padding: 0 16px 0 0;
  transform: rotate(-4deg);
}

.art-arrow {
  flex-shrink: 0;
  margin-left: 10px;
  margin-bottom: 16px;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
}

.art-doc-upload .art-lines {
  flex: 1;
  margin-left: 8px;
}

// 加入会议：带进入徽标的文档
.art-doc-join {
  right: -18px;
  bottom: -12px;
  width: 112px;
  height: 84px;
  border-radius: 16px;
  border: 1px solid transparent;
  display: flex;
  align-items: center;
  padding: 0 16px 0 0;
  transform: rotate(3deg);
}

.art-card-badge {
  flex-shrink: 0;
  margin-left: 10px;
  margin-bottom: 16px;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
}

.art-doc-join .art-lines {
  flex: 1;
  margin-left: 8px;
}

.art-lines {
  display: flex;
  flex-direction: column;
  gap: 7px;
  width: 100%;

  i {
    display: block;
    height: 6px;
    border-radius: 3px;

    &.short {
      width: 58%;
    }
  }
}

// ============================================================
// 标题 + 搜索
// ============================================================
.list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
  position: relative;
}

.list-title {
  font-size: 17px;
  font-weight: 700;
  color: var(--color-stone-700);
  font-family: var(--font-body);
}

.list-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

// ---------------- 筛选按钮与面板 ----------------
.filter-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.filter-btn {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--color-stone-200);
  border-radius: 50%;
  background: #FFFFFF;
  color: var(--color-stone-600);
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.2s ease, color 0.2s ease, border-color 0.2s ease, transform 0.15s ease;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &:active {
    transform: scale(0.94);
  }

  &.active {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
    color: #FFFFFF;
  }

  &.has-filter:not(.active) {
    border-color: #B9C3D2;
    background: #F4F7FC;
    color: #2F62C9;
  }
}

.filter-badge {
  position: absolute;
  top: -4px;
  right: -4px;
  min-width: 17px;
  height: 17px;
  padding: 0 4px;
  border-radius: 9px;
  background: #2F62C9;
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 700;
  line-height: 17px;
  text-align: center;
  border: 2px solid #F5F6F7;
  box-sizing: content-box;
}

.filter-panel {
  position: absolute;
  top: 48px;
  right: 0;
  z-index: 120;
  width: 336px;
  max-width: calc(100vw - 32px);
  padding: 14px 18px 16px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 16px;
  box-shadow: var(--shadow-xl);
}

.filter-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 10px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--color-stone-100);
}

.filter-panel-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.filter-reset {
  border: none;
  background: transparent;
  color: #2F62C9;
  font-size: 13px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  padding: 2px 4px;

  &:disabled {
    color: var(--color-stone-300);
    cursor: not-allowed;
  }
}

.filter-group {
  & + & {
    margin-top: 14px;
  }
}

.filter-group-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-stone-400);
  margin-bottom: 8px;
  letter-spacing: 0.02em;
}

.filter-options {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
}

.filter-option {
  padding: 5px 11px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  font-size: 13px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  white-space: nowrap;
  flex-shrink: 0;
  transition: all 0.15s;

  &:hover {
    border-color: var(--color-stone-400);
    color: var(--color-stone-900);
  }

  &.selected {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
    color: #FFFFFF;
    font-weight: 600;
  }
}

.filter-pop-enter-active,
.filter-pop-leave-active {
  transition: opacity 0.16s ease, transform 0.16s ease;
}

.filter-pop-enter-from,
.filter-pop-leave-to {
  opacity: 0;
  transform: translateY(-6px) scale(0.98);
}

// 可展开搜索框：默认仅显示图标按钮，点击后向左展开输入框
.search-box {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  transition: background 0.25s ease, border-color 0.25s ease, box-shadow 0.25s ease;

  &.expanded {
    padding: 0 4px 0 6px;
    border-color: var(--color-stone-200);
    background: #FFFFFF;
    box-shadow: 0 2px 8px rgba(16, 18, 22, 0.05);

    .search-input-wrap {
      width: 200px;
      opacity: 1;
      transform: translateX(0);
      pointer-events: auto;
    }

    .search-btn {
      background: var(--color-stone-900);
      color: #FFFFFF;

      &:hover {
        background: var(--color-stone-700);
        color: #FFFFFF;
      }
    }
  }
}

.search-input-wrap {
  width: 0;
  opacity: 0;
  overflow: hidden;
  transform: translateX(14px);
  pointer-events: none;
  transition: width 0.3s cubic-bezier(0.16, 1, 0.3, 1), opacity 0.22s ease, transform 0.3s cubic-bezier(0.16, 1, 0.3, 1);

  input {
    width: 100%;
    border: none;
    outline: none;
    background: transparent;
    padding: 8px 10px;
    font-size: 15px;
    color: var(--color-stone-800);
    font-family: var(--font-body);

    &::placeholder { color: var(--color-stone-400); }
  }
}

.search-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--color-stone-200);
  border-radius: 50%;
  background: #FFFFFF;
  color: var(--color-stone-600);
  cursor: pointer;
  flex-shrink: 0;
  transition: background 0.2s ease, color 0.2s ease, border-color 0.2s ease, transform 0.15s ease;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &:active {
    transform: scale(0.94);
  }
}

// ============================================================
// 会议列表
// ============================================================
.meeting-list {
  position: relative;
  min-height: 200px;
}

.fetching-bar {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 2px;
  background: linear-gradient(90deg, transparent, var(--color-stone-500), transparent);
  animation: fetchingSlide 0.8s ease-in-out infinite;
  z-index: 5;
}

@keyframes fetchingSlide {
  0% { transform: translateX(-100%); }
  100% { transform: translateX(100%); }
}

.card-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.meeting-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 104px;
  padding: 14px 16px 14px 10px;
  border-radius: 18px;
  border: 1px solid #E4E7EB;
  cursor: pointer;
  transition: all var(--transition-fast);
  box-shadow: 0 2px 6px rgba(16, 18, 22, 0.04);
  overflow: hidden;
  isolation: isolate;

  &:hover {
    border-color: #D3D8DE;
    box-shadow: 0 8px 18px rgba(16, 18, 22, 0.10);
    transform: translateY(-2px);
  }

  &.selected {
    border-color: var(--color-stone-500);
    box-shadow: 0 6px 16px rgba(16, 18, 22, 0.10);
  }

  // 来源差异化背景：实时语音会议（蓝色系 + 声波）
  &.source-realtime {
    background: linear-gradient(135deg, #F8FBFF 0%, #EDF3FD 55%, #DFE9F9 100%);
    border-color: #D5E1F3;

    .card-bg::before {
      background: radial-gradient(circle, rgba(59, 130, 227, 0.15) 0%, rgba(59, 130, 227, 0) 68%);
    }

    .card-bg-doc--realtime {
      background: linear-gradient(160deg, #FFFFFF 0%, #EDF3FE 100%);
      border-color: #D4E0F4;
    }

    .card-bg-wave i { background: #8FB4EE; }
  }

  // 来源差异化背景：文件上传识别（绿色系 + 文件纸张造型）
  &.source-upload {
    background: linear-gradient(135deg, #F8FDFA 0%, #ECF7F0 55%, #DEF0E6 100%);
    border-color: #D3E8DC;

    .card-bg::before {
      background: radial-gradient(circle, rgba(16, 185, 129, 0.14) 0%, rgba(16, 185, 129, 0) 68%);
    }

    .card-bg-doc--upload {
      background: linear-gradient(160deg, #FFFFFF 0%, #EAF6F0 100%);
      border-color: #CDE3D8;
    }

    .card-bg-lines b { background: #CFE2D8; }
    .card-bg-fold { background: #BFDCCD; }
    .card-bg-file-tag { color: #0B7A55; }
  }

  &.status-analyzing {
    .card-bg-wave i { background: #D9B65C; }
  }

  &.status-error {
    .card-bg-wave i { background: #E5A3A3; }
  }
}

// ---------------- 卡片背景装饰 ----------------
.card-bg {
  position: absolute;
  right: -2px;
  bottom: -8px;
  width: 132px;
  height: 100px;
  z-index: 0;
  pointer-events: none;

  &::before {
    content: '';
    position: absolute;
    right: 8px;
    top: 0;
    width: 100px;
    height: 100px;
    border-radius: 50%;
  }
}

// 实时语音：斜放的语音条卡片；文件识别：带折角的纸张文件
.card-bg-doc {
  position: absolute;
  right: -6px;
  bottom: -12px;
  width: 88px;
  height: 78px;
  border-radius: 13px;
  border: 1px solid #E4E7EB;
  box-shadow: 0 8px 16px rgba(16, 18, 22, 0.07);
  box-sizing: border-box;
}

.card-bg-doc--realtime {
  transform: rotate(-5deg);
  display: flex;
  align-items: center;
  justify-content: center;
}

.card-bg-doc--upload {
  right: -4px;
  bottom: -10px;
  width: 78px;
  height: 88px;
  border-radius: 10px;
  transform: rotate(4deg);
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-end;
  gap: 8px;
  padding: 0 12px 14px;
  overflow: hidden;
}

.card-bg-fold {
  position: absolute;
  top: -1px;
  right: -1px;
  width: 24px;
  height: 24px;
  border-bottom-left-radius: 8px;
}

.card-bg-file-tag {
  font-family: var(--font-body);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.08em;
  line-height: 1;
}

// 文件识别背后再叠一张纸张，强化“文件”意象
.card-bg-sheet {
  position: absolute;
  right: 34px;
  bottom: 2px;
  width: 58px;
  height: 70px;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.7);
  border: 1px solid #CFE3D8;
  transform: rotate(-7deg);
  z-index: -1;
}

.card-bg-wave {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  height: 22px;
  width: 100%;
  transform: translateY(-3px);

  i {
    display: block;
    width: 4px;
    border-radius: 2px;

    &:nth-child(1) { height: 8px; }
    &:nth-child(2) { height: 15px; }
    &:nth-child(3) { height: 22px; }
    &:nth-child(4) { height: 13px; }
    &:nth-child(5) { height: 9px; }
  }
}

.card-bg-lines {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;

  b {
    display: block;
    height: 4px;
    border-radius: 3px;

    &.short {
      width: 55%;
    }
  }
}

.card-check {
  position: relative;
  z-index: 2;
  width: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  opacity: 0;
  transition: opacity var(--transition-fast);
}

.meeting-card:hover .card-check,
.selection-mode .meeting-card .card-check {
  opacity: 1;
}

.check-circle {
  width: 21px;
  height: 21px;
  border-radius: 50%;
  border: 1.5px solid #B9BFC7;
  background: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #FFFFFF;
  transition: all var(--transition-fast);

  &:hover {
    border-color: var(--color-stone-500);
  }

  &.checked {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
  }
}

.card-body {
  position: relative;
  z-index: 2;
  flex: 1;
  min-width: 0;
  padding-right: 74px;
}

.card-title-row {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.card-icon {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;

  &.icon-realtime {
    background: #E1ECFC;
    color: #3B72D9;
  }

  &.icon-upload {
    background: #DDF3E8;
    color: #0E9F6E;
  }
}

.card-title {
  font-family: var(--font-body);
  font-size: 18px;
  font-weight: 700;
  color: var(--color-stone-900);
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.status-text {
  font-size: 13px;
  font-weight: 600;
  flex-shrink: 0;

  &.text-active { color: var(--color-error); }
  &.text-analyzing { color: #B45309; }
  &.text-error { color: var(--color-error); }
}

.card-meta {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 10px;
  margin-top: 8px;
  font-size: 15px;
  font-weight: 500;
  color: #4B535E;
  white-space: nowrap;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.meta-sep {
  width: 1px;
  height: 12px;
  background: #C5CAD1;
}

.card-menu-wrap {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 3;
  flex-shrink: 0;
  opacity: 0;
  transition: opacity var(--transition-fast);
}

.meeting-card:hover .card-menu-wrap {
  opacity: 1;
}

.selection-mode .card-menu-wrap {
  opacity: 1;
}

.selection-mode .card-menu-btn {
  cursor: not-allowed;
  opacity: 0.35;
}

.card-menu-btn {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  border: 1px solid transparent;
  background: rgba(255, 255, 255, 0.7);
  backdrop-filter: blur(6px);
  color: var(--color-stone-500);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s;

  &:hover:not(:disabled) {
    background: #FFFFFF;
    border-color: var(--color-stone-200);
    color: var(--color-stone-800);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.4;
  }
}

.card-menu {
  position: fixed;
  z-index: 2000;
  min-width: 132px;
  padding: 6px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.card-menu-item {
  padding: 9px 12px;
  border: none;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  font-size: 14px;
  color: var(--color-stone-700);
  font-family: var(--font-body);
  cursor: pointer;
  transition: background 0.15s;

  &:hover {
    background: var(--color-stone-100);
  }

  &.danger {
    color: var(--color-error);

    &:hover { background: #FEF2F2; }
  }
}

.skeleton-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.skeleton-card {
  background: #FFFFFF;
  border-radius: 18px;
  padding: 20px;
  border: 1px solid #E4E7EB;
}

.empty-state {
  text-align: center;
  padding: 56px 20px;
  color: var(--color-stone-400);
}

.empty-icon {
  width: 68px;
  height: 68px;
  margin: 0 auto 14px;
  border-radius: 20px;
  background: var(--color-stone-100);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--color-stone-400);
}

.empty-state h3 {
  font-family: var(--font-body);
  font-size: 16px;
  font-weight: 600;
  color: var(--color-stone-600);
  margin-bottom: 6px;
}

.empty-state p {
  font-size: 14px;
}

// ============================================================
// 总数与分页
// ============================================================
.list-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  margin-top: 18px;
  padding: 0 4px;
}

// ============================================================
// 底部多选操作区
// ============================================================
.selection-bar {
  position: fixed;
  left: calc(244px + (100vw - 252px - 980px) / 2 + 32px);
  bottom: 22px;
  width: min(916px, calc(100vw - 252px - 64px));
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 16px;
  box-shadow: var(--shadow-lg);
  padding: 12px 22px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  z-index: 60;
}

.selection-info {
  font-size: 15px;
  font-weight: 500;
  color: var(--color-stone-700);
  white-space: nowrap;
}

.selection-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.sel-btn {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 6px 14px;
  min-width: 56px;
  border: none;
  border-radius: 10px;
  background: transparent;
  color: var(--color-stone-600);
  font-size: 13px;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }

  &.danger:hover {
    background: #FEF2F2;
    color: var(--color-error);
  }
}

.sel-bar-enter-active,
.sel-bar-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.sel-bar-enter-from,
.sel-bar-leave-to {
  opacity: 0;
  transform: translateY(12px);
}

// ============================================================
// 弹窗
// ============================================================
.modal-overlay {
  position: fixed;
  inset: 0;
  background: rgba(16, 18, 22, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
  backdrop-filter: blur(3px);
}

.modal {
  background: #FFFFFF;
  border-radius: 18px;
  width: 100%;
  max-width: 460px;
  box-shadow: var(--shadow-xl);
  animation: modalIn 0.22s ease-out;
  overflow: hidden;

  &.modal-sm { max-width: 400px; }
}

@keyframes modalIn {
  from { opacity: 0; transform: scale(0.96) translateY(8px); }
  to { opacity: 1; transform: scale(1) translateY(0); }
}

.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 22px 24px 12px;
}

.modal-title {
  font-family: var(--font-body);
  font-size: 18px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.modal-subtitle {
  font-size: 13px;
  color: var(--color-stone-500);
  margin-top: 4px;
}

.modal-close {
  width: 30px;
  height: 30px;
  border: none;
  background: var(--color-stone-100);
  border-radius: 8px;
  cursor: pointer;
  color: var(--color-stone-500);
  font-size: 14px;
  transition: all 0.15s;

  &:hover {
    background: var(--color-stone-200);
    color: var(--color-stone-700);
  }
}

.modal-body {
  padding: 4px 24px 20px;
}

.form-group {
  margin-bottom: 14px;

  &:last-child { margin-bottom: 0; }
}

.form-label {
  display: block;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-stone-600);
  margin-bottom: 8px;
}

.form-input {
  width: 100%;
  padding: 11px 14px;
  border: 1px solid var(--color-stone-200);
  border-radius: 10px;
  font-size: 15px;
  font-family: var(--font-body);
  color: var(--color-stone-800);
  background: var(--color-stone-50);
  outline: none;
  transition: all 0.2s;

  &:focus {
    border-color: var(--color-stone-500);
    background: #FFFFFF;
    box-shadow: 0 0 0 3px rgba(16, 18, 22, 0.05);
  }

  &::placeholder { color: var(--color-stone-400); }
}

.form-hint {
  margin-top: 8px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--color-stone-400);
}

.upload-file-info {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  margin-bottom: 14px;
  border: 1px solid var(--color-stone-200);
  border-radius: 10px;
  background: var(--color-stone-50);
}

.upload-file-icon {
  font-size: 15px;
  line-height: 1;
  flex-shrink: 0;
}

.upload-file-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-stone-700);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.modal-footer {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
  padding: 14px 24px;
  border-top: 1px solid var(--color-stone-100);
  background: var(--color-stone-50);
}

// ---- 模板选择弹窗（设计稿样式：宽版、右上角关闭图标） ----
.modal.template-modal {
  max-width: 860px;
  max-height: calc(100vh - 48px);
  display: flex;
  flex-direction: column;
}

.template-modal .modal-header {
  align-items: center;
  padding: 20px 24px 14px;
}

.template-modal-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.template-modal-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.template-modal-icon-btn {
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  border-radius: 8px;
  color: var(--color-stone-500);
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    color: var(--color-stone-800);
  }

  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

.template-modal-body {
  padding: 4px 24px 18px;
  overflow-y: auto;
}

.template-modal-footer {
  justify-content: flex-end;
  align-items: center;
  padding: 14px 24px;
  background: #FFFFFF;
  border-top: 1px solid var(--color-stone-100);
}

.btn-secondary {
  padding: 9px 18px;
  border: 1px solid var(--color-stone-200);
  border-radius: 9px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  &:hover {
    background: var(--color-stone-50);
    border-color: var(--color-stone-300);
  }
}

.btn-primary {
  padding: 9px 22px;
  border: none;
  border-radius: 9px;
  background: var(--color-stone-800);
  color: #FFFFFF;
  font-size: 14px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  &:hover:not(:disabled) { background: var(--color-stone-900); }
  &:disabled { opacity: 0.5; cursor: not-allowed; }
}

.btn-danger {
  padding: 9px 22px;
  border: none;
  border-radius: 9px;
  background: var(--color-error);
  color: #FFFFFF;
  font-size: 14px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  &:hover:not(:disabled) { background: #dc2626; }
  &:disabled { opacity: 0.5; cursor: not-allowed; }
}

.delete-text {
  font-size: 15px;
  color: var(--color-stone-600);
  line-height: 1.7;
}

.delete-name {
  font-weight: 600;
  color: var(--color-stone-800);
}

// ============================================================
// 响应式
// ============================================================
@include respond-to(md) {
  .home-page {
    padding: 22px 20px 120px;
  }

  .card-list,
  .skeleton-list {
    grid-template-columns: 1fr;
  }

  .hero {
    padding: 2px 10px 6px 0;
    min-height: 126px;
  }

  .hero-mascot {
    width: 140px;
    height: 126px;
  }

  .hero-title {
    font-size: 23px;
  }

  .entry-row {
    gap: 10px;
  }

  .entry-card {
    height: 100px;
    padding-left: 18px;
  }

  .entry-desc {
    display: none;
  }

  .selection-bar {
    left: 24px;
    right: 24px;
    width: auto;
  }
}

@include respond-to(sm) {
  .home-page {
    padding: 16px 14px 110px;
  }

  .hero {
    flex-direction: column;
    text-align: center;
    padding: 4px 8px 8px;
    margin-bottom: 14px;
    gap: 2px;
    min-height: 0;
  }

  .hero-mascot {
    width: 118px;
    height: 112px;
  }

  .hero-text {
    padding-left: 0;
  }

  .hero-eyebrow {
    justify-content: center;
    font-size: 14px;
  }

  .hero-title {
    font-size: 22px;
    justify-content: center;
    gap: 4px 10px;
  }

  .hero-title-accent {
    font-size: 13.5px;
  }

  .hero-subtitle {
    margin: 5px auto 0;
    max-width: 100%;
    font-size: 13.5px;
  }

  .hero-deco {
    display: none;
  }

  .meeting-card {
    min-height: 96px;
    padding: 12px 12px 12px 8px;
  }

  .card-body {
    padding-right: 50px;
  }

  .card-title {
    font-size: 16px;
  }

  .card-meta {
    font-size: 13px;
    gap: 7px;
  }

  .card-icon {
    width: 32px;
    height: 32px;
  }

  .card-bg {
    width: 100px;
    height: 86px;
    right: -8px;
    bottom: -12px;

    .card-bg-doc {
      width: 68px;
      height: 64px;
    }

    .card-bg-doc--upload {
      width: 62px;
      height: 72px;
      padding: 0 8px 10px;
    }

    .card-bg-sheet {
      right: 26px;
      width: 44px;
      height: 54px;
    }
  }

  .entry-row {
    grid-template-columns: 1fr;
    gap: 10px;
    margin-bottom: 20px;
  }

  .entry-card {
    height: 96px;
    padding-left: 20px;
  }

  .entry-desc {
    display: inline;
  }

  .list-head {
    flex-direction: row;
    align-items: center;
    gap: 10px;
  }

  .list-head-actions {
    gap: 8px;
    margin-left: auto;
  }

  .search-box.expanded {
    flex: 1;

    .search-input-wrap { width: auto; flex: 1; }
  }

  .filter-panel {
    width: min(336px, calc(100vw - 32px));
    padding: 12px 12px 14px;
    right: -4px;
  }

  .filter-options {
    gap: 5px;
  }

  .filter-option {
    padding: 5px 9px;
    font-size: 12.5px;
  }

  .card-menu-wrap {
    opacity: 1;
  }

  .card-check {
    opacity: 1;
  }

  .selection-bar {
    position: fixed;
    left: 10px;
    right: 10px;
    bottom: 74px;
    width: auto;
    padding: 10px 12px;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .selection-actions {
    justify-content: space-around;
  }
}
</style>
