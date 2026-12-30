<script setup lang="ts">
// ============================================================
// OkrMinutesView — OKR 复盘模板渲染
// 结构：目标卡片（每个 KR：进展 / 信心指数进度条 0-10 / 差距 / 下一步行动）
//       → 风险阻塞（mitigation null 显示"未明确"）→ 复盘备注 → 不确定事项
// ============================================================
import { computed } from 'vue'
import EvidenceBadges from './EvidenceBadges.vue'
import UncertaintiesBar from './UncertaintiesBar.vue'
import type {
  OkrKeyResult,
  OkrMinutesContent,
  OkrObjective,
  OkrRiskBlocker,
} from '@/api/types'

const props = defineProps<{
  content: Record<string, any> | null | undefined
  segments?: Array<{ sequence: number; text?: string; speaker_name?: string | null; start_ms?: number | null }> | null
  onSeek?: (sequence: number) => void
}>()

const data = computed<OkrMinutesContent>(() => {
  const c = (props.content || {}) as Partial<OkrMinutesContent>
  return {
    objectives: Array.isArray(c.objectives) ? c.objectives : [],
    risks_blockers: Array.isArray(c.risks_blockers) ? c.risks_blockers : [],
    review_notes: typeof c.review_notes === 'string' ? c.review_notes : '',
    uncertainties: Array.isArray(c.uncertainties) ? c.uncertainties : [],
  }
})

const objectives = computed<OkrObjective[]>(() => data.value.objectives || [])
const risks = computed<OkrRiskBlocker[]>(() => data.value.risks_blockers || [])

/** 信心指数归一化到 0-10 的整数 */
function confidenceValue(value: unknown): number {
  const n = Number(value)
  if (!Number.isFinite(n)) return 0
  return Math.min(10, Math.max(0, Math.round(n)))
}

/** 信心指数颜色分级：0-4 低（红）/ 5-7 中（橙）/ 8-10 高（绿） */
function confidenceTone(score: number): 'low' | 'medium' | 'high' {
  if (score >= 8) return 'high'
  if (score >= 5) return 'medium'
  return 'low'
}

function cleanStrings(values: unknown): string[] {
  if (!Array.isArray(values)) return []
  return values.map((v) => (typeof v === 'string' ? v.trim() : '')).filter(Boolean)
}

function cleanKrs(krs: unknown): OkrKeyResult[] {
  return Array.isArray(krs) ? (krs as OkrKeyResult[]) : []
}
</script>

<template>
  <div class="okr-view">
    <!-- 目标与关键结果 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">📈</span>
        <span class="m-block-title">目标与关键结果</span>
        <span class="m-block-count">{{ objectives.length }} 个目标</span>
      </div>
      <div v-if="objectives.length === 0" class="m-empty">暂无目标的复盘内容</div>
      <div v-else class="objective-list">
        <article v-for="(obj, oi) in objectives" :key="oi" class="objective-card">
          <header class="objective-head">
            <span class="objective-badge">O{{ oi + 1 }}</span>
            <h4 class="objective-title">{{ obj.objective || '未命名目标' }}</h4>
          </header>

          <div v-if="cleanKrs(obj.key_results).length === 0" class="m-empty">暂无关键结果</div>
          <div v-else class="kr-list">
            <div v-for="(kr, ki) in cleanKrs(obj.key_results)" :key="ki" class="kr-row">
              <div class="kr-main">
                <span class="kr-badge">KR{{ oi + 1 }}.{{ ki + 1 }}</span>
                <div class="kr-desc">
                  <span class="kr-text">{{ kr.kr || '—' }}</span>
                  <EvidenceBadges :ids="kr.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
                </div>
              </div>

              <div class="kr-grid">
                <div class="kr-field">
                  <span class="kr-field-label">当前进展</span>
                  <span class="kr-field-value">{{ kr.progress || '—' }}</span>
                </div>
                <div class="kr-field kr-field-confidence">
                  <span class="kr-field-label">信心指数</span>
                  <div class="confidence">
                    <div class="confidence-track" aria-hidden="true">
                      <div
                        class="confidence-fill"
                        :class="`tone-${confidenceTone(confidenceValue(kr.confidence))}`"
                        :style="{ width: `${confidenceValue(kr.confidence) * 10}%` }"
                      ></div>
                    </div>
                    <span class="confidence-value" :class="`tone-text-${confidenceTone(confidenceValue(kr.confidence))}`">
                      {{ confidenceValue(kr.confidence) }}/10
                    </span>
                  </div>
                </div>
                <div class="kr-field kr-field-gap">
                  <span class="kr-field-label">差距</span>
                  <span class="kr-field-value">{{ kr.gap || '—' }}</span>
                </div>
                <div class="kr-field kr-field-actions">
                  <span class="kr-field-label">下一步行动</span>
                  <ul v-if="cleanStrings(kr.next_actions).length > 0" class="next-actions">
                    <li v-for="(act, ai) in cleanStrings(kr.next_actions)" :key="ai">
                      {{ act }}
                    </li>
                  </ul>
                  <span v-else class="m-muted">—</span>
                </div>
              </div>
            </div>
          </div>
        </article>
      </div>
    </section>

    <!-- 风险与阻塞 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">🚧</span>
        <span class="m-block-title">风险与阻塞</span>
        <span class="m-block-count">{{ risks.length }} 项</span>
      </div>
      <div v-if="risks.length === 0" class="m-empty">暂无风险与阻塞</div>
      <div v-else class="m-list">
        <article v-for="(item, idx) in risks" :key="idx" class="m-card risk-card">
          <div class="risk-row">
            <span class="risk-icon" aria-hidden="true">⚠</span>
            <div class="risk-body">
              <div class="risk-text">
                {{ item.risk || '—' }}
                <EvidenceBadges :ids="item.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
              </div>
              <div class="risk-meta">
                <span class="risk-meta-label">影响</span>
                <span class="risk-meta-value">{{ item.impact || '未明确' }}</span>
              </div>
              <div class="risk-meta" :class="{ 'is-none': !item.mitigation }">
                <span class="risk-meta-label">应对措施</span>
                <span class="risk-meta-value" :class="{ 'm-muted': !item.mitigation }">
                  {{ item.mitigation || '未明确' }}
                </span>
              </div>
            </div>
          </div>
        </article>
      </div>
    </section>

    <!-- 复盘备注 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">🗒</span>
        <span class="m-block-title">复盘备注</span>
      </div>
      <div class="m-card">
        <p class="m-text" :class="{ 'm-muted': !data.review_notes }">
          {{ data.review_notes || '暂无复盘备注' }}
        </p>
      </div>
    </section>

    <!-- 不确定事项 -->
    <UncertaintiesBar :items="data.uncertainties" />
  </div>
</template>

<style scoped lang="scss">
@use './minutes-shared.scss' as *;

.objective-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.objective-card {
  border: 1px solid var(--color-stone-200);
  border-radius: 14px;
  background: #FFFFFF;
  overflow: hidden;
}

.objective-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 14px;
  background: linear-gradient(135deg, #F5F6F8 0%, #ECEEF1 100%);
  border-bottom: 1px solid var(--color-stone-200);
}

.objective-badge {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--color-stone-800);
  color: #FFFFFF;
  font-family: var(--font-mono);
  font-size: 11.5px;
  font-weight: 700;
}

.objective-title {
  flex: 1;
  min-width: 0;
  margin: 0;
  font-family: var(--font-body);
  font-size: 14.5px;
  font-weight: 700;
  color: var(--color-stone-800);
  line-height: 1.5;
  word-break: break-word;
}

.kr-list {
  display: flex;
  flex-direction: column;
}

.kr-row {
  padding: 12px 14px;
  border-bottom: 1px solid var(--color-stone-100);

  &:last-child {
    border-bottom: none;
  }
}

.kr-main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 8px;
}

.kr-badge {
  flex-shrink: 0;
  margin-top: 1px;
  padding: 1px 6px;
  border-radius: 6px;
  background: #EFF6FF;
  color: #2563EB;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 700;
}

.kr-desc {
  flex: 1;
  min-width: 0;
  font-size: 14px;
  line-height: 1.6;
}

.kr-text {
  font-weight: 600;
  color: var(--color-stone-800);
  word-break: break-word;
  margin-right: 4px;
}

.kr-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(150px, 0.9fr);
  gap: 8px 12px;
}

.kr-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-stone-50);
  min-width: 0;
}

.kr-field-gap,
.kr-field-actions {
  grid-column: 1 / -1;
}

.kr-field-label {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--color-stone-400);
}

.kr-field-value {
  font-size: 13px;
  line-height: 1.6;
  color: var(--color-stone-700);
  word-break: break-word;
}

.confidence {
  display: flex;
  align-items: center;
  gap: 8px;
}

.confidence-track {
  flex: 1;
  height: 6px;
  border-radius: 999px;
  background: var(--color-stone-200);
  overflow: hidden;
}

.confidence-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.3s ease;

  &.tone-low { background: #EF4444; }
  &.tone-medium { background: #F59E0B; }
  &.tone-high { background: #10B981; }
}

.confidence-value {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 700;

  &.tone-text-low { color: #DC2626; }
  &.tone-text-medium { color: #B45309; }
  &.tone-text-high { color: #059669; }
}

.next-actions {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--color-stone-700);
}

.risk-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.risk-icon {
  width: 24px;
  height: 24px;
  border-radius: 8px;
  background: #FEF2F2;
  color: #DC2626;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  flex-shrink: 0;
}

.risk-body {
  flex: 1;
  min-width: 0;
}

.risk-text {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.65;
  color: var(--color-stone-800);
  margin-bottom: 6px;
  word-break: break-word;
}

.risk-meta {
  display: flex;
  gap: 8px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--color-stone-600);
  margin-top: 3px;
}

.risk-meta-label {
  flex-shrink: 0;
  width: 58px;
  font-weight: 600;
  color: var(--color-stone-500);
}

.risk-meta-value {
  flex: 1;
  min-width: 0;
  word-break: break-word;
}

@media (max-width: 560px) {
  .kr-grid {
    grid-template-columns: 1fr;
  }
}
</style>
