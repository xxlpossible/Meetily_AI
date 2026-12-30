<script setup lang="ts">
// ============================================================
// UncertaintiesBar — 不确定事项提示条（四模板公共）
// ============================================================
import { computed } from 'vue'

const props = defineProps<{
  items?: string[] | null
}>()

const list = computed<string[]>(() =>
  Array.isArray(props.items)
    ? props.items.map((item) => (typeof item === 'string' ? item.trim() : '')).filter(Boolean)
    : [],
)
</script>

<template>
  <div v-if="list.length > 0" class="uncertainties">
    <div class="uncertainties-head">
      <span class="uncertainties-icon" aria-hidden="true">⚠</span>
      <span class="uncertainties-title">不确定事项</span>
      <span class="uncertainties-count">{{ list.length }}</span>
    </div>
    <ul class="uncertainties-list">
      <li v-for="(item, idx) in list" :key="idx">{{ item }}</li>
    </ul>
  </div>
</template>

<style scoped lang="scss">
.uncertainties {
  margin-top: 18px;
  padding: 12px 14px;
  border: 1px solid #FDE9C4;
  border-radius: 12px;
  background: #FFFBF2;
}

.uncertainties-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}

.uncertainties-icon {
  color: #D97706;
  font-size: 13px;
  line-height: 1;
}

.uncertainties-title {
  font-size: 13px;
  font-weight: 700;
  color: #92400E;
}

.uncertainties-count {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 999px;
  background: #FDE9C4;
  color: #92400E;
}

.uncertainties-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  line-height: 1.65;
  color: #7C5A1E;
  word-break: break-word;
}
</style>
