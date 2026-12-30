<script setup lang="ts">
// ============================================================
// EvidenceBadges — 证据引用角标
//
// 纪要某个部分可能关联很多个 seg，直接内联展示会撑爆布局，因此统一收拢为：
//   - 在该部分内容末尾右上角显示一个数量角标（如 12），表示关联 seg 数量；
//   - 鼠标悬浮角标时弹出关联 seg 列表（仅展示可点击的 seg-N 链接按钮）；
//   - 点击任意 seg-N → 回调 onSeek(sequence)，跳转到对应内容。
//
// 弹层用 Teleport 挂到 body 并按角标位置 fixed 定位，避免被滚动容器裁切/遮挡。
// ============================================================
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'

export interface EvidenceSegmentRef {
  sequence: number
  text?: string
  speaker_name?: string | null
  start_ms?: number | null
}

const props = defineProps<{
  ids?: number[] | null
  /** 保留字段（兼容调用方传入），弹层不再展示文本/说话人 */
  segments?: EvidenceSegmentRef[] | null
  /** 点击任意 seg 时回调（参数为转录句 sequence） */
  onSeek?: (sequence: number) => void
}>()

const validIds = computed<number[]>(() => {
  if (!Array.isArray(props.ids)) return []
  const seen = new Set<number>()
  const result: number[] = []
  for (const id of props.ids) {
    if (Number.isInteger(id) && !seen.has(id)) {
      seen.add(id)
      result.push(id)
    }
  }
  return result
})

const open = ref(false)
const triggerEl = ref<HTMLElement | null>(null)
const popoverEl = ref<HTMLElement | null>(null)
const popoverPos = ref({ top: 0, left: 0 })
let closeTimer: ReturnType<typeof setTimeout> | null = null

const POPOVER_GAP = 6
const VIEWPORT_MARGIN = 8

function clearCloseTimer() {
  if (closeTimer) {
    clearTimeout(closeTimer)
    closeTimer = null
  }
}

/** 定位弹层：默认放在角标右侧，宽度随内容自适应；右侧放不下时翻到左侧，垂直方向夹在视口内 */
function computePosition() {
  const el = triggerEl.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  const viewportW = window.innerWidth
  const viewportH = window.innerHeight
  const pop = popoverEl.value
  const popWidth = pop ? pop.offsetWidth : 120
  const popHeight = pop ? pop.offsetHeight : 40

  // 水平：优先放到角标右侧；右侧空间不足时改放左侧；都放不下则夹在视口内
  let left = rect.right + POPOVER_GAP
  if (left + popWidth > viewportW - VIEWPORT_MARGIN) {
    const leftSide = rect.left - POPOVER_GAP - popWidth
    if (leftSide >= VIEWPORT_MARGIN) {
      left = leftSide
    } else {
      left = Math.max(VIEWPORT_MARGIN, viewportW - VIEWPORT_MARGIN - popWidth)
    }
  }

  // 垂直：与角标顶部对齐，超出视口底部则上移，始终保持完整可见
  let top = rect.top - 4
  if (top + popHeight > viewportH - VIEWPORT_MARGIN) {
    top = viewportH - VIEWPORT_MARGIN - popHeight
  }
  if (top < VIEWPORT_MARGIN) top = VIEWPORT_MARGIN

  popoverPos.value = { top, left }
}

async function handleEnter() {
  clearCloseTimer()
  open.value = true
  // 先渲染出真实尺寸（宽度随内容自适应）再定位，避免宽度估算造成空白或溢出
  await nextTick()
  computePosition()
}

function handleLeave() {
  clearCloseTimer()
  // 留出短暂停留时间，方便鼠标从角标移到弹层
  closeTimer = setTimeout(() => {
    open.value = false
  }, 180)
}

function handleSelect(sequence: number) {
  open.value = false
  props.onSeek?.(sequence)
}

onBeforeUnmount(clearCloseTimer)
</script>

<template>
  <span
    v-if="validIds.length > 0"
    ref="triggerEl"
    class="evidence-ref"
    @mouseenter="handleEnter"
    @mouseleave="handleLeave"
  >
    <button
      type="button"
      class="evidence-count"
      :class="{ active: open }"
      :aria-label="`关联 ${validIds.length} 个转录片段`"
      :title="`关联 ${validIds.length} 个转录片段`"
      @click.stop="handleSelect(validIds[0])"
    >
      {{ validIds.length }}
    </button>

    <Teleport to="body">
      <div
        v-if="open"
        ref="popoverEl"
        class="evidence-popover"
        :style="{
          top: `${popoverPos.top}px`,
          left: `${popoverPos.left}px`,
        }"
        @mouseenter="handleEnter"
        @mouseleave="handleLeave"
        @click.stop
      >
        <div class="evidence-list">
          <button
            v-for="seq in validIds"
            :key="seq"
            type="button"
            class="evidence-link"
            :disabled="!onSeek"
            :title="onSeek ? `跳转到转录第 ${seq} 句` : `转录第 ${seq} 句`"
            @click.stop="handleSelect(seq)"
          >
            seg-{{ seq }}
          </button>
        </div>
      </div>
    </Teleport>
  </span>
</template>

<style scoped lang="scss">
.evidence-ref {
  display: inline-flex;
  vertical-align: super;
  margin-left: 3px;
  line-height: 1;
}

.evidence-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 17px;
  height: 17px;
  padding: 0 5px;
  border: 1px solid #C9D9F6;
  border-radius: 999px;
  background: #F2F6FE;
  color: #3B6FD4;
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;

  &:hover,
  &.active {
    background: #DCE9FC;
    border-color: #9BBCF0;
    color: #2557B8;
  }
}

.evidence-popover {
  position: fixed;
  z-index: 4000;
  /* 宽度随 seg 按钮内容自适应，不产生大片空白；超出上限再换行滚动 */
  width: max-content;
  max-width: min(320px, 60vw);
  max-height: 280px;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  background: #FFFFFF;
  box-shadow: 0 12px 32px rgba(16, 18, 22, 0.18);
  overflow: hidden;
}

.evidence-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px;
  overflow-y: auto;
}

.evidence-link {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border: 1px solid #DCE6FA;
  border-radius: 6px;
  background: #F2F6FE;
  color: #3B6FD4;
  font-family: var(--font-mono);
  font-size: 11.5px;
  line-height: 1.6;
  cursor: pointer;
  transition: background 0.12s ease, border-color 0.12s ease, color 0.12s ease;

  &:hover:not(:disabled) {
    background: #DCE9FC;
    border-color: #9BBCF0;
    color: #2557B8;
  }

  &:disabled {
    cursor: default;
    opacity: 0.75;
  }
}
</style>
