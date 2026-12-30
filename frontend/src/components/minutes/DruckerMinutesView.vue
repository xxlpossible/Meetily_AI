<script setup lang="ts">
// ============================================================
// DruckerMinutesView — 德鲁克有效会议模板渲染
// 结构：会议目的 → 决定 → 行动项表格 → 遗留问题 → 下一步 → 不确定事项
// ============================================================
import { computed } from 'vue'
import EvidenceBadges from './EvidenceBadges.vue'
import UncertaintiesBar from './UncertaintiesBar.vue'
import type {
  DruckerActionItem,
  DruckerDecision,
  DruckerMinutesContent,
  DruckerOpenQuestion,
} from '@/api/types'

const props = defineProps<{
  content: Record<string, any> | null | undefined
  segments?: Array<{ sequence: number; text?: string; speaker_name?: string | null; start_ms?: number | null }> | null
  onSeek?: (sequence: number) => void
}>()

const data = computed<DruckerMinutesContent>(() => {
  const c = (props.content || {}) as Partial<DruckerMinutesContent>
  return {
    meeting_purpose: typeof c.meeting_purpose === 'string' ? c.meeting_purpose : '',
    decisions: Array.isArray(c.decisions) ? c.decisions : [],
    action_items: Array.isArray(c.action_items) ? c.action_items : [],
    open_questions: Array.isArray(c.open_questions) ? c.open_questions : [],
    next_steps: typeof c.next_steps === 'string' ? c.next_steps : '',
    uncertainties: Array.isArray(c.uncertainties) ? c.uncertainties : [],
  }
})

const decisions = computed<DruckerDecision[]>(() => data.value.decisions || [])
const actionItems = computed<DruckerActionItem[]>(() => data.value.action_items || [])
const openQuestions = computed<DruckerOpenQuestion[]>(() => data.value.open_questions || [])

const PRIORITY_META: Record<string, { label: string; cls: string }> = {
  high: { label: '高优先级', cls: 'priority-high' },
  medium: { label: '中优先级', cls: 'priority-medium' },
  low: { label: '低优先级', cls: 'priority-low' },
}

function priorityMeta(priority: string | null | undefined) {
  if (priority && PRIORITY_META[priority]) return PRIORITY_META[priority]
  return { label: '—', cls: 'priority-none' }
}

function displayValue(value: string | null | undefined): string {
  const text = (value || '').trim()
  return text || '—'
}
</script>

<template>
  <div class="drucker-view">
    <!-- 会议目的 -->
    <section class="m-block">
      <div class="purpose-card">
        <div class="purpose-head">
          <span class="purpose-icon" aria-hidden="true">🎯</span>
          <span class="purpose-title">会议目的</span>
        </div>
        <p class="purpose-text" :class="{ 'm-muted': !data.meeting_purpose }">
          {{ data.meeting_purpose || '未提炼会议目的' }}
        </p>
      </div>
    </section>

    <!-- 决定 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">✅</span>
        <span class="m-block-title">决定</span>
        <span class="m-block-count">{{ decisions.length }} 项</span>
      </div>
      <div v-if="decisions.length === 0" class="m-empty">本次会议未形成明确决定</div>
      <div v-else class="m-list">
        <article v-for="(item, idx) in decisions" :key="idx" class="m-card decision-card">
          <div class="decision-row">
            <span class="m-number">{{ idx + 1 }}</span>
            <div class="decision-body">
              <div class="decision-text">
                {{ item.decision || '—' }}
                <EvidenceBadges :ids="item.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
              </div>
              <p v-if="item.rationale" class="decision-rationale">
                <span class="rationale-label">依据</span>{{ item.rationale }}
              </p>
            </div>
          </div>
        </article>
      </div>
    </section>

    <!-- 行动项 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">📌</span>
        <span class="m-block-title">行动项</span>
        <span class="m-block-count">{{ actionItems.length }} 项</span>
      </div>
      <div v-if="actionItems.length === 0" class="m-empty">本次会议未形成行动项</div>
      <div v-else class="action-table-wrap">
        <table class="action-table">
          <thead>
            <tr>
              <th>任务</th>
              <th class="col-owner">负责人</th>
              <th class="col-due">期限</th>
              <th class="col-priority">优先级</th>
              <th class="col-evidence">证据</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(item, idx) in actionItems" :key="idx">
              <td class="cell-task">{{ item.task || '—' }}</td>
              <td :class="{ 'm-muted': !item.owner }">{{ displayValue(item.owner) }}</td>
              <td :class="{ 'm-muted': !item.due_date }">{{ displayValue(item.due_date) }}</td>
              <td>
                <span class="m-priority" :class="priorityMeta(item.priority).cls">
                  {{ priorityMeta(item.priority).label }}
                </span>
              </td>
              <td>
                <EvidenceBadges :ids="item.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
                <span v-if="!item.evidence_segment_ids?.length" class="m-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 遗留问题 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">❓</span>
        <span class="m-block-title">遗留问题</span>
        <span class="m-block-count">{{ openQuestions.length }} 项</span>
      </div>
      <div v-if="openQuestions.length === 0" class="m-empty">暂无遗留问题</div>
      <div v-else class="m-list">
        <article v-for="(item, idx) in openQuestions" :key="idx" class="m-card question-card">
          <div class="question-title">
            <span class="m-number">{{ idx + 1 }}</span>
            <span class="question-text">{{ item.question || '—' }}<EvidenceBadges :ids="item.evidence_segment_ids" :segments="segments" :on-seek="onSeek" /></span>
          </div>
          <p v-if="item.context" class="question-context">{{ item.context }}</p>
        </article>
      </div>
    </section>

    <!-- 下一步 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">🧭</span>
        <span class="m-block-title">下一步</span>
      </div>
      <div class="m-card">
        <p class="m-text" :class="{ 'm-muted': !data.next_steps }">
          {{ data.next_steps || '原文未提及明确的下一步安排' }}
        </p>
      </div>
    </section>

    <!-- 不确定事项 -->
    <UncertaintiesBar :items="data.uncertainties" />
  </div>
</template>

<style scoped lang="scss">
@use './minutes-shared.scss' as *;

.drucker-view {
  padding-bottom: 4px;
}

.purpose-card {
  padding: 16px 18px;
  border-radius: 14px;
  background: linear-gradient(135deg, #F5F6F8 0%, #ECEEF1 100%);
  border: 1px solid var(--color-stone-200);
}

.purpose-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}

.purpose-icon {
  font-size: 14px;
  line-height: 1;
}

.purpose-title {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--color-stone-500);
  letter-spacing: 0.04em;
}

.purpose-text {
  font-size: 15px;
  line-height: 1.75;
  font-weight: 600;
  color: var(--color-stone-800);
  white-space: pre-wrap;
  word-break: break-word;
}

.decision-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.decision-body {
  flex: 1;
  min-width: 0;
}

.decision-text {
  font-size: 14px;
  line-height: 1.7;
  font-weight: 600;
  color: var(--color-stone-800);
  word-break: break-word;
}

.decision-rationale {
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--color-stone-600);
  word-break: break-word;
}

.rationale-label {
  display: inline-block;
  margin-right: 6px;
  padding: 0 6px;
  border-radius: 4px;
  background: var(--color-stone-100);
  color: var(--color-stone-500);
  font-size: 11px;
  font-weight: 600;
}

.action-table-wrap {
  border: 1px solid var(--color-stone-200);
  border-radius: 12px;
  overflow-x: auto;
  background: #FFFFFF;
}

.action-table {
  width: 100%;
  min-width: 560px;
  border-collapse: collapse;
  font-size: 13.5px;

  th {
    text-align: left;
    padding: 9px 12px;
    background: var(--color-stone-50);
    color: var(--color-stone-500);
    font-size: 12px;
    font-weight: 600;
    white-space: nowrap;
    border-bottom: 1px solid var(--color-stone-200);
  }

  td {
    padding: 10px 12px;
    vertical-align: top;
    border-bottom: 1px solid var(--color-stone-100);
    color: var(--color-stone-700);
    line-height: 1.6;
  }

  tbody tr:last-child td {
    border-bottom: none;
  }

  tbody tr:hover td {
    background: var(--color-stone-50);
  }

  .cell-task {
    font-weight: 600;
    color: var(--color-stone-800);
    min-width: 180px;
  }

  .col-owner { width: 96px; }
  .col-due { width: 110px; }
  .col-priority { width: 92px; }
  .col-evidence { width: 120px; }
}

.question-title {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--color-stone-800);
  line-height: 1.65;
}

.question-text {
  flex: 1;
  min-width: 0;
  word-break: break-word;
}

.question-context {
  margin-top: 6px;
  padding-left: 32px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--color-stone-600);
  word-break: break-word;
}
</style>
