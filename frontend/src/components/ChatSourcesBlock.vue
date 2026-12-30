<script setup lang="ts">
// ============================================================
// ChatSourcesBlock — AI 回答引用来源（sources）折叠列表
// 会议来源显示：说话人 / 时间 / 字段路径；知识来源显示：heading_path
// 点击单条可展开查看完整来源摘要文本
// ============================================================
import { ref, computed } from 'vue'
import type { ChatSource } from '@/api/types'

const props = withDefaults(defineProps<{
  sources: ChatSource[] | null | undefined
  /** 紧凑模式（内嵌面板） */
  compact?: boolean
}>(), {
  compact: false,
})

const open = ref(false)
const expandedIndex = ref<number | null>(null)

const items = computed(() => props.sources || [])
const count = computed(() => items.value.length)

function formatMs(ms: number | null | undefined): string {
  const total = Math.max(0, Math.floor(Number(ms || 0) / 1000))
  const m = String(Math.floor(total / 60)).padStart(2, '0')
  const s = String(total % 60).padStart(2, '0')
  return `${m}:${s}`
}

function toggleItem(idx: number) {
  expandedIndex.value = expandedIndex.value === idx ? null : idx
}

function sourceLabel(s: ChatSource): string {
  return s.source_type === 'kb_chunk' ? '知识库' : '会议'
}

function sourceMeta(s: ChatSource): string {
  const bits: string[] = []
  if (s.source_type === 'kb_chunk') {
    if (s.heading_path) bits.push(s.heading_path)
    else if (s.file_id) bits.push(`文件 ${String(s.file_id).slice(0, 8)}`)
    if (s.chunk_index !== undefined && s.chunk_index !== null) bits.push(`片段 ${s.chunk_index + 1}`)
  } else {
    if (s.speaker_name) bits.push(s.speaker_name)
    if (s.start_ms !== undefined && s.start_ms !== null) bits.push(formatMs(s.start_ms))
    if (s.field_path) bits.push(s.field_path)
  }
  return bits.join(' · ')
}

function sourceDocLabel(s: ChatSource): string | null {
  if (s.source_type === 'kb_chunk') return null
  if (s.doc_type === 'minutes_field') return '纪要字段'
  if (s.doc_type === 'turn_block') return '对话片段'
  if (s.doc_type === 'sentence') return '转录句'
  return null
}
</script>

<template>
  <div v-if="count > 0" class="sources-block" :class="{ compact }">
    <button type="button" class="sources-toggle" @click="open = !open">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.5 1.5" />
        <path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7L12 19" />
      </svg>
      <span>引用来源 {{ count }}</span>
      <svg class="sources-caret" :class="{ open }" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
        <path d="M6 9l6 6 6-6" />
      </svg>
    </button>

    <div v-if="open" class="sources-list">
      <div
        v-for="(s, idx) in items"
        :key="`${s.source_type}-${s.id}-${idx}`"
        class="source-item"
        :class="{ expanded: expandedIndex === idx }"
        @click="toggleItem(idx)"
      >
        <div class="source-head">
          <span class="source-index">{{ idx + 1 }}</span>
          <span class="source-badge" :class="s.source_type === 'kb_chunk' ? 'kb' : 'meeting'">
            {{ sourceLabel(s) }}
          </span>
          <span v-if="sourceDocLabel(s)" class="source-sub">{{ sourceDocLabel(s) }}</span>
          <span class="source-meta" :title="sourceMeta(s)">{{ sourceMeta(s) }}</span>
        </div>
        <div v-if="s.text" class="source-text">{{ s.text }}</div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.sources-block {
  margin-top: 8px;
}

.sources-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border: 1px solid var(--color-stone-200);
  border-radius: 999px;
  background: #FFFFFF;
  color: var(--color-stone-600);
  font-size: 12px;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s ease;

  &:hover {
    border-color: var(--color-stone-400);
    color: var(--color-stone-900);
  }

  .sources-caret {
    transition: transform 0.15s ease;

    &.open { transform: rotate(180deg); }
  }
}

.sources-list {
  margin-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.source-item {
  padding: 7px 10px;
  border: 1px solid var(--color-stone-200);
  border-radius: 10px;
  background: #FCFCFD;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;

  &:hover {
    border-color: var(--color-stone-300);
    background: #FFFFFF;
  }
}

.source-head {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.source-index {
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: var(--color-stone-200);
  color: var(--color-stone-700);
  font-size: 10px;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
}

.source-badge {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 600;

  &.meeting {
    background: #EEF2FF;
    color: #4338CA;
  }

  &.kb {
    background: #EFF6FF;
    color: #1D4ED8;
  }
}

.source-sub {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--color-stone-500);
}

.source-meta {
  flex: 1;
  min-width: 0;
  font-size: 11.5px;
  color: var(--color-stone-500);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.source-text {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--color-stone-600);
  white-space: pre-wrap;
  word-break: break-word;
}

.source-item:not(.expanded) .source-text {
  display: -webkit-box;
  -webkit-line-clamp: 1;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.compact {
  .sources-toggle { font-size: 11.5px; padding: 2px 8px; }
  .source-item { padding: 5px 8px; }
  .source-text { font-size: 11.5px; }
}
</style>
