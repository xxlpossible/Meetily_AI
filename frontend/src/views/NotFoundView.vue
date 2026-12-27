<script setup lang="ts">
// 404 页面
import { useRouter } from 'vue-router'
const router = useRouter()
</script>

<template>
  <div class="not-found">
    <h1>404</h1>
    <p>页面不存在</p>
    <el-button type="primary" @click="router.push('/dashboard')">返回首页</el-button>
  </div>
</template>

<style scoped>
.not-found {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  gap: 16px;
}
.not-found h1 {
  font-size: 72px;
  color: var(--color-stone-300);
}
.not-found p {
  font-size: 20px;
  color: var(--color-stone-500);
}
</style>
