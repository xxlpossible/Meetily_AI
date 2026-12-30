<script setup lang="ts">
// ============================================================
// CornellMinutesView — 康奈尔笔记模板渲染
// 布局：
//   1) 线索栏：顶部横向可滚动的线索卡片条（cue + 关联笔记编号按钮），
//      高度受控，不会因线索/笔记数量不等出现大片空白
//   2) 笔记栏：单列纵向卡片（编号 + 主题 + 详情 + 证据角标）
//   3) 总结卡片（底栏）
//   4) 自测复习题（折叠答案）
//   5) 不确定事项
// ============================================================
import { computed, ref, watch } from 'vue'
import EvidenceBadges from './EvidenceBadges.vue'
import UncertaintiesBar from './UncertaintiesBar.vue'
import type { CornellCue, CornellMinutesContent, CornellNote, CornellReviewQuestion } from '@/api/types'

const props = defineProps<{
  content: Record<string, any> | null | undefined
  segments?: Array<{ sequence: number; text?: string; speaker_name?: string | null; start_ms?: number | null }> | null
  onSeek?: (sequence: number) => void
}>()

const data = computed<CornellMinutesContent>(() => {
  const c = (props.content || {}) as Partial<CornellMinutesContent>
  return {
    cues: Array.isArray(c.cues) ? c.cues : [],
    notes: Array.isArray(c.notes) ? c.notes : [],
    summary: typeof c.summary === 'string' ? c.summary : '',
    review_questions: Array.isArray(c.review_questions) ? c.review_questions : [],
    uncertainties: Array.isArray(c.uncertainties) ? c.uncertainties : [],
  }
})

const cues = computed<CornellCue[]>(() => data.value.cues || [])
const notes = computed<CornellNote[]>(() => data.value.notes || [])
const reviewQuestions = computed<CornellReviewQuestion[]>(() => data.value.review_questions || [])

/** 自测题：已展开答案的题目下标集合 */
const revealed = ref<Set<number>>(new Set())

watch(
  () => props.content,
  () => {
    revealed.value = new Set()
  },
)

function toggleReveal(idx: number) {
  const next = new Set(revealed.value)
  if (next.has(idx)) next.delete(idx)
  else next.add(idx)
  revealed.value = next
}

/** 线索关联的笔记下标（过滤越界值） */
function validNoteRefs(cue: CornellCue): number[] {
  if (!Array.isArray(cue.note_refs)) return []
  return cue.note_refs.filter((idx) => Number.isInteger(idx) && idx >= 0 && idx < notes.value.length)
}

function scrollToNote(idx: number) {
  const el = document.getElementById(`cornell-note-${idx}`)
  el?.scrollIntoView({ block: 'center', behavior: 'smooth' })
}
</script>

<template>
  <div class="cornell-view">
    <!-- 线索栏：横向可滚动线索条 -->
    <section class="cue-bar">
      <div class="cue-bar-title">
        <span aria-hidden="true">🔑</span>
        <span>线索栏</span>
        <span class="m-block-count">{{ cues.length }}</span>
      </div>
      <div v-if="cues.length === 0" class="m-empty">暂无线索</div>
      <div v-else class="cue-strip">
        <article v-for="(cue, idx) in cues" :key="idx" class="cue-card">
          <div class="cue-text">{{ cue.cue || '—' }}</div>
          <div v-if="validNoteRefs(cue).length > 0" class="cue-refs">
            <button
              v-for="noteIdx in validNoteRefs(cue)"
              :key="noteIdx"
              type="button"
              class="cue-ref-btn"
              title="查看对应笔记"
              @click="scrollToNote(noteIdx)"
            >
              #{{ noteIdx + 1 }}
            </button>
          </div>
        </article>
      </div>
    </section>

    <!-- 笔记栏：单列纵向卡片 -->
    <section class="m-block note-section">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">📝</span>
        <span class="m-block-title">笔记栏</span>
        <span class="m-block-count">{{ notes.length }}</span>
      </div>
      <div v-if="notes.length === 0" class="m-empty">暂无笔记内容</div>
      <div v-else class="note-list">
        <article
          v-for="(note, idx) in notes"
          :id="`cornell-note-${idx}`"
          :key="idx"
          class="note-card"
        >
          <div class="note-topic">
            <span class="m-number">{{ idx + 1 }}</span>
            <span class="note-topic-text">{{ note.topic || '未命名主题' }}</span>
          </div>
          <p class="m-text note-content">
            {{ note.content || '—' }}<EvidenceBadges :ids="note.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
          </p>
        </article>
      </div>
    </section>

    <!-- 总结 -->
    <section class="summary-card">
      <div class="summary-title">
        <span aria-hidden="true">💡</span>
        <span>总结</span>
      </div>
      <p class="m-text" :class="{ 'm-muted': !data.summary }">
        {{ data.summary || '暂无总结' }}
      </p>
    </section>

    <!-- 自测复习题 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">🧠</span>
        <span class="m-block-title">自测复习题</span>
        <span class="m-block-count">{{ reviewQuestions.length }} 题</span>
      </div>
      <div v-if="reviewQuestions.length === 0" class="m-empty">暂无自测题</div>
      <div v-else class="m-list">
        <article v-for="(q, idx) in reviewQuestions" :key="idx" class="m-card quiz-card">
          <button type="button" class="quiz-question" @click="toggleReveal(idx)">
            <span class="m-number">{{ idx + 1 }}</span>
            <span class="quiz-question-text">{{ q.question || '—' }}<EvidenceBadges :ids="q.evidence_segment_ids" :segments="segments" :on-seek="onSeek" /></span>
            <span class="quiz-toggle" :class="{ open: revealed.has(idx) }">
              {{ revealed.has(idx) ? '收起答案' : '查看答案' }}
            </span>
          </button>
          <div v-if="revealed.has(idx)" class="quiz-answer">
            <span class="quiz-answer-label">答案</span>
            <p class="m-text quiz-answer-text">{{ q.answer || '—' }}</p>
          </div>
        </article>
      </div>
    </section>

    <!-- 不确定事项 -->
    <UncertaintiesBar :items="data.uncertainties" />
  </div>
</template>

<style scoped lang="scss">
@use './minutes-shared.scss' as *;

.cornell-view {
  min-width: 0;
}

// ---- 线索栏（顶部横向滚动条） ----
.cue-bar {
  min-width: 0;
  padding: 12px 12px 10px;
  margin-bottom: 16px;
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  background: var(--color-stone-50);
}

.cue-bar-title {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 700;
  color: var(--color-stone-700);
}

.cue-strip {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding: 2px 2px 6px;
  scrollbar-width: thin;
  scrollbar-color: var(--color-stone-300) transparent;

  &::-webkit-scrollbar {
    height: 6px;
  }

  &::-webkit-scrollbar-thumb {
    background: var(--color-stone-300);
    border-radius: 3px;
  }
}

.cue-card {
  flex: 0 0 auto;
  width: min(240px, 72vw);
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 9px;
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  box-sizing: border-box;
}

.cue-text {
  font-size: 13px;
  font-weight: 600;
  line-height: 1.55;
  color: var(--color-stone-800);
  word-break: break-word;
  overflow-wrap: anywhere;
}

.cue-refs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.cue-ref-btn {
  padding: 1px 6px;
  border: 1px solid var(--color-stone-200);
  border-radius: 6px;
  background: var(--color-stone-50);
  color: var(--color-stone-600);
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.5;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;

  &:hover {
    background: var(--color-stone-100);
    border-color: var(--color-stone-300);
  }
}

// ---- 笔记栏（单列纵向） ----
.note-section {
  min-width: 0;
}

.note-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.note-card {
  min-width: 0;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-200);
  scroll-margin-top: 16px;
}

.note-topic {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 6px;
  min-width: 0;
}

.note-topic-text {
  flex: 1;
  min-width: 0;
  font-size: 13.5px;
  font-weight: 700;
  line-height: 1.55;
  color: var(--color-stone-800);
  word-break: break-word;
  overflow-wrap: anywhere;
}

.note-content {
  font-size: 13.5px;
  color: var(--color-stone-700);
  min-width: 0;
  overflow-wrap: anywhere;
}

.summary-card {
  margin-bottom: 18px;
  padding: 14px 16px;
  border-radius: 12px;
  background: #F7F9FC;
  border: 1px solid #DCE6FA;
}

.summary-title {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  font-size: 13px;
  font-weight: 700;
  color: #2F5FB8;
}

.quiz-card {
  padding: 0;
  overflow: hidden;
}

.quiz-question {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px 14px;
  border: none;
  background: transparent;
  font-family: var(--font-body);
  text-align: left;
  cursor: pointer;

  &:hover {
    background: var(--color-stone-50);
  }
}

.quiz-question-text {
  flex: 1;
  min-width: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--color-stone-800);
  line-height: 1.6;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.quiz-toggle {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--color-stone-100);
  color: var(--color-stone-500);
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;

  &.open {
    background: var(--color-stone-800);
    color: #FFFFFF;
  }
}

.quiz-answer {
  display: flex;
  gap: 8px;
  padding: 10px 14px 12px;
  border-top: 1px dashed var(--color-stone-200);
  background: var(--color-stone-50);
}

.quiz-answer-label {
  flex-shrink: 0;
  height: fit-content;
  padding: 1px 6px;
  border-radius: 4px;
  background: #ECFDF5;
  color: #059669;
  font-size: 11px;
  font-weight: 700;
}

.quiz-answer-text {
  flex: 1;
  min-width: 0;
  font-size: 13.5px;
}
</style>
