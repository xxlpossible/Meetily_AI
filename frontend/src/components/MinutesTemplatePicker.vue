<script setup lang="ts">
// ============================================================
// MinutesTemplatePicker — 会议纪要模板卡片组（设计稿样式）
// 用于：开始会议弹窗、上传音频弹窗、详情页模板切换弹窗
//
// 两种用法：
// 1) 单选模式（开始会议 / 上传音频）：v-model 绑定选中模板；
// 2) 详情页弹窗模式（传 showActions）：卡片悬浮时右侧浮现操作按钮，
//    由父组件根据"是否已生成过该模板"决定按钮文案（重新生成 / 切换纪要内容）。
// ============================================================
import { computed, ref } from 'vue'
import {
  MINUTES_TEMPLATES,
  splitSummaryByEmphasis,
  type MinutesTemplateMeta,
} from '@/config/minutesTemplates'
import type { MinutesTemplate } from '@/api/types'
import MinutesTemplateIcon from './MinutesTemplateIcon.vue'

const props = withDefaults(
  defineProps<{
    modelValue: MinutesTemplate
    /** 是否展示悬浮操作按钮（详情页模板切换弹窗） */
    showActions?: boolean
    /** 判断某模板是否已有生成过的纪要版本 */
    hasVersion?: (template: MinutesTemplate) => boolean
    /** 当前正在展示/生成的模板（单选卡片高亮） */
    activeTemplate?: MinutesTemplate | null
    /** 是否禁用操作 */
    busy?: boolean
    /** 是否显示右上角角色徽标（学生 / 秘书 / 项目团队）；默认不显示 */
    showBadges?: boolean
  }>(),
  {
    showActions: false,
    hasVersion: undefined,
    activeTemplate: null,
    busy: false,
    showBadges: false,
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: MinutesTemplate): void
  /** 详情页弹窗：点击"基于此模板重新生成"（未生成过该模板） */
  (e: 'generate', value: MinutesTemplate): void
  /** 详情页弹窗：点击"切换纪要内容"（已生成过该模板） */
  (e: 'switch', value: MinutesTemplate): void
}>()

function select(value: MinutesTemplate) {
  emit('update:modelValue', value)
  if (props.showActions) {
    // 详情页弹窗模式：点击卡片即执行悬浮按钮对应的操作（切换 / 重新生成）
    const meta = MINUTES_TEMPLATES.find((t) => t.value === value)
    if (meta) handleAction(meta)
  }
}

function badgeOf(tpl: MinutesTemplateMeta): { text: string; tone: string } {
  if (props.showActions) {
    const active = props.activeTemplate || props.modelValue
    if (tpl.value === active) return { text: '使用中', tone: 'dark' }
    if (props.hasVersion?.(tpl.value)) return { text: '已生成', tone: 'green' }
    return { text: '未生成', tone: 'muted' }
  }
  if (!props.showBadges) return { text: '', tone: '' }
  return tpl.badge
}

function summarySegments(tpl: MinutesTemplateMeta) {
  return splitSummaryByEmphasis(tpl.summary, tpl.emphasis)
}

function handleAction(tpl: MinutesTemplateMeta) {
  if (props.busy) return
  const has = !!props.hasVersion?.(tpl.value)
  if (has) {
    emit('switch', tpl.value)
  } else {
    emit('generate', tpl.value)
  }
}

function actionLabel(tpl: MinutesTemplateMeta): string {
  return props.hasVersion?.(tpl.value) ? '切换纪要内容' : '基于此模板重新生成'
}

const hovered = ref<MinutesTemplate | null>(null)
const shownBadge = computed(() => (tpl: MinutesTemplateMeta) => badgeOf(tpl))
</script>

<template>
  <div
    class="template-grid"
    :class="{ 'with-actions': showActions }"
    role="radiogroup"
    aria-label="会议纪要模板"
  >
    <button
      v-for="tpl in MINUTES_TEMPLATES"
      :key="tpl.value"
      type="button"
      role="radio"
      :aria-checked="modelValue === tpl.value"
      class="template-card"
      :class="[
        { active: modelValue === tpl.value },
        `tone-${tpl.value}`,
        { 'is-hovered': hovered === tpl.value },
      ]"
      :title="tpl.hint"
      @mouseenter="hovered = tpl.value"
      @mouseleave="hovered = null"
      @click="select(tpl.value)"
    >
      <span class="template-card-top">
        <MinutesTemplateIcon :icon="tpl.icon" :size="36" />
        <span
          v-if="shownBadge(tpl).text"
          class="template-badge"
          :class="`badge-${shownBadge(tpl).tone}`"
        >{{ shownBadge(tpl).text }}</span>
      </span>

      <span class="template-card-body">
        <span class="template-label">{{ tpl.label }}</span>
        <span class="template-summary">
          <template v-for="(seg, si) in summarySegments(tpl)" :key="si">
            <strong v-if="seg.strong">{{ seg.text }}</strong>
            <template v-else>{{ seg.text }}</template>
          </template>
        </span>
      </span>

      <span class="template-tags">
        <span
          v-for="tag in tpl.tags"
          :key="tag.text"
          class="template-tag"
          :class="`tag-${tag.tone}`"
        >{{ tag.text }}</span>
      </span>

      <!-- 详情页弹窗：悬浮浮现操作按钮 -->
      <span v-if="showActions" class="template-action-wrap">
        <span
          class="template-action-btn"
          :class="{ 'is-switch': !!hasVersion?.(tpl.value), 'is-busy': busy }"
          role="button"
          tabindex="0"
          @click.stop="handleAction(tpl)"
          @keydown.enter.stop.prevent="handleAction(tpl)"
        >{{ actionLabel(tpl) }}</span>
      </span>
    </button>
  </div>
</template>

<style scoped lang="scss">
.template-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.template-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
  padding: 16px 18px 16px;
  border: 1px solid var(--color-stone-200);
  border-radius: 16px;
  background: #FFFFFF;
  font-family: var(--font-body);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
  overflow: hidden;

  &:hover,
  &.is-hovered {
    border-color: var(--color-stone-400);
    box-shadow: 0 8px 22px rgba(16, 18, 22, 0.08);
  }

  &.active {
    border-color: var(--color-stone-800);
    box-shadow: 0 0 0 2px rgba(38, 42, 48, 0.1);
  }
}

.template-card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  min-height: 38px;
}

.template-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;

  &.badge-dark {
    background: #262A30;
    color: #FFFFFF;
  }

  &.badge-blue {
    background: #3B6FD4;
    color: #FFFFFF;
  }

  &.badge-orange {
    background: #C9683A;
    color: #FFFFFF;
  }

  &.badge-green {
    background: #E7F5EC;
    color: #2F8F5B;
  }

  &.badge-muted {
    background: var(--color-stone-100);
    color: var(--color-stone-500);
  }
}

.template-card-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.template-label {
  font-size: 16px;
  font-weight: 700;
  line-height: 1.4;
  color: var(--color-stone-900);
  word-break: break-word;
}

.template-summary {
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--color-stone-500);
  word-break: break-word;

  strong {
    font-weight: 700;
    color: var(--color-stone-700);
  }
}

.template-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
}

.template-tag {
  display: inline-flex;
  align-items: center;
  padding: 3px 12px;
  border-radius: 999px;
  border: 1px solid currentColor;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.5;
  background: #FFFFFF;

  &.tag-blue { color: #3B6FD4; }
  &.tag-purple { color: #7B5CC4; }
  &.tag-green { color: #3F8F5B; }
  &.tag-orange { color: #C9683A; }
  &.tag-cyan { color: #2F8F9E; }
  &.tag-red { color: #C2543F; }
}

// ---- 详情页弹窗模式：悬浮浮现操作按钮 ----
.with-actions {
  .template-card {
    padding-bottom: 16px;
  }

  .template-action-wrap {
    position: absolute;
    right: 12px;
    bottom: 12px;
    opacity: 0;
    transform: translateY(4px);
    transition: opacity 0.16s ease, transform 0.16s ease;
    pointer-events: none;
  }

  .template-card:hover .template-action-wrap,
  .template-card:focus-visible .template-action-wrap,
  .template-card.is-hovered .template-action-wrap {
    opacity: 1;
    transform: translateY(0);
    pointer-events: auto;
  }

  .template-card:hover .template-tags,
  .template-card.is-hovered .template-tags {
    opacity: 0;
  }

  .template-tags {
    transition: opacity 0.16s ease;
  }
}

.template-action-btn {
  display: inline-flex;
  align-items: center;
  padding: 6px 14px;
  border-radius: 9px;
  background: var(--color-stone-800);
  color: #FFFFFF;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
  white-space: nowrap;
  box-shadow: 0 4px 12px rgba(16, 18, 22, 0.18);
  cursor: pointer;
  transition: background 0.15s ease, transform 0.15s ease;

  &:hover {
    background: var(--color-stone-900);
  }

  &.is-switch {
    background: #FFFFFF;
    color: var(--color-stone-800);
    border: 1px solid var(--color-stone-300);
    box-shadow: 0 4px 12px rgba(16, 18, 22, 0.08);
  }

  &.is-busy {
    opacity: 0.6;
    cursor: progress;
  }
}

@media (max-width: 560px) {
  .template-grid {
    grid-template-columns: 1fr;
  }
}
</style>
