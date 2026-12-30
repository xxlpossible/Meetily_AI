<script setup lang="ts">
// ============================================================
// MinutesRenderer — 按纪要模板分发到对应模板视图
// ============================================================
import { computed } from 'vue'
import DruckerMinutesView from './DruckerMinutesView.vue'
import CornellMinutesView from './CornellMinutesView.vue'
import StakeholderMinutesView from './StakeholderMinutesView.vue'
import OkrMinutesView from './OkrMinutesView.vue'
import type { MinutesTemplate } from '@/api/types'
import { normalizeMinutesTemplate } from '@/config/minutesTemplates'

const props = defineProps<{
  template: MinutesTemplate | string | null | undefined
  content: Record<string, any> | null | undefined
  /** 转录句列表（供证据角标悬浮列表显示文本摘要） */
  segments?: Array<{ sequence: number; text?: string; speaker_name?: string | null; start_ms?: number | null }> | null
  onSeek?: (sequence: number) => void
}>()

const resolvedTemplate = computed<MinutesTemplate>(() => normalizeMinutesTemplate(props.template))
</script>

<template>
  <div class="minutes-renderer">
    <DruckerMinutesView
      v-if="resolvedTemplate === 'drucker'"
      :content="content"
      :segments="segments"
      :on-seek="onSeek"
    />
    <CornellMinutesView
      v-else-if="resolvedTemplate === 'cornell'"
      :content="content"
      :segments="segments"
      :on-seek="onSeek"
    />
    <StakeholderMinutesView
      v-else-if="resolvedTemplate === 'stakeholder'"
      :content="content"
      :segments="segments"
      :on-seek="onSeek"
    />
    <OkrMinutesView
      v-else
      :content="content"
      :segments="segments"
      :on-seek="onSeek"
    />
  </div>
</template>

<style scoped lang="scss">
.minutes-renderer {
  min-width: 0;
  max-width: 100%;
  animation: fadeIn 0.22s ease-out;
}

@keyframes fadeIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}
</style>
