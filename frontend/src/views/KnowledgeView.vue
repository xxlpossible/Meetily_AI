<script setup lang="ts">
// ============================================================
// KnowledgeView — 知识库管理
// 列表视图：标题 + 搜索 + 新增（圆圈包裹的 +）→ 3 列文件夹卡片（每页 9 条）
//          悬停显示 checkbox 与三点菜单（重命名/删除/授权）；多选后底部操作栏（全选/删除/授权）
// 详情视图：知识库文件列表（按文件类型分类）+ 上传文件按钮
// ============================================================
import { ref, reactive, computed, nextTick, onMounted, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import { useKnowledgeStore } from '@/stores/knowledge'
import { knowledgeApi } from '@/api'
import type { KnowledgeItem, KnowledgeFileItem } from '@/api/types'

const knowledgeStore = useKnowledgeStore()

// ================================================================
// 列表视图状态
// ================================================================
const viewMode = ref<'list' | 'files'>('list')
const kbKeyword = ref('')
const kbSearchInput = ref('')
const kbSearchExpanded = ref(false)
const kbSearchInputRef = ref<HTMLInputElement | null>(null)
const kbPageNum = ref(1)
const kbPageSize = 8
const kbTotal = ref(0)
const kbLoading = ref(false)

// 多选状态
const selectedKbIds = ref<string[]>([])
const selectionMode = computed(() => selectedKbIds.value.length > 0)
const allCurrentSelected = computed(
  () => knowledgeStore.knowledgeList.length > 0
    && knowledgeStore.knowledgeList.every((k) => selectedKbIds.value.includes(k.id))
)

// 卡片三点菜单
const openMenuId = ref<string | null>(null)

// 详情视图状态
const activeKnowledgeId = ref('')
const activeFilter = ref('all') // all | text | audio | image
const keyword = ref('')
const fileSearchInput = ref('')
const fileSearchExpanded = ref(false)
const fileSearchInputRef = ref<HTMLInputElement | null>(null)
const selectedSuffix = ref('all')
const suffixPanelOpen = ref(false)
const expandedErrorId = ref<string | null>(null)
const polling = ref(false)

const fileTypeOptions = [
  { key: 'all', label: '全部' },
  { key: 'text', label: '文档' },
  { key: 'audio', label: '音频' },
  { key: 'image', label: '图片' },
]

// ================================================================
// 弹窗状态
// ================================================================
const uploadDialogVisible = ref(false)
const chunksDialogVisible = ref(false)
const chunksLoading = ref(false)
const chunksText = ref<string[]>([])
const chunksFileName = ref('')

const showSingleChunkModal = ref(false)
const activeChunkIndex = ref(0)
const activeChunkContent = ref('')

const deleteFileDialogVisible = ref(false)
const deleteFileId = ref('')
const deleteFileName = ref('')

// 新建知识库
const createKbDialogVisible = ref(false)
const createKbForm = reactive({ name: '', description: '' })
const createKbUserSearch = ref('')
const createKbSelectedUsers = ref<number[]>([])
const createKbUserPage = ref(1)
const createKbSubmitting = ref(false)

// 重命名知识库
const editKbDialogVisible = ref(false)
const editKbForm = reactive({ id: '', name: '', description: '' })
const editKbSubmitting = ref(false)

// 授权弹窗
const grantDialogVisible = ref(false)
const grantKbId = ref('')
const grantKbName = ref('')
const grantUserSearch = ref('')
const grantSelectedUsers = ref<number[]>([])
const grantUserPage = ref(1)
const grantSubmitting = ref(false)

// 删除知识库确认
const deleteKbDialogVisible = ref(false)
const deleteKbTargets = ref<KnowledgeItem[]>([])
const deletingKb = ref(false)

// ================================================================
// 计算属性
// ================================================================
const stats = computed(() => {
  const all = knowledgeStore.files
  return {
    all: all.length,
    text: all.filter((f) => f.type === 0).length,
    audio: all.filter((f) => f.type === 1).length,
    image: all.filter((f) => f.type === 2).length,
  }
})

const filterTypeMap: Record<string, number> = { text: 0, audio: 1, image: 2 }

/** 取文件后缀（优先使用后端记录的 suffix，兜底从文件名解析），统一小写含点 */
function resolveFileSuffix(f: KnowledgeFileItem): string {
  const raw = (f.suffix || '').trim().toLowerCase()
  if (raw) return raw.startsWith('.') ? raw : `.${raw}`
  const name = (f.file_name || '').toLowerCase()
  const idx = name.lastIndexOf('.')
  return idx > 0 ? name.slice(idx) : ''
}

// 当前类型分类下的文件（用于“对应选中区域”的后缀统计与筛选）
const typeScopedFiles = computed(() => {
  if (activeFilter.value === 'all') return knowledgeStore.files
  const targetType = filterTypeMap[activeFilter.value]
  return knowledgeStore.files.filter((f) => f.type === targetType)
})

// 当前选中类型区域内实际存在的后缀（按出现次数倒序）
const availableSuffixes = computed(() => {
  const countMap = new Map<string, number>()
  for (const f of typeScopedFiles.value) {
    const s = resolveFileSuffix(f)
    if (!s) continue
    countMap.set(s, (countMap.get(s) || 0) + 1)
  }
  return Array.from(countMap.entries())
    .map(([suffix, count]) => ({ suffix, count }))
    .sort((a, b) => b.count - a.count || a.suffix.localeCompare(b.suffix))
})

// 后缀分类（用于“全部”时按类别分组展示）
const suffixGroups: { key: string; label: string; suffixes: string[] }[] = [
  { key: 'doc', label: '文档', suffixes: ['.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.txt', '.md', '.markdown', '.csv', '.json', '.xml', '.html', '.htm', '.rst'] },
  { key: 'image', label: '图片', suffixes: ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tiff', '.tif'] },
  { key: 'audio', label: '音频', suffixes: ['.mp3', '.wav', '.m4a', '.flac'] },
  { key: 'code', label: '代码 / 配置', suffixes: ['.py', '.js', '.ts', '.jsx', '.tsx', '.java', '.c', '.cpp', '.h', '.hpp', '.go', '.rs', '.rb', '.php', '.sh', '.bat', '.sql', '.yaml', '.yml', '.toml', '.ini', '.conf', '.properties', '.log'] },
]

const groupedSuffixOptions = computed(() => {
  const present = new Set(availableSuffixes.value.map((s) => s.suffix))
  const groupedKeys = new Set<string>()
  const groups = suffixGroups
    .map((g) => {
      const suffixes = g.suffixes.filter((s) => present.has(s))
      suffixes.forEach((s) => groupedKeys.add(s))
      return { key: g.key, label: g.label, suffixes }
    })
    .filter((g) => g.suffixes.length > 0)
  // 未归类的后缀统一放入「其他」
  const others = availableSuffixes.value
    .map((s) => s.suffix)
    .filter((s) => !groupedKeys.has(s))
  if (others.length > 0) groups.push({ key: 'other', label: '其他', suffixes: others })
  return groups
})

const activeSuffixLabel = computed(() => (selectedSuffix.value === 'all' ? '全部后缀' : selectedSuffix.value))

const filteredFiles = computed(() => {
  let result = typeScopedFiles.value
  if (selectedSuffix.value !== 'all') {
    result = result.filter((f) => resolveFileSuffix(f) === selectedSuffix.value)
  }
  if (keyword.value.trim()) {
    const k = keyword.value.trim().toLowerCase()
    result = result.filter((f) => f.file_name.toLowerCase().includes(k))
  }
  return result
})

// 通用：授权用户筛选与分页
function pagedUsers(search: string, page: number) {
  const all = knowledgeStore.userList
  const k = search.trim().toLowerCase()
  const filtered = k ? all.filter((u) => (u.username || '').toLowerCase().includes(k)) : all
  const total = filtered.length
  const pages = Math.max(1, Math.ceil(total / 5))
  const current = Math.min(page, pages)
  const start = (current - 1) * 5
  return { items: filtered.slice(start, start + 5), total, pages }
}

const grantPagedUsers = computed(() => pagedUsers(grantUserSearch.value, grantUserPage.value))
const createPagedUsers = computed(() => pagedUsers(createKbUserSearch.value, createKbUserPage.value))

// ================================================================
// 工具函数
// ================================================================
function getStatusInfo(f: KnowledgeFileItem) {
  const s = f.state
  if (s === 1) return { label: '解析完成', type: 'complete' }
  if (s === 2) return { label: '解析失败', type: 'error' }
  if (s === 0) return { label: '解析中', type: 'processing' }
  return { label: '等待中', type: 'pending' }
}

/** 后端 0=文本 1=音频 2=图片 */
function getTypeClass(type?: number | string) {
  if (type === 1 || type === 'audio') return 'audio'
  if (type === 2 || type === 'image') return 'image'
  return 'text'
}

function getTypeLabel(type?: number | string) {
  if (type === 1 || type === 'audio') return '音频'
  if (type === 2 || type === 'image') return '图片'
  return '文档'
}

function toggleError(fileId: string) {
  expandedErrorId.value = expandedErrorId.value === fileId ? null : fileId
}

function changeFilter(filter: string) {
  activeFilter.value = filter
  // 类型切换后，若当前后缀不在新分类中，回到“全部后缀”
  if (selectedSuffix.value !== 'all' && !availableSuffixes.value.some((s) => s.suffix === selectedSuffix.value)) {
    selectedSuffix.value = 'all'
  }
}

function toggleSuffixPanel() {
  suffixPanelOpen.value = !suffixPanelOpen.value
}

function selectSuffix(suffix: string) {
  selectedSuffix.value = suffix
  suffixPanelOpen.value = false
}

function formatDate(time?: string | null) {
  if (!time) return '--'
  return time.length > 16 ? time.slice(0, 16) : time
}

// ================================================================
// 列表视图逻辑
// ================================================================
async function loadKbList() {
  kbLoading.value = true
  try {
    const data = await knowledgeApi.list(kbPageNum.value, kbPageSize, kbKeyword.value.trim() || undefined)
    knowledgeStore.knowledgeList = data.items
    kbTotal.value = data.total

    const ids = new Set(data.items.map((k) => k.id))
    selectedKbIds.value = selectedKbIds.value.filter((id) => ids.has(id))
  } catch (e: any) {
    ElMessage.error(e?.message || '加载知识库列表失败')
  } finally {
    kbLoading.value = false
  }
}

function handleKbSearch() {
  kbKeyword.value = kbSearchInput.value.trim()
  kbPageNum.value = 1
  selectedKbIds.value = []
  openMenuId.value = null
  loadKbList()
}

// ---- 知识库搜索：与首页一致（默认仅图标，点击向左展开输入框） ----
function toggleKbSearch() {
  if (!kbSearchExpanded.value) {
    kbSearchExpanded.value = true
    nextTick(() => kbSearchInputRef.value?.focus())
    return
  }
  if (kbSearchInput.value.trim() || kbKeyword.value) {
    handleKbSearch()
    return
  }
  kbSearchExpanded.value = false
}

function closeKbSearch() {
  if (!kbSearchInput.value.trim()) kbSearchExpanded.value = false
}

function clearKbSearch() {
  kbSearchInput.value = ''
  if (kbKeyword.value) handleKbSearch()
  kbSearchExpanded.value = false
}

// ---- 文件搜索：与首页一致（默认仅图标，点击向左展开输入框） ----
function handleFileSearch() {
  keyword.value = fileSearchInput.value.trim()
}

function toggleFileSearch() {
  if (!fileSearchExpanded.value) {
    fileSearchExpanded.value = true
    nextTick(() => fileSearchInputRef.value?.focus())
    return
  }
  if (fileSearchInput.value.trim() || keyword.value) {
    handleFileSearch()
    return
  }
  fileSearchExpanded.value = false
}

function closeFileSearch() {
  if (!fileSearchInput.value.trim()) fileSearchExpanded.value = false
}

function clearFileSearch() {
  fileSearchInput.value = ''
  if (keyword.value) handleFileSearch()
  fileSearchExpanded.value = false
}

function handleKbPageChange() {
  selectedKbIds.value = []
  openMenuId.value = null
  loadKbList()
}

// ---- 多选 ----
function toggleSelectKb(id: string) {
  const idx = selectedKbIds.value.indexOf(id)
  if (idx === -1) selectedKbIds.value.push(id)
  else selectedKbIds.value.splice(idx, 1)
  if (selectedKbIds.value.length === 0) openMenuId.value = null
}

function toggleSelectAllKb() {
  if (allCurrentSelected.value) {
    selectedKbIds.value = []
  } else {
    selectedKbIds.value = knowledgeStore.knowledgeList.map((k) => k.id)
  }
}

function cancelSelection() {
  selectedKbIds.value = []
}

// ---- 卡片菜单 ----
function toggleMenu(id: string, event: MouseEvent) {
  event.stopPropagation()
  if (selectionMode.value) return
  openMenuId.value = openMenuId.value === id ? null : id
}

function closeMenu() {
  openMenuId.value = null
  suffixPanelOpen.value = false
}

// ---- 打开知识库（进入文件列表） ----
async function openKnowledge(k: KnowledgeItem) {
  if (selectionMode.value) {
    toggleSelectKb(k.id)
    return
  }
  openMenuId.value = null
  activeKnowledgeId.value = k.id
  activeFilter.value = 'all'
  keyword.value = ''
  fileSearchInput.value = ''
  fileSearchExpanded.value = false
  selectedSuffix.value = 'all'
  suffixPanelOpen.value = false
  viewMode.value = 'files'
  await knowledgeStore.selectKnowledge(k.id, k.name)
  startPolling()
}

function backToList() {
  stopPolling()
  viewMode.value = 'list'
  activeKnowledgeId.value = ''
  loadKbList()
}

// ================================================================
// 新建知识库
// ================================================================
async function openCreateKbDialog() {
  createKbForm.name = ''
  createKbForm.description = ''
  createKbSelectedUsers.value = []
  createKbUserSearch.value = ''
  createKbUserPage.value = 1
  createKbDialogVisible.value = true
  try {
    await knowledgeStore.loadUserList()
  } catch {
    ElMessage.error('获取用户列表失败')
  }
}

function toggleCreateUser(userId: number) {
  const idx = createKbSelectedUsers.value.indexOf(userId)
  if (idx === -1) createKbSelectedUsers.value.push(userId)
  else createKbSelectedUsers.value.splice(idx, 1)
}

async function handleCreateKb() {
  if (!createKbForm.name.trim()) {
    ElMessage.warning('请输入知识库名称')
    return
  }
  createKbSubmitting.value = true
  try {
    await knowledgeApi.create(createKbForm.name.trim(), createKbForm.description, createKbSelectedUsers.value)
    ElMessage.success('知识库已创建')
    createKbDialogVisible.value = false
    kbPageNum.value = 1
    await loadKbList()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '创建失败')
  } finally {
    createKbSubmitting.value = false
  }
}

// ================================================================
// 重命名知识库
// ================================================================
function openRenameKbDialog(k: KnowledgeItem) {
  openMenuId.value = null
  editKbForm.id = k.id
  editKbForm.name = k.name
  editKbForm.description = k.description || ''
  editKbDialogVisible.value = true
}

async function handleRenameKb() {
  if (!editKbForm.name.trim()) {
    ElMessage.warning('请输入知识库名称')
    return
  }
  editKbSubmitting.value = true
  try {
    await knowledgeApi.update(editKbForm.id, editKbForm.name.trim(), editKbForm.description)
    ElMessage.success('已重命名')
    editKbDialogVisible.value = false
    if (activeKnowledgeId.value === editKbForm.id) {
      knowledgeStore.currentKnowledgeName = editKbForm.name.trim()
    }
    await loadKbList()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '重命名失败')
  } finally {
    editKbSubmitting.value = false
  }
}

// ================================================================
// 授权知识库
// ================================================================
async function openGrantDialog(targets: KnowledgeItem[]) {
  openMenuId.value = null
  if (targets.length === 0) return
  const target = targets[0]
  grantKbId.value = target.id
  grantKbName.value = target.name
  grantUserSearch.value = ''
  grantUserPage.value = 1
  grantSelectedUsers.value = [...(target.accept_users || [])]
  grantDialogVisible.value = true
  try {
    const [detail] = await Promise.all([
      knowledgeApi.getDetail(target.id),
      knowledgeStore.loadUserList(),
    ])
    grantSelectedUsers.value = [...(detail.accept_users || [])]
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '获取知识库详情失败')
  }
}

function toggleGrantUser(userId: number) {
  const idx = grantSelectedUsers.value.indexOf(userId)
  if (idx === -1) grantSelectedUsers.value.push(userId)
  else grantSelectedUsers.value.splice(idx, 1)
}

async function handleGrantSave() {
  grantSubmitting.value = true
  try {
    await knowledgeApi.update(grantKbId.value, undefined, undefined, grantSelectedUsers.value)
    ElMessage.success('授权已更新')
    grantDialogVisible.value = false
    await loadKbList()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '授权失败')
  } finally {
    grantSubmitting.value = false
  }
}

function handleBatchGrant() {
  const targets = knowledgeStore.knowledgeList.filter((k) => selectedKbIds.value.includes(k.id))
  if (targets.length === 0) return
  if (targets.length > 1) {
    ElMessage.info('批量授权请逐个知识库设置')
  }
  openGrantDialog([targets[0]])
  selectedKbIds.value = []
}

function handleCurrentKbGrant() {
  const target = knowledgeStore.knowledgeList.find((k) => k.id === activeKnowledgeId.value) || {
    id: activeKnowledgeId.value,
    name: knowledgeStore.currentKnowledgeName,
    description: knowledgeStore.currentKnowledgeDesc,
    accept_users: knowledgeStore.currentKnowledgeAcceptUsers,
    create_time: null,
    update_time: null,
  }
  openGrantDialog([target as KnowledgeItem])
}

// ================================================================
// 删除知识库
// ================================================================
function openDeleteKbDialog(k: KnowledgeItem) {
  openMenuId.value = null
  deleteKbTargets.value = [k]
  deleteKbDialogVisible.value = true
}

function openBatchDeleteKbDialog() {
  deleteKbTargets.value = knowledgeStore.knowledgeList.filter((k) => selectedKbIds.value.includes(k.id))
  if (deleteKbTargets.value.length === 0) return
  deleteKbDialogVisible.value = true
}

async function confirmDeleteKb() {
  if (deleteKbTargets.value.length === 0) return
  deletingKb.value = true
  const targets = [...deleteKbTargets.value]
  let success = 0
  let lastError = ''
  for (const k of targets) {
    try {
      await knowledgeApi.deleteKnowledge(k.id)
      success++
    } catch (e: any) {
      lastError = e?.response?.data?.detail || e?.message || '删除失败'
    }
  }
  deletingKb.value = false
  deleteKbDialogVisible.value = false
  deleteKbTargets.value = []
  selectedKbIds.value = []
  if (success > 0) {
    ElMessage.success(targets.length > 1 ? `已删除 ${success} 个知识库` : '知识库已删除')
    if (knowledgeStore.knowledgeList.length === success && kbPageNum.value > 1) {
      kbPageNum.value -= 1
    }
    await loadKbList()
  } else {
    ElMessage.error(lastError || '删除失败')
  }
}

// ================================================================
// 文件视图逻辑
// ================================================================
async function handleUpload(file: File) {
  try {
    await knowledgeStore.uploadFile(file)
    ElMessage.success('文件已上传，正在后台解析')
    uploadDialogVisible.value = false
    startPolling()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '上传失败')
  }
  return false
}

function handleDeleteFile(fileId: string, fileName: string) {
  deleteFileId.value = fileId
  deleteFileName.value = fileName
  deleteFileDialogVisible.value = true
}

async function confirmDeleteFile() {
  try {
    await knowledgeStore.deleteFile(deleteFileId.value)
    ElMessage.success('已删除')
    deleteFileDialogVisible.value = false
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '删除失败')
  }
}

async function handleViewChunks(file: KnowledgeFileItem) {
  chunksFileName.value = file.file_name
  chunksLoading.value = true
  chunksDialogVisible.value = true
  try {
    chunksText.value = await knowledgeStore.getFileChunks(file.id)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '获取分块失败')
    chunksDialogVisible.value = false
  } finally {
    chunksLoading.value = false
  }
}

function openSingleChunk(chunk: string, index: number) {
  activeChunkContent.value = chunk
  activeChunkIndex.value = index + 1
  showSingleChunkModal.value = true
}

// ================================================================
// 轮询
// ================================================================
function startPolling() {
  stopPolling()
  const hasProcessing = knowledgeStore.files.some((f) => f.state === 0)
  if (!hasProcessing) return
  polling.value = true
  knowledgeStore.pollFileStates()
  ;(knowledgeStore as any)._pollTimer = setInterval(async () => {
    const stillProcessing = knowledgeStore.files.some((f) => f.state === 0)
    if (!stillProcessing) {
      stopPolling()
      return
    }
    await knowledgeStore.pollFileStates()
  }, 5000)
}

function stopPolling() {
  polling.value = false
  if ((knowledgeStore as any)._pollTimer) {
    clearInterval((knowledgeStore as any)._pollTimer)
    ;(knowledgeStore as any)._pollTimer = null
  }
}

onMounted(() => {
  loadKbList()
  document.addEventListener('click', closeMenu)
})

onUnmounted(() => {
  stopPolling()
  knowledgeStore.stopPolling()
  document.removeEventListener('click', closeMenu)
})
</script>

<template>
  <DefaultLayout>
    <div class="knowledge-page" @click="closeMenu">
      <!-- ============================================================ -->
      <!-- ======================== 列表视图 ========================== -->
      <!-- ============================================================ -->
      <template v-if="viewMode === 'list'">
        <!-- 第一块：全部知识库（标题）+ 搜索 + 新增按钮 -->
        <section class="kb-head">
          <h2 class="kb-title">全部知识库</h2>
          <div class="kb-head-actions">
            <div class="search-box" :class="{ expanded: kbSearchExpanded }">
              <div class="search-input-wrap">
                <input
                  ref="kbSearchInputRef"
                  v-model="kbSearchInput"
                  type="text"
                  placeholder="搜索知识库名称"
                  :aria-hidden="!kbSearchExpanded"
                  @keyup.enter="handleKbSearch"
                  @blur="closeKbSearch"
                />
              </div>
              <button
                type="button"
                class="search-btn"
                aria-label="搜索知识库名称"
                @mousedown.prevent
                @click="toggleKbSearch"
              >
                <svg v-if="!kbSearchExpanded" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.2-3.2" />
                </svg>
                <svg v-else-if="kbSearchInput.trim()" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" @click.stop="clearKbSearch">
                  <path d="M6 6l12 12M18 6L6 18" />
                </svg>
                <svg v-else width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.2-3.2" />
                </svg>
              </button>
            </div>
            <button type="button" class="add-kb-btn" title="新增知识库" @click="openCreateKbDialog">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                <path d="M12 5v14M5 12h14" />
              </svg>
            </button>
          </div>
        </section>

        <!-- 第二块：知识库文件夹卡片列表（2列，每页8条） -->
        <section class="kb-grid-section" :class="{ 'selection-mode': selectionMode }">
          <div class="kb-grid">
            <article
              v-for="item in knowledgeStore.knowledgeList"
              :key="item.id"
              class="kb-card"
              :class="{ selected: selectedKbIds.includes(item.id) }"
              @click="openKnowledge(item)"
            >
              <!-- 卡片背景装饰：堆叠的书本 -->
              <span class="kb-card-bg" aria-hidden="true">
                <span class="kb-book kb-book-1"></span>
                <span class="kb-book kb-book-2"></span>
                <span class="kb-book kb-book-3"></span>
                <span class="kb-book kb-book-4"></span>
              </span>

              <div class="kb-check" @click.stop="toggleSelectKb(item.id)">
                <span class="check-circle" :class="{ checked: selectedKbIds.includes(item.id) }">
                  <svg v-if="selectedKbIds.includes(item.id)" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.2">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                </span>
              </div>

              <div class="kb-folder-icon">
                <svg width="40" height="40" viewBox="0 0 48 48" fill="none">
                  <path d="M6 13a4 4 0 0 1 4-4h9l4 5h15a4 4 0 0 1 4 4v17a4 4 0 0 1-4 4H10a4 4 0 0 1-4-4V13z" fill="#FFD666" stroke="#F0B429" stroke-width="1.5" />
                  <path d="M6 19h36" stroke="#F7C948" stroke-width="1.5" />
                  <path d="M14 27h20M14 33h13" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round" opacity="0.75" />
                </svg>
              </div>

              <div class="kb-card-body">
                <h3 class="kb-card-name" :title="item.name">{{ item.name }}</h3>
                <div class="kb-card-meta">
                  <span class="kb-meta-line">
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                      <path d="M14 3v5h5" />
                    </svg>
                    {{ item.file_count ?? 0 }} 个文件
                  </span>
                </div>
                <div class="kb-card-foot">
                  <span class="kb-foot-item" :title="item.creater_name || '未知创建人'">
                    {{ item.creater_name || '未知创建人' }}
                  </span>
                  <span class="kb-foot-dot"></span>
                  <span class="kb-foot-item">{{ formatDate(item.create_time) }}</span>
                </div>
              </div>

              <div class="kb-menu-wrap" @click.stop>
                <button
                  type="button"
                  class="kb-menu-btn"
                  :disabled="selectionMode"
                  title="更多操作"
                  @click.stop="toggleMenu(item.id, $event)"
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor">
                    <circle cx="5" cy="12" r="1.8" />
                    <circle cx="12" cy="12" r="1.8" />
                    <circle cx="19" cy="12" r="1.8" />
                  </svg>
                </button>
                <div v-if="openMenuId === item.id" class="kb-card-menu" @click.stop>
                  <button type="button" class="kb-card-menu-item" @click="openRenameKbDialog(item)">重命名</button>
                  <button type="button" class="kb-card-menu-item" @click="openGrantDialog([item])">授权</button>
                  <button type="button" class="kb-card-menu-item danger" @click="openDeleteKbDialog(item)">删除</button>
                </div>
              </div>
            </article>

            <!-- 骨架 -->
            <template v-if="kbLoading && knowledgeStore.knowledgeList.length === 0">
              <div v-for="i in 4" :key="`sk-${i}`" class="kb-card kb-card-skeleton">
                <el-skeleton :rows="3" animated />
              </div>
            </template>
          </div>

          <!-- 空状态 -->
          <div v-if="!kbLoading && knowledgeStore.knowledgeList.length === 0" class="kb-empty">
            <div class="empty-folder">
              <svg width="42" height="42" viewBox="0 0 48 48" fill="none">
                <path d="M6 13a4 4 0 0 1 4-4h9l4 5h15a4 4 0 0 1 4 4v17a4 4 0 0 1-4 4H10a4 4 0 0 1-4-4V13z" fill="#FFD666" stroke="#F0B429" stroke-width="1.5" />
              </svg>
            </div>
            <h3>{{ kbKeyword ? '没有找到相关知识库' : '暂无知识库' }}</h3>
            <p>{{ kbKeyword ? '换个关键词试试' : '点击右上角“+”新建一个知识库' }}</p>
          </div>
        </section>

        <!-- 第三块：分页（与首页保持一致：右侧、含总条数、仅一页时显示文本） -->
        <section v-if="!kbLoading && kbTotal > 0" class="kb-footer">
          <el-pagination
            v-if="Math.ceil(kbTotal / kbPageSize) > 1"
            v-model:current-page="kbPageNum"
            :total="kbTotal"
            :page-size="kbPageSize"
            layout="total, prev, pager, next"
            background
            @current-change="handleKbPageChange"
          />
          <span v-else class="total-text">共 {{ kbTotal }} 条</span>
        </section>

        <!-- 底部多选操作区：全选 / 删除 / 授权 -->
        <Transition name="sel-bar">
          <div v-if="selectionMode" class="selection-bar" @click.stop>
            <div class="selection-info">已选：{{ selectedKbIds.length }} 个知识库</div>
            <div class="selection-actions">
              <button type="button" class="sel-btn" @click="toggleSelectAllKb">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="3" y="3" width="18" height="18" rx="4" />
                  <polyline points="8 12 11 15 16 9" />
                </svg>
                <span>{{ allCurrentSelected ? '取消全选' : '全选' }}</span>
              </button>
              <button type="button" class="sel-btn danger" @click="openBatchDeleteKbDialog">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v6M14 11v6" />
                </svg>
                <span>删除</span>
              </button>
              <button type="button" class="sel-btn" @click="handleBatchGrant">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
                  <circle cx="9" cy="7" r="4" />
                  <path d="M19 8v6M22 11h-6" />
                </svg>
                <span>授权</span>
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
      </template>

      <!-- ============================================================ -->
      <!-- ======================== 文件视图 ========================== -->
      <!-- ============================================================ -->
      <template v-else>
        <section class="files-head">
          <div class="files-title-group">
            <button type="button" class="back-btn" title="返回知识库列表" @click="backToList">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M15 18l-6-6 6-6" />
              </svg>
            </button>
            <div class="folder-mini">
              <svg width="30" height="30" viewBox="0 0 48 48" fill="none">
                <path d="M6 13a4 4 0 0 1 4-4h9l4 5h15a4 4 0 0 1 4 4v17a4 4 0 0 1-4 4H10a4 4 0 0 1-4-4V13z" fill="#FFD666" stroke="#F0B429" stroke-width="1.5" />
              </svg>
            </div>
            <div class="files-title-text">
              <h2 class="files-title">{{ knowledgeStore.currentKnowledgeName || '知识库' }}</h2>
              <p class="files-sub">{{ knowledgeStore.files.length }} 个文件</p>
            </div>
          </div>
          <div class="files-head-actions">
            <button type="button" class="btn-secondary" @click="handleCurrentKbGrant">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
                <circle cx="9" cy="7" r="4" />
                <path d="M19 8v6M22 11h-6" />
              </svg>
              授权
            </button>
            <button type="button" class="btn-primary" @click="uploadDialogVisible = true">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M12 16V4M7 9l5-5 5 5" />
                <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
              </svg>
              上传文件
            </button>
          </div>
        </section>

        <!-- 按文件类型分类 + 搜索 + 后缀筛选器 -->
        <section class="files-toolbar">
          <div class="type-tabs">
            <button
              v-for="tab in fileTypeOptions"
              :key="tab.key"
              type="button"
              class="type-tab"
              :class="{ active: activeFilter === tab.key }"
              @click="changeFilter(tab.key)"
            >
              {{ tab.label }}
              <span class="type-count">{{ stats[tab.key as 'all' | 'text' | 'audio' | 'image'] }}</span>
            </button>
          </div>

          <div class="files-toolbar-right">
            <!-- 搜索：与首页一致的可展开搜索 -->
            <div class="search-box files-search-box" :class="{ expanded: fileSearchExpanded }">
              <div class="search-input-wrap">
                <input
                  ref="fileSearchInputRef"
                  v-model="fileSearchInput"
                  type="text"
                  placeholder="搜索文件名"
                  :aria-hidden="!fileSearchExpanded"
                  @keyup.enter="handleFileSearch"
                  @blur="closeFileSearch"
                />
              </div>
              <button
                type="button"
                class="search-btn"
                aria-label="搜索文件名"
                @mousedown.prevent
                @click="toggleFileSearch"
              >
                <svg v-if="!fileSearchExpanded" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.2-3.2" />
                </svg>
                <svg v-else-if="fileSearchInput.trim()" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" @click.stop="clearFileSearch">
                  <path d="M6 6l12 12M18 6L6 18" />
                </svg>
                <svg v-else width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
                  <circle cx="11" cy="11" r="7" />
                  <path d="m20 20-3.2-3.2" />
                </svg>
              </button>
            </div>

            <!-- 后缀筛选器 -->
            <div class="suffix-filter-wrap" @click.stop>
              <button
                type="button"
                class="suffix-filter-btn"
                :class="{ active: suffixPanelOpen, 'has-filter': selectedSuffix !== 'all' }"
                title="按后缀筛选"
                @click.stop="toggleSuffixPanel"
              >
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M3 5h18l-7 8.2V19l-4 2v-7.8L3 5z" />
                </svg>
                <span class="suffix-filter-label">{{ activeSuffixLabel }}</span>
              </button>

              <Transition name="filter-pop">
                <div v-if="suffixPanelOpen" class="suffix-panel" @click.stop>
                  <div class="suffix-panel-head">
                    <span class="suffix-panel-title">按后缀筛选</span>
                    <button
                      type="button"
                      class="suffix-reset"
                      :disabled="selectedSuffix === 'all'"
                      @click="selectSuffix('all')"
                    >
                      全部
                    </button>
                  </div>
                  <div class="suffix-panel-body">
                    <template v-if="activeFilter === 'all'">
                      <div v-if="availableSuffixes.length === 0" class="suffix-empty">当前知识库暂无文件</div>
                      <div v-for="group in groupedSuffixOptions" :key="group.key" class="suffix-group">
                        <div class="suffix-group-label">{{ group.label }}</div>
                        <div class="suffix-options">
                          <button
                            v-for="s in group.suffixes"
                            :key="s"
                            type="button"
                            class="suffix-option"
                            :class="{ selected: selectedSuffix === s }"
                            @click="selectSuffix(s)"
                          >{{ s }}</button>
                        </div>
                      </div>
                    </template>
                    <template v-else>
                      <div v-if="availableSuffixes.length === 0" class="suffix-empty">当前分类下暂无文件</div>
                      <div v-else class="suffix-options">
                        <button
                          v-for="item in availableSuffixes"
                          :key="item.suffix"
                          type="button"
                          class="suffix-option"
                          :class="{ selected: selectedSuffix === item.suffix }"
                          @click="selectSuffix(item.suffix)"
                        >{{ item.suffix }}</button>
                      </div>
                    </template>
                  </div>
                </div>
              </Transition>
            </div>
          </div>
        </section>

        <!-- 文件列表 -->
        <section class="file-list-wrap">
          <div v-if="filteredFiles.length === 0" class="kb-empty">
            <div class="empty-folder">
              <svg width="38" height="38" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
                <path d="M14 3v5h5" />
              </svg>
            </div>
            <h3>暂无文件</h3>
            <p>点击“上传文件”为该知识库添加文件</p>
          </div>

          <div v-else class="file-list">
            <div
              v-for="file in filteredFiles"
              :key="file.id"
              class="file-row"
              :class="{ expanded: expandedErrorId === file.id }"
            >
              <div class="file-type-icon" :class="`ft-${getTypeClass(file.type)}`">
                {{ getTypeLabel(file.type) }}
              </div>
              <div class="file-info">
                <div class="file-name" :title="file.file_name">
                  <span class="file-name-text">{{ file.file_name }}</span>
                  <span v-if="resolveFileSuffix(file)" class="file-suffix-tag">{{ resolveFileSuffix(file) }}</span>
                </div>
                <div class="file-meta">
                  <span class="file-meta-item">{{ formatDate(file.create_time) }}</span>
                  <span v-if="file.chunks_counts" class="file-meta-item">{{ file.chunks_counts }} 个分块</span>
                </div>
                <div v-if="getStatusInfo(file).type === 'error' && file.fail_reason && expandedErrorId === file.id" class="error-detail">
                  <strong>错误原因：</strong>{{ file.fail_reason }}
                </div>
              </div>
              <button
                type="button"
                class="status-pill"
                :class="`st-${getStatusInfo(file).type}`"
                @click="getStatusInfo(file).type === 'error' && toggleError(file.id)"
              >
                <span class="status-dot"></span>
                {{ getStatusInfo(file).label }}
              </button>
              <div class="file-actions">
                <button
                  v-if="getStatusInfo(file).type === 'complete'"
                  type="button"
                  class="file-action-btn"
                  title="查看分块"
                  @click="handleViewChunks(file)"
                >
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z" />
                    <circle cx="12" cy="12" r="3" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="file-action-btn danger"
                  title="删除文件"
                  @click="handleDeleteFile(file.id, file.file_name)"
                >
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <path d="M4 7h16M9 7V4h6v3M7 7l1 13h8l1-13M10 11v6M14 11v6" />
                  </svg>
                </button>
              </div>
            </div>
          </div>
        </section>
      </template>

      <!-- ============================================================ -->
      <!-- ======================== 弹窗区域 ========================== -->
      <!-- ============================================================ -->

      <!-- 新建知识库 -->
      <div v-if="createKbDialogVisible" class="modal-overlay" @click.self="createKbDialogVisible = false">
        <div class="modal">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">新建知识库</h2>
              <p class="modal-subtitle">创建一个新的知识库并设置访问权限</p>
            </div>
            <button class="modal-close" @click="createKbDialogVisible = false">✕</button>
          </div>
          <div class="modal-body">
            <div class="form-group">
              <label class="form-label">知识库名称</label>
              <input v-model="createKbForm.name" class="form-input" placeholder="输入知识库名称，如：用户调研报告" />
            </div>
            <div class="form-group">
              <label class="form-label">描述（可选）</label>
              <textarea v-model="createKbForm.description" class="form-input form-textarea" placeholder="描述这个知识库的用途和内容..."></textarea>
            </div>
            <div class="grant-section">
              <label class="form-label">授权用户（可选）</label>
              <div class="grant-search">
                <input v-model="createKbUserSearch" type="text" placeholder="搜索用户名..." />
              </div>
              <div class="grant-selected-count">已选 {{ createKbSelectedUsers.length }} 个用户</div>
              <div class="grant-user-list">
                <div
                  v-for="user in createPagedUsers.items"
                  :key="user.id"
                  class="grant-user-item"
                  :class="{ selected: createKbSelectedUsers.includes(user.id) }"
                  @click="toggleCreateUser(user.id)"
                >
                  <div class="grant-user-checkbox">
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="3.5"><path d="M20 6L9 17l-5-5" /></svg>
                  </div>
                  <div class="grant-user-avatar">{{ (user.username || '?').charAt(0) }}</div>
                  <div class="grant-user-name">{{ user.username }}</div>
                </div>
                <div v-if="createPagedUsers.items.length === 0" class="grant-empty">无匹配用户</div>
              </div>
              <div class="grant-pagination" v-if="createPagedUsers.pages > 1">
                <button class="grant-pagination-btn" :disabled="createKbUserPage <= 1" @click="createKbUserPage--">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M15 18l-6-6 6-6" /></svg>
                </button>
                <span class="grant-pagination-text">{{ createKbUserPage }} / {{ createPagedUsers.pages }}</span>
                <button class="grant-pagination-btn" :disabled="createKbUserPage >= createPagedUsers.pages" @click="createKbUserPage++">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M9 18l6-6-6-6" /></svg>
                </button>
              </div>
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn-secondary" @click="createKbDialogVisible = false">取消</button>
            <button class="btn-primary" :disabled="createKbSubmitting" @click="handleCreateKb">
              {{ createKbSubmitting ? '创建中...' : '确认创建' }}
            </button>
          </div>
        </div>
      </div>

      <!-- 重命名知识库 -->
      <div v-if="editKbDialogVisible" class="modal-overlay" @click.self="editKbDialogVisible = false">
        <div class="modal modal-sm">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">重命名知识库</h2>
              <p class="modal-subtitle">修改知识库名称与描述</p>
            </div>
            <button class="modal-close" @click="editKbDialogVisible = false">✕</button>
          </div>
          <div class="modal-body">
            <div class="form-group">
              <label class="form-label">知识库名称</label>
              <input v-model="editKbForm.name" class="form-input" placeholder="输入知识库名称" />
            </div>
            <div class="form-group">
              <label class="form-label">描述</label>
              <textarea v-model="editKbForm.description" class="form-input form-textarea" placeholder="描述这个知识库的用途和内容..."></textarea>
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn-secondary" @click="editKbDialogVisible = false">取消</button>
            <button class="btn-primary" :disabled="editKbSubmitting" @click="handleRenameKb">
              {{ editKbSubmitting ? '保存中...' : '保存' }}
            </button>
          </div>
        </div>
      </div>

      <!-- 授权弹窗 -->
      <div v-if="grantDialogVisible" class="modal-overlay" @click.self="grantDialogVisible = false">
        <div class="modal">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">授权知识库</h2>
              <p class="modal-subtitle">为「{{ grantKbName }}」设置可访问的用户</p>
            </div>
            <button class="modal-close" @click="grantDialogVisible = false">✕</button>
          </div>
          <div class="modal-body">
            <div class="grant-search">
              <input v-model="grantUserSearch" type="text" placeholder="搜索用户名..." />
            </div>
            <div class="grant-selected-count">已选 {{ grantSelectedUsers.length }} 个用户</div>
            <div class="grant-user-list">
              <div
                v-for="user in grantPagedUsers.items"
                :key="user.id"
                class="grant-user-item"
                :class="{ selected: grantSelectedUsers.includes(user.id) }"
                @click="toggleGrantUser(user.id)"
              >
                <div class="grant-user-checkbox">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="3.5"><path d="M20 6L9 17l-5-5" /></svg>
                </div>
                <div class="grant-user-avatar">{{ (user.username || '?').charAt(0) }}</div>
                <div class="grant-user-name">{{ user.username }}</div>
              </div>
              <div v-if="grantPagedUsers.items.length === 0" class="grant-empty">无匹配用户</div>
            </div>
            <div class="grant-pagination" v-if="grantPagedUsers.pages > 1">
              <button class="grant-pagination-btn" :disabled="grantUserPage <= 1" @click="grantUserPage--">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M15 18l-6-6 6-6" /></svg>
              </button>
              <span class="grant-pagination-text">{{ grantUserPage }} / {{ grantPagedUsers.pages }}</span>
              <button class="grant-pagination-btn" :disabled="grantUserPage >= grantPagedUsers.pages" @click="grantUserPage++">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M9 18l6-6-6-6" /></svg>
              </button>
            </div>
          </div>
          <div class="modal-footer">
            <button class="btn-secondary" @click="grantDialogVisible = false">取消</button>
            <button class="btn-primary" :disabled="grantSubmitting" @click="handleGrantSave">
              {{ grantSubmitting ? '保存中...' : '保存授权' }}
            </button>
          </div>
        </div>
      </div>

      <!-- 删除知识库确认 -->
      <div v-if="deleteKbDialogVisible" class="modal-overlay" @click.self="deleteKbDialogVisible = false">
        <div class="modal modal-sm">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">删除知识库</h2>
              <p class="modal-subtitle">此操作不可恢复，请确认</p>
            </div>
            <button class="modal-close" @click="deleteKbDialogVisible = false">✕</button>
          </div>
          <div class="modal-body">
            <p v-if="deleteKbTargets.length === 1" class="delete-desc">
              确定要删除知识库「<span class="delete-name">{{ deleteKbTargets[0].name }}</span>」吗？该知识库及其所有文件将被永久删除。
            </p>
            <p v-else class="delete-desc">
              确定要删除选中的 <span class="delete-name">{{ deleteKbTargets.length }}</span> 个知识库吗？其中的所有文件将被永久删除。
            </p>
          </div>
          <div class="modal-footer">
            <button class="btn-secondary" @click="deleteKbDialogVisible = false">取消</button>
            <button class="btn-danger" :disabled="deletingKb" @click="confirmDeleteKb">
              {{ deletingKb ? '删除中...' : '确认删除' }}
            </button>
          </div>
        </div>
      </div>

      <!-- 删除文件确认 -->
      <div v-if="deleteFileDialogVisible" class="modal-overlay" @click.self="deleteFileDialogVisible = false">
        <div class="modal modal-sm">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">删除文件</h2>
              <p class="modal-subtitle">此操作不可恢复，请确认</p>
            </div>
            <button class="modal-close" @click="deleteFileDialogVisible = false">✕</button>
          </div>
          <div class="modal-body">
            <p class="delete-desc">
              确定要删除文件「<span class="delete-name">{{ deleteFileName }}</span>」吗？该文件及其向量数据将被永久删除。
            </p>
          </div>
          <div class="modal-footer">
            <button class="btn-secondary" @click="deleteFileDialogVisible = false">取消</button>
            <button class="btn-danger" @click="confirmDeleteFile">确认删除</button>
          </div>
        </div>
      </div>

      <!-- 上传文件 -->
      <div v-if="uploadDialogVisible" class="modal-overlay" @click.self="uploadDialogVisible = false">
        <div class="modal">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">上传知识文件</h2>
              <p class="modal-subtitle">上传到「{{ knowledgeStore.currentKnowledgeName }}」</p>
            </div>
            <button class="modal-close" @click="uploadDialogVisible = false">✕</button>
          </div>
          <div class="modal-body">
            <el-upload
              :show-file-list="false"
              :before-upload="handleUpload"
              drag
              class="dialog-upload-zone"
            >
              <div class="upload-icon">
                <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
                  <path d="M12 16V4M7 9l5-5 5 5" />
                  <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
                </svg>
              </div>
              <div class="upload-text">点击或拖拽文件到此处</div>
              <div class="upload-hint">支持 .pdf .docx .txt .md .mp3 .wav .jpg .png .mp4 等格式<br />最大 100MB</div>
            </el-upload>
          </div>
          <div class="modal-footer">
            <button class="btn-secondary" @click="uploadDialogVisible = false">取消</button>
          </div>
        </div>
      </div>

      <!-- 切片列表弹窗 -->
      <el-dialog
        v-model="chunksDialogVisible"
        :title="`文档切片列表 - ${chunksFileName}`"
        width="75%"
        class="fixed-chunk-dialog"
        append-to-body
        align-center
      >
        <div class="chunk-grid-container" v-loading="chunksLoading">
          <el-empty v-if="!chunksLoading && chunksText.length === 0" description="暂无切片数据" />
          <div v-else class="chunk-grid">
            <div v-for="(chunk, index) in chunksText" :key="index" class="chunk-card">
              <div class="chunk-card-head">
                <span class="fragment-title">片段 {{ index + 1 }}</span>
                <span class="chunk-meta">{{ chunk?.length ?? 0 }} 个字符</span>
              </div>
              <div class="chunk-body">{{ chunk }}</div>
              <button type="button" class="chunk-view-btn" @click="openSingleChunk(chunk, index)">查看详情</button>
            </div>
          </div>
        </div>
        <template #footer>
          <div class="dialog-footer">
            <button type="button" class="btn-secondary" @click="chunksDialogVisible = false">关闭列表</button>
          </div>
        </template>
      </el-dialog>

      <!-- 单个切片详情弹窗 -->
      <el-dialog v-model="showSingleChunkModal" :title="`片段 ${activeChunkIndex} 详情`" width="600px" append-to-body align-center>
        <div class="single-chunk-content">{{ activeChunkContent }}</div>
        <template #footer>
          <div class="dialog-footer">
            <button type="button" class="btn-secondary" @click="showSingleChunkModal = false">关闭</button>
          </div>
        </template>
      </el-dialog>
    </div>
  </DefaultLayout>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.knowledge-page {
  max-width: 1080px;
  margin: 0 auto;
  padding: 28px 32px 120px;
  position: relative;
}

// ============================================================
// 列表视图：标题 + 搜索 + 新增
// ============================================================
.kb-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}

.kb-title {
  font-family: var(--font-body);
  font-size: 18px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.kb-head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

// 可展开搜索框：与首页一致，默认仅显示圆形图标按钮，点击后向左展开输入框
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

.add-kb-btn {
  width: 38px;
  height: 38px;
  border-radius: 50%;
  border: 1px solid var(--color-stone-300);
  background: #FFFFFF;
  color: var(--color-stone-700);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all var(--transition-fast);
  flex-shrink: 0;

  &:hover {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
    color: #FFFFFF;
  }
}

// ============================================================
// 知识库文件夹卡片
// ============================================================
.kb-grid-section {
  position: relative;
  min-height: 200px;
}

.kb-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.kb-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: 14px;
  min-height: 118px;
  padding: 20px 18px 18px 14px;
  background: linear-gradient(135deg, #FFFFFF 0%, #F2F7FF 55%, #E4EFFC 100%);
  border: 1px solid #DCE8F8;
  border-radius: var(--radius-xl);
  box-shadow: 0 2px 6px rgba(16, 18, 22, 0.04);
  cursor: pointer;
  transition: all var(--transition-fast);
  overflow: hidden;
  isolation: isolate;

  &:hover {
    border-color: #C5D8F2;
    box-shadow: 0 10px 22px rgba(16, 18, 22, 0.10);
    transform: translateY(-2px);
  }

  &.selected {
    border-color: var(--color-stone-500);
    box-shadow: 0 6px 16px rgba(16, 18, 22, 0.10);
  }
}

.kb-card-skeleton {
  cursor: default;
  min-height: 132px;

  &:hover {
    box-shadow: 0 2px 6px rgba(16, 18, 22, 0.04);
    transform: none;
  }
}

// ---------------- 卡片背景：堆叠的书本 ----------------
.kb-card-bg {
  position: absolute;
  right: -4px;
  bottom: -6px;
  width: 150px;
  height: 112px;
  z-index: 0;
  pointer-events: none;
  opacity: 0.95;

  &::before {
    content: '';
    position: absolute;
    right: 10px;
    top: 2px;
    width: 104px;
    height: 104px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(75, 127, 227, 0.16) 0%, rgba(75, 127, 227, 0) 68%);
  }
}

.kb-book {
  position: absolute;
  right: 0;
  height: 18px;
  border-radius: 4px;
  box-sizing: border-box;
  border: 1px solid #D6E2F4;
  background: #FFFFFF;
  box-shadow: 0 4px 8px rgba(16, 18, 22, 0.08);
  overflow: hidden;

  // 书脊
  &::before {
    content: '';
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: 7px;
    background: #8FB4EE;
  }

  // 书页横线
  &::after {
    content: '';
    position: absolute;
    left: 13px;
    right: 9px;
    top: 50%;
    height: 5px;
    transform: translateY(-50%);
    background: repeating-linear-gradient(
      to bottom,
      #E7EAEE 0,
      #E7EAEE 1px,
      transparent 1px,
      transparent 3px
    );
    border-radius: 1px;
  }
}

.kb-book-1 {
  width: 78px;
  bottom: 0;
  right: 2px;
  transform: rotate(-2deg);
  background: #EAF2FD;

  &::before { background: #6E9BE8; }
}

.kb-book-2 {
  width: 96px;
  bottom: 16px;
  right: 0;
  transform: rotate(1.5deg);
  background: #FFFFFF;

  &::before { background: #8FB4EE; }
}

.kb-book-3 {
  width: 84px;
  bottom: 32px;
  right: 6px;
  transform: rotate(-1deg);
  background: #F3F8FF;

  &::before { background: #7BA6EC; }
}

.kb-book-4 {
  width: 66px;
  bottom: 48px;
  right: 14px;
  transform: rotate(4deg);
  background: #FFFFFF;
  height: 16px;

  &::before { background: #4B7FE3; width: 6px; }
}

.kb-card:hover .kb-card-bg {
  opacity: 1;
}

// 左侧圆形 checkbox：与卡片垂直居中，选中/悬停/多选时显示
.kb-check {
  position: relative;
  z-index: 2;
  width: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  opacity: 0;
  transition: opacity var(--transition-fast);
}

.kb-card:hover .kb-check,
.selection-mode .kb-card .kb-check {
  opacity: 1;
}

.check-circle {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 1.5px solid #B9BFC7;
  background: #FFFFFF;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #FFFFFF;
  transition: all var(--transition-fast);

  &:hover { border-color: var(--color-stone-500); }

  &.checked {
    background: var(--color-stone-900);
    border-color: var(--color-stone-900);
  }
}

.kb-folder-icon {
  position: relative;
  z-index: 2;
  width: 52px;
  height: 52px;
  border-radius: 14px;
  background: #FFF6DE;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.kb-card-body {
  position: relative;
  z-index: 2;
  flex: 1;
  min-width: 0;
}

.kb-card-name {
  font-family: var(--font-body);
  font-size: 16px;
  font-weight: 600;
  color: var(--color-stone-800);
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  padding-right: 24px;
}

.kb-card-meta {
  margin-top: 6px;
}

.kb-meta-line {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 13px;
  color: var(--color-stone-500);
}

.kb-card-foot {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-top: 8px;
  font-size: 13px;
  color: var(--color-stone-400);
  min-width: 0;
}

.kb-foot-item {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 90px;
}

.kb-foot-dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: var(--color-stone-300);
  flex-shrink: 0;
}

.kb-menu-wrap {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 3;
  opacity: 0;
  transition: opacity var(--transition-fast);
}

.kb-card:hover .kb-menu-wrap {
  opacity: 1;
}

.selection-mode .kb-menu-wrap {
  opacity: 0;
  pointer-events: none;
}

.kb-menu-btn {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--color-stone-500);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s;

  &:hover:not(:disabled) {
    background: var(--color-stone-100);
    border-color: var(--color-stone-200);
    color: var(--color-stone-800);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.4;
  }
}

.kb-card-menu {
  position: absolute;
  top: 36px;
  right: 0;
  z-index: 20;
  min-width: 112px;
  padding: 6px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.kb-card-menu-item {
  padding: 8px 12px;
  border: none;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  font-size: 14px;
  color: var(--color-stone-700);
  font-family: var(--font-body);
  cursor: pointer;
  transition: background 0.15s;

  &:hover { background: var(--color-stone-100); }

  &.danger {
    color: var(--color-error);
    &:hover { background: #FEF2F2; }
  }
}

.kb-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  margin-top: 20px;
  padding: 0 4px;
}

.total-text {
  font-size: 14px;
  color: var(--color-stone-500);
}

// ============================================================
// 空状态
// ============================================================
.kb-empty {
  text-align: center;
  padding: 56px 20px;
  color: var(--color-stone-400);
}

.empty-folder {
  width: 72px;
  height: 72px;
  margin: 0 auto 14px;
  border-radius: 20px;
  background: #FFF6DE;
  display: flex;
  align-items: center;
  justify-content: center;
}

.kb-empty h3 {
  font-family: var(--font-body);
  font-size: 16px;
  font-weight: 600;
  color: var(--color-stone-600);
  margin-bottom: 6px;
}

.kb-empty p {
  font-size: 14px;
}

// ============================================================
// 文件视图
// ============================================================
.files-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}

.files-title-group {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.back-btn {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  border: 1px solid var(--color-stone-200);
  background: #FFFFFF;
  color: var(--color-stone-600);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: all 0.15s;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }
}

.folder-mini {
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: #FFF6DE;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.files-title-text {
  min-width: 0;
}

.files-title {
  font-family: var(--font-body);
  font-size: 18px;
  font-weight: 700;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.files-sub {
  font-size: 13px;
  color: var(--color-stone-500);
  margin-top: 2px;
}

.files-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.files-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.type-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border-radius: 12px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
}

.type-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 14px;
  border: none;
  border-radius: 9px;
  background: transparent;
  color: var(--color-stone-500);
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;

  &:hover { color: var(--color-stone-800); }

  &.active {
    background: var(--color-stone-900);
    color: #FFFFFF;
    font-weight: 600;

    .type-count {
      color: rgba(255, 255, 255, 0.7);
    }
  }
}

.type-count {
  font-size: 12px;
  color: var(--color-stone-400);
}

.files-toolbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
}

// ---------------- 后缀筛选器 ----------------
.suffix-filter-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.suffix-filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 40px;
  padding: 0 14px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.2s ease, color 0.2s ease, border-color 0.2s ease;

  svg { flex-shrink: 0; }

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-900);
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

.suffix-filter-label {
  max-width: 96px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.suffix-panel {
  position: absolute;
  top: 48px;
  right: 0;
  z-index: 120;
  width: 320px;
  max-width: calc(100vw - 32px);
  max-height: 380px;
  display: flex;
  flex-direction: column;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: 16px;
  box-shadow: var(--shadow-xl);
  overflow: hidden;
}

.suffix-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px 10px;
  border-bottom: 1px solid var(--color-stone-100);
  flex-shrink: 0;
}

.suffix-panel-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.suffix-reset {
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

.suffix-panel-body {
  padding: 12px 16px 16px;
  overflow-y: auto;
}

.suffix-empty {
  text-align: center;
  padding: 24px 8px;
  font-size: 13px;
  color: var(--color-stone-400);
}

.suffix-group {
  & + & {
    margin-top: 14px;
  }
}

.suffix-group-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-stone-400);
  margin-bottom: 8px;
  letter-spacing: 0.02em;
}

.suffix-options {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.suffix-option {
  padding: 5px 12px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  font-size: 13px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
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

.file-list-wrap {
  min-height: 200px;
}

.file-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.file-row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 14px 18px;
  background: #FFFFFF;
  border: 1px solid transparent;
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-sm);
  transition: all var(--transition-fast);
  flex-wrap: wrap;

  &:hover {
    box-shadow: var(--shadow-md);
  }
}

.file-type-icon {
  width: 42px;
  height: 42px;
  border-radius: 11px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 600;
  flex-shrink: 0;
  background: var(--color-stone-100);
  color: var(--color-stone-600);

  &.ft-audio { background: #F5F6F8; color: #B45309; }
  &.ft-image { background: #F5F6F8; color: #1D4ED8; }
}

.file-info {
  flex: 1;
  min-width: 0;
}

.file-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
  color: var(--color-stone-800);
  min-width: 0;
}

.file-name-text {
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.file-suffix-tag {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--color-stone-100);
  color: var(--color-stone-600);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
  text-transform: uppercase;
}

.file-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 4px;
  font-size: 13px;
  color: var(--color-stone-400);
}

.file-meta-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.error-detail {
  width: 100%;
  margin-top: 8px;
  padding: 8px 12px;
  background: #FEF2F2;
  border: 1px solid #FECACA;
  border-radius: 8px;
  font-size: 13px;
  color: #991B1B;
  line-height: 1.5;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  border: none;
  border-radius: 20px;
  font-size: 12px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: default;
  white-space: nowrap;

  .status-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
  }

  &.st-complete {
    background: #ECFDF5;
    color: #065F46;
    .status-dot { background: var(--color-success); }
  }

  &.st-processing,
  &.st-pending {
    background: #FFFBEB;
    color: #B45309;
    .status-dot { background: var(--color-warning); animation: pulse 1.5s infinite; }
  }

  &.st-error {
    background: #FEF2F2;
    color: #991B1B;
    cursor: pointer;
    .status-dot { background: var(--color-error); }
  }
}

@keyframes pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

.file-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.file-action-btn {
  width: 32px;
  height: 32px;
  border: 1px solid var(--color-stone-200);
  border-radius: 9px;
  background: #FFFFFF;
  color: var(--color-stone-500);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.15s;

  &:hover {
    background: var(--color-stone-100);
    color: var(--color-stone-800);
  }

  &.danger:hover {
    background: #FEF2F2;
    border-color: #FECACA;
    color: var(--color-error);
  }
}

// ============================================================
// 底部多选操作区
// ============================================================
.selection-bar {
  position: fixed;
  left: calc(244px + (100vw - 252px - 1080px) / 2 + 32px);
  bottom: 22px;
  width: min(1016px, calc(100vw - 252px - 64px));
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
// 按钮与弹窗
// ============================================================
.btn-primary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 18px;
  border: none;
  border-radius: 10px;
  background: var(--color-stone-800);
  color: #FFFFFF;
  font-size: 14px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;
  white-space: nowrap;

  &:hover:not(:disabled) { background: var(--color-stone-900); }
  &:disabled { opacity: 0.5; cursor: not-allowed; }
}

.btn-secondary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 18px;
  border: 1px solid var(--color-stone-200);
  border-radius: 10px;
  background: #FFFFFF;
  color: var(--color-stone-700);
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;
  white-space: nowrap;

  &:hover {
    background: var(--color-stone-50);
    border-color: var(--color-stone-300);
  }
}

.btn-danger {
  padding: 9px 22px;
  border: none;
  border-radius: 10px;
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
  max-width: 500px;
  max-height: 88vh;
  display: flex;
  flex-direction: column;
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
  overflow-y: auto;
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

.form-textarea {
  resize: vertical;
  min-height: 76px;
}

.modal-footer {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
  padding: 14px 24px;
  border-top: 1px solid var(--color-stone-100);
  background: var(--color-stone-50);
  flex-shrink: 0;
}

.delete-desc {
  font-size: 15px;
  color: var(--color-stone-600);
  line-height: 1.7;
}

.delete-name {
  font-weight: 600;
  color: var(--color-stone-800);
}

// ============================================================
// 授权用户区域
// ============================================================
.grant-section {
  border-top: 1px solid var(--color-stone-200);
  padding-top: 14px;
  margin-top: 12px;
}

.grant-search {
  display: flex;
  align-items: center;
  padding: 8px 12px;
  border: 1px solid var(--color-stone-200);
  border-radius: 10px;
  background: var(--color-stone-50);
  margin-bottom: 8px;

  input {
    flex: 1;
    border: none;
    background: transparent;
    font-size: 13px;
    color: var(--color-stone-800);
    outline: none;

    &::placeholder { color: var(--color-stone-400); }
  }
}

.grant-selected-count {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-stone-600);
  margin-bottom: 6px;
}

.grant-user-list {
  max-height: 170px;
  overflow-y: auto;
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  padding: 4px;
  min-height: 96px;
}

.grant-user-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 9px;
  cursor: pointer;
  transition: all 0.15s;

  &:hover { background: var(--color-stone-50); }
  &.selected { background: var(--color-stone-100); }
}

.grant-user-checkbox {
  width: 18px;
  height: 18px;
  border: 1.5px solid var(--color-stone-300);
  border-radius: 5px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: #FFFFFF;
  transition: all 0.15s;

  svg { opacity: 0; transition: opacity 0.15s; }
}

.grant-user-item.selected .grant-user-checkbox {
  background: var(--color-stone-900);
  border-color: var(--color-stone-900);

  svg { opacity: 1; }
}

.grant-user-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--color-stone-100);
  border: 1px solid var(--color-stone-200);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 600;
  color: var(--color-stone-600);
  flex-shrink: 0;
}

.grant-user-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-stone-800);
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.grant-empty {
  text-align: center;
  padding: 20px;
  color: var(--color-stone-400);
  font-size: 13px;
}

.grant-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding-top: 8px;
}

.grant-pagination-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: 1px solid var(--color-stone-200);
  border-radius: 8px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  cursor: pointer;
  transition: all 0.15s;

  &:hover:not(:disabled) { background: var(--color-stone-50); }
  &:disabled { opacity: 0.4; cursor: not-allowed; }
}

.grant-pagination-text {
  font-size: 12px;
  color: var(--color-stone-500);
  padding: 0 8px;
  white-space: nowrap;
}

// ============================================================
// 上传区域 & 切片弹窗
// ============================================================
.dialog-upload-zone {
  :deep(.el-upload-dragger) {
    border: 2px dashed var(--color-stone-300);
    border-radius: var(--radius-xl);
    padding: 32px;
    text-align: center;
    background: var(--color-stone-50);
    transition: all 0.2s;

    &:hover {
      border-color: var(--color-stone-500);
      background: var(--color-stone-100);
    }
  }
}

.upload-icon {
  margin-bottom: 8px;
  color: var(--color-stone-500);
  display: flex;
  justify-content: center;
}

.upload-text {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-stone-700);
  margin-bottom: 4px;
}

.upload-hint {
  font-size: 13px;
  color: var(--color-stone-400);
  line-height: 1.6;
}

.chunk-grid-container {
  max-height: 70vh;
  overflow-y: auto;
  min-height: 320px;
}

.chunk-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
  padding: 6px 0;
}

.chunk-card {
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: var(--radius-lg);
  padding: 16px;
  display: flex;
  flex-direction: column;
  transition: all 0.2s;

  &:hover {
    border-color: var(--color-stone-300);
    box-shadow: var(--shadow-md);
  }
}

.chunk-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.fragment-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-stone-800);
}

.chunk-meta {
  font-size: 13px;
  color: var(--color-stone-400);
}

.chunk-body {
  flex: 1;
  font-size: 14px;
  line-height: 1.6;
  color: var(--color-stone-700);
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 5;
  -webkit-box-orient: vertical;
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--color-stone-50);
  padding: 10px 12px;
  border-radius: 10px;
  margin-bottom: 10px;
  min-height: 80px;
}

.chunk-view-btn {
  width: 100%;
  padding: 8px;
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
    background: var(--color-stone-100);
    color: var(--color-stone-900);
  }
}

.single-chunk-content {
  max-height: 60vh;
  overflow-y: auto;
  font-size: 15px;
  line-height: 1.8;
  color: var(--color-stone-800);
  white-space: pre-wrap;
  word-break: break-all;
  padding: 16px;
  background: var(--color-stone-50);
  border-radius: 10px;
  border: 1px solid var(--color-stone-200);
}

.dialog-footer {
  display: flex;
  justify-content: center;
}

:deep(.el-dialog) {
  border-radius: 18px;
}

// ============================================================
// 响应式
// ============================================================
@include respond-to(lg) {
  .kb-grid {
    grid-template-columns: repeat(2, 1fr);
  }

  .selection-bar {
    left: 24px;
    right: 24px;
    width: auto;
  }
}

@include respond-to(md) {
  .knowledge-page {
    padding: 22px 20px 120px;
  }

  .selection-bar {
    left: 20px;
    right: 20px;
    width: auto;
  }
}

@include respond-to(sm) {
  .knowledge-page {
    padding: 16px 14px 110px;
  }

  .kb-head {
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
  }

  .kb-head-actions {
    width: 100%;
  }

  .kb-head-actions .search-box.expanded {
    flex: 1;

    .search-input-wrap { width: auto; flex: 1; }
  }

  .kb-grid {
    grid-template-columns: 1fr;
    gap: 12px;
  }

  .kb-card {
    padding: 14px 12px 14px 10px;
    min-height: 104px;
  }

  .kb-check,
  .kb-menu-wrap {
    opacity: 1;
  }

  .kb-folder-icon {
    width: 44px;
    height: 44px;
  }

  .kb-card-bg {
    width: 112px;
    height: 86px;
    right: -10px;
    bottom: -10px;

    .kb-book {
      height: 14px;
    }

    .kb-book-1 { width: 58px; }
    .kb-book-2 { width: 72px; bottom: 12px; }
    .kb-book-3 { width: 62px; bottom: 24px; }
    .kb-book-4 { width: 48px; bottom: 36px; height: 12px; }
  }

  .files-head {
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
  }

  .files-head-actions {
    justify-content: flex-end;
  }

  .files-toolbar {
    flex-direction: column;
    align-items: stretch;
  }

  .files-toolbar-right {
    justify-content: flex-end;
    flex-wrap: wrap;
  }

  .type-tabs {
    overflow-x: auto;
    @include scroll-x;
  }

  .files-search-box.expanded {
    .search-input-wrap { width: 150px; }
  }

  .suffix-filter-label {
    max-width: 72px;
  }

  .suffix-panel {
    width: min(320px, calc(100vw - 28px));
    right: -4px;
  }

  .file-row {
    gap: 10px;
    padding: 12px;
  }

  .file-actions {
    width: 100%;
    justify-content: flex-end;
  }

  .chunk-grid {
    grid-template-columns: 1fr;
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
