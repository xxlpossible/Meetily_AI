<script setup lang="ts">
// 空白布局（登录页等无导航页面）
import SiteFooter from '@/components/SiteFooter.vue'
</script>

<template>
  <div class="blank-layout">
    <main class="blank-content">
      <slot />
    </main>
    <SiteFooter />
  </div>
</template>

<style scoped>
.blank-layout {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.blank-content {
  flex: 1;
  display: flex;
  flex-direction: column;
}
</style>
