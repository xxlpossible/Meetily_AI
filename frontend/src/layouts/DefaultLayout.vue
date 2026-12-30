<script setup lang="ts">
// 默认布局：左侧用户中心卡片 + 功能导航 + 最近会议 / 右侧显示内容；移动端使用底部 Tab
import { ref, computed, watch } from 'vue'
import { useAuthStore, useMeetingStore } from '@/stores'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { meetingApi } from '@/api'
import { MeetingStatus } from '@/api/types'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import defaultAvatarUrl from '@/assets/default-avatar.png'

const auth = useAuthStore()
const meetingStore = useMeetingStore()
const router = useRouter()
const route = useRoute()

// 登录用户变化时（首次解析出 userId / 切换账号）按用户隔离重新加载最近会议
watch(
  () => auth.userId,
  () => {
    meetingStore.syncRecentMeetingsOwner()
  },
  { immediate: true }
)

const navItems = [
  { name: 'dashboard', label: '首页', icon: 'HomeFilled' },
  { name: 'knowledge', label: '知识库', icon: 'FolderOpened' },
  { name: 'chat', label: '对话', icon: 'ChatDotRound' },
]

// 移动端底部 Tab 按钮
const tabItems = [
  { name: 'dashboard', label: '首页', icon: 'HomeFilled' },
  { name: 'knowledge', label: '知识库', icon: 'FolderOpened' },
  { name: 'chat', label: '对话', icon: 'ChatDotRound' },
  { name: 'profile', label: '我的', icon: 'User' },
]

const showLogoutConfirm = ref(false)
const recentNavigatingId = ref<string | null>(null)

const displayPhone = computed(() => auth.phoneMasked || '未绑定手机号')

const activeNav = computed(() => {
  const name = route.name?.toString() || ''
  if (name.startsWith('knowledge')) return 'knowledge'
  if (name.startsWith('chat')) return 'chat'
  if (name.startsWith('profile')) return 'profile'
  // 会议详情 / 会议室：高亮由左侧「最近会议」标签体现，功能导航不选中
  if (name === 'meeting-room' || name === 'meeting-detail') return ''
  return 'dashboard'
})

// 当前路由对应的会议 ID（用于高亮最近会议标签）
const activeMeetingId = computed(() => {
  const name = route.name?.toString() || ''
  if (name === 'meeting-room' || name === 'meeting-detail') {
    return route.params.meetingId?.toString() || ''
  }
  return ''
})

function handleLogout() {
  showLogoutConfirm.value = true
}

function confirmLogout() {
  showLogoutConfirm.value = false
  auth.logout()
  meetingStore.clearRecentMeetings()
  router.push('/login')
}

function handleNavClick(item: { name: string }) {
  router.push({ name: item.name })
}

function handleTabClick(item: { name: string }) {
  router.push({ name: item.name })
}

/** 点击最近会议快捷入口：进行中回到会议室，其余进入会议详情 */
async function openRecentMeeting(meetingId: string) {
  if (recentNavigatingId.value) return
  recentNavigatingId.value = meetingId
  try {
    let target = `/meeting/detail/${meetingId}`
    try {
      const list = await meetingApi.getStatus([meetingId])
      const item = list.find((s) => s.meeting_id === meetingId)
      if (item && item.status === MeetingStatus.ACTIVE) {
        target = `/meeting/room/${meetingId}`
      }
    } catch {
      // 状态查询失败时回退到详情页
    }
    if (route.path !== target) {
      await router.push(target)
    }
  } catch (e: any) {
    ElMessage.error(e?.message || '打开会议失败')
  } finally {
    recentNavigatingId.value = null
  }
}
</script>

<template>
  <div class="default-layout">
    <!-- 左侧区块：用户中心卡片 + 功能导航 -->
    <aside class="left-rail">
      <div class="user-card" :class="{ active: activeNav === 'profile' }" @click="router.push('/profile')">
        <div class="user-avatar-wrap">
          <img :src="auth.avatar || defaultAvatarUrl" class="user-avatar-img" alt="头像" />
        </div>
        <div class="user-card-info">
          <div class="user-name">{{ auth.username || '未登录用户' }}</div>
          <div class="user-phone">{{ displayPhone }}</div>
        </div>
        <el-icon class="user-card-arrow"><ArrowRight /></el-icon>
      </div>

      <nav class="side-nav">
        <div class="side-nav-label">功能</div>
        <button
          v-for="item in navItems"
          :key="item.name"
          class="side-nav-btn"
          :class="{ active: activeNav === item.name }"
          @click="handleNavClick(item)"
        >
          <el-icon :size="18"><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
        </button>
      </nav>

      <!-- 最近会议快捷入口 -->
      <nav v-if="meetingStore.recentMeetings.length > 0" class="recent-nav">
        <div class="side-nav-label">最近会议</div>
        <button
          v-for="m in meetingStore.recentMeetings"
          :key="m.id"
          type="button"
          class="recent-meeting-btn"
          :class="{ active: activeMeetingId === m.id }"
          :title="m.name"
          :disabled="recentNavigatingId === m.id"
          @click="openRecentMeeting(m.id)"
        >
          <el-icon :size="16"><Headset /></el-icon>
          <span class="recent-meeting-name">{{ m.name }}</span>
        </button>
      </nav>

      <div class="side-bottom">
        <button class="side-nav-btn side-logout-btn" @click="handleLogout">
          <el-icon :size="18"><SwitchButton /></el-icon>
          <span>退出登录</span>
        </button>
      </div>
    </aside>

    <!-- 右侧显示内容 -->
    <main class="main-content">
      <slot />
    </main>

    <!-- 移动端底部Tab导航 -->
    <nav class="bottom-tabs">
      <button
        v-for="item in tabItems"
        :key="item.name"
        class="tab-item"
        :class="{ active: activeNav === item.name }"
        @click="handleTabClick(item)"
      >
        <el-icon :size="21"><component :is="item.icon" /></el-icon>
        <span>{{ item.label }}</span>
      </button>
    </nav>

    <!-- 退出登录确认弹窗 -->
    <ConfirmDialog
      :visible="showLogoutConfirm"
      title="退出登录"
      message="确定要退出登录吗？"
      confirm-text="退出"
      cancel-text="取消"
      type="warning"
      @close="showLogoutConfirm = false"
      @confirm="confirmLogout"
    />
  </div>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

// 外层矩形：rgb(234, 236, 238)
.default-layout {
  height: 100dvh;
  display: flex;
  background: rgb(234, 236, 238);
  padding: 18px 16px 18px 0;
  box-sizing: border-box;
  overflow: hidden;
}

// ============================================================
// 左侧区块（收窄宽度）
// ============================================================
.left-rail {
  width: 200px;
  flex-shrink: 0;
  background: transparent;
  border-right: none;
  display: flex;
  flex-direction: column;
  padding: 10px 8px 12px 12px;
  height: 100%;
  box-sizing: border-box;
  overflow-y: auto;
  scrollbar-width: thin;
}

.user-card {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 8px 10px 10px;
  border-radius: 16px;
  background: #F2F3F5;
  border: 1px solid #E1E4E7;
  cursor: pointer;
  transition: all var(--transition-fast);

  &:hover {
    background: #EEF0F2;
    border-color: #D6DADF;
  }

  &.active {
    border-color: #C9CED4;
  }
}

.user-avatar-wrap {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  overflow: hidden;
  flex-shrink: 0;
  background: var(--color-stone-100);
  border: 1px solid var(--color-stone-200);
}

.user-avatar-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.user-card-info {
  flex: 1;
  min-width: 0;
}

.user-name {
  font-size: 15px;
  font-weight: 600;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.user-phone {
  font-size: 12px;
  color: var(--color-stone-400);
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.user-card-arrow {
  color: var(--color-stone-400);
  font-size: 14px;
  flex-shrink: 0;
}

.side-nav {
  margin-top: 22px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.side-nav-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-stone-400);
  letter-spacing: 0.06em;
  padding: 0 10px 6px;
}

.side-nav-btn {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 10px 14px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  color: var(--color-stone-500);
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  text-align: left;
  transition: all var(--transition-fast);

  &:hover {
    background: #E0E3E6;
    color: var(--color-stone-800);
  }

  &.active {
    background: #DADEE2;
    border-color: #CFD4D9;
    color: var(--color-stone-900);
    font-weight: 600;
  }
}

// ============================================================
// 最近会议快捷入口
// ============================================================
.recent-nav {
  margin-top: 18px;
  min-height: 0;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  padding-right: 2px;
  scrollbar-width: thin;

  .side-nav-label {
    padding-bottom: 2px;
  }
}

.recent-meeting-btn {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 10px;
  border: none;
  border-radius: 10px;
  background: transparent;
  color: var(--color-stone-500);
  font-size: 13px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  text-align: left;
  transition: background var(--transition-fast), color var(--transition-fast);

  .el-icon {
    flex-shrink: 0;
    color: var(--color-stone-400);
  }

  &:hover:not(:disabled) {
    background: #E0E3E6;
    color: var(--color-stone-800);

    .el-icon { color: var(--color-stone-600); }
  }

  &.active {
    background: #DADEE2;
    color: var(--color-stone-900);
    font-weight: 600;

    .el-icon { color: var(--color-stone-800); }
  }

  &:disabled {
    opacity: 0.6;
    cursor: wait;
  }
}

.recent-meeting-name {
  flex: 1;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.side-bottom {
  margin-top: auto;
  padding-top: 14px;
  border-top: 1px solid rgba(16, 18, 22, 0.06);
}

.side-logout-btn {
  color: var(--color-stone-500);

  &:hover {
    background: #F6E7E7;
    color: var(--color-error);
  }
}

// ============================================================
// 右侧内容区：内层圆角矩形 rgb(245, 246, 247)
// ============================================================
.main-content {
  flex: 1;
  min-width: 0;
  margin-left: 4px;
  height: 100%;
  border-radius: 20px;
  background: rgb(245, 246, 247);
  overflow-y: auto;
  overflow-x: hidden;
}

// ============================================================
// 移动端底部Tab
// ============================================================
.bottom-tabs {
  display: none;
}

@include respond-to(sm) {
  .default-layout {
    display: block;
    height: auto;
    min-height: 100dvh;
    padding: 0;
    overflow: visible;
  }

  .left-rail {
    display: none;
  }

  .main-content {
    margin-left: 0;
    height: auto;
    min-height: 100dvh;
    border-radius: 0;
    overflow: visible;
    padding-bottom: 64px;
  }

  .bottom-tabs {
    display: flex;
    position: fixed;
    bottom: 0;
    left: 0;
    right: 0;
    z-index: 100;
    justify-content: space-around;
    align-items: center;
    @include glass-nav;
    padding: 6px 0 max(6px, var(--safe-area-bottom));
  }

  .tab-item {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    padding: 4px 10px;
    color: var(--color-stone-400);
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    transition: color var(--transition-fast);
    border: none;
    background: none;
    font-family: var(--font-body);
    @include touch-target;

    &.active {
      color: var(--color-stone-900);
    }
  }
}

@include respond-to(md) {
  .left-rail {
    width: 180px;
  }
}
</style>
