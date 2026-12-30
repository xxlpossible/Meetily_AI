<script setup lang="ts">
// ============================================================
// MinutesTemplateIcon — 模板卡片左上角的线性图标（参考设计稿）
// ============================================================
defineProps<{
  icon: 'drucker' | 'cornell' | 'stakeholder' | 'okr'
  size?: number
}>()
</script>

<template>
  <span class="tpl-icon" :style="{ width: `${size || 34}px`, height: `${size || 34}px` }" aria-hidden="true">
    <!-- 德鲁克有效会议：文档 + 星标 -->
    <svg v-if="icon === 'drucker'" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M8 5h11l6 6v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z" />
      <path d="M19 5v6h6" />
      <path d="M11 17h7M11 21h5" />
      <path d="M23.5 3.5l1 2 2 1-2 1-1 2-1-2-2-1 2-1z" fill="currentColor" stroke="none" />
    </svg>
    <!-- 康奈尔笔记：笔记本 -->
    <svg v-else-if="icon === 'cornell'" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M7 6a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2v20a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2z" />
      <path d="M7 10h13M7 22h13" />
      <path d="M12.5 12v4M11 14h3" />
      <path d="M22 4v18" />
    </svg>
    <!-- 角色总结：对话气泡 + 星标 -->
    <svg v-else-if="icon === 'stakeholder'" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M5 10a3 3 0 0 1 3-3h16a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9l-6 5v-5H8a3 3 0 0 1-3-3z" />
      <path d="M11 17h7" />
      <path d="M23.5 3.5l1 2 2 1-2 1-1 2-1-2-2-1 2-1z" fill="currentColor" stroke="none" />
    </svg>
    <!-- OKR：图表 + 星标 -->
    <svg v-else viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M6 6v20a2 2 0 0 0 2 2h18" />
      <path d="M10 21l5-5 3 3 6-7" />
      <path d="M24 12v-3h-3" />
      <path d="M23.5 3.5l1 2 2 1-2 1-1 2-1-2-2-1 2-1z" fill="currentColor" stroke="none" />
    </svg>
  </span>
</template>

<style scoped lang="scss">
.tpl-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--color-stone-800);
  flex-shrink: 0;

  svg {
    width: 100%;
    height: 100%;
  }
}
</style>
