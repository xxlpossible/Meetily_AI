<script setup lang="ts">
// ============================================================
// StakeholderMinutesView — 角色总结模板渲染
// 结构：角色卡片（全宽纵向：立场 / 关注点 / 诉求）→ 共识 → 分歧逐方对照 → 不确定事项
//
// 排版要点（修复内容多时被遮挡/溢出）：
//   - 角色卡片改为单列全宽纵向卡片，不再多列并排压缩宽度
//   - 关注点 / 诉求改为带点标记的纵向列表项，长文本自然换行，绝不 nowrap 撑破卡片
//   - 所有容器 min-width: 0 + overflow-wrap: anywhere，长句/长英文串不溢出
// ============================================================
import { computed } from 'vue'
import EvidenceBadges from './EvidenceBadges.vue'
import UncertaintiesBar from './UncertaintiesBar.vue'
import type {
  StakeholderAgreement,
  StakeholderDisagreement,
  StakeholderMinutesContent,
  StakeholderProfile,
} from '@/api/types'

const props = defineProps<{
  content: Record<string, any> | null | undefined
  segments?: Array<{ sequence: number; text?: string; speaker_name?: string | null; start_ms?: number | null }> | null
  onSeek?: (sequence: number) => void
}>()

const data = computed<StakeholderMinutesContent>(() => {
  const c = (props.content || {}) as Partial<StakeholderMinutesContent>
  return {
    stakeholders: Array.isArray(c.stakeholders) ? c.stakeholders : [],
    agreements: Array.isArray(c.agreements) ? c.agreements : [],
    disagreements: Array.isArray(c.disagreements) ? c.disagreements : [],
    uncertainties: Array.isArray(c.uncertainties) ? c.uncertainties : [],
  }
})

const stakeholders = computed<StakeholderProfile[]>(() => data.value.stakeholders || [])
const agreements = computed<StakeholderAgreement[]>(() => data.value.agreements || [])
const disagreements = computed<StakeholderDisagreement[]>(() => data.value.disagreements || [])

function cleanStrings(values: unknown): string[] {
  if (!Array.isArray(values)) return []
  return values.map((v) => (typeof v === 'string' ? v.trim() : '')).filter(Boolean)
}
</script>

<template>
  <div class="stakeholder-view">
    <!-- 角色卡片（全宽纵向列表） -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">👥</span>
        <span class="m-block-title">角色总结</span>
        <span class="m-block-count">{{ stakeholders.length }} 人</span>
      </div>
      <div v-if="stakeholders.length === 0" class="m-empty">暂无角色总结</div>
      <div v-else class="stakeholder-list">
        <article
          v-for="(person, idx) in stakeholders"
          :key="`${person.speaker}-${idx}`"
          class="stakeholder-card"
        >
          <header class="sh-head">
            <span class="sh-avatar" :class="`sh-avatar-${idx % 6}`" aria-hidden="true">
              {{ (person.speaker || '?').slice(0, 1) }}
            </span>
            <div class="sh-identity">
              <div class="sh-speaker">{{ person.speaker || '未知发言人' }}</div>
              <span v-if="person.role_label" class="sh-role">{{ person.role_label }}</span>
            </div>
            <EvidenceBadges :ids="person.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
          </header>

          <div class="sh-section">
            <div class="m-subtitle">立场</div>
            <p class="m-text sh-position" :class="{ 'm-muted': !person.position }">
              {{ person.position || '未明确' }}
            </p>
          </div>

          <div class="sh-section">
            <div class="m-subtitle">关注点 <span class="sh-count">{{ cleanStrings(person.concerns).length }}</span></div>
            <ul v-if="cleanStrings(person.concerns).length > 0" class="sh-point-list">
              <li v-for="(c, ci) in cleanStrings(person.concerns)" :key="ci" class="sh-point">
                <span class="sh-bullet" aria-hidden="true"></span>
                <span class="sh-point-text">{{ c }}</span>
              </li>
            </ul>
            <div v-else class="m-hint-line m-muted">未提及</div>
          </div>

          <div class="sh-section">
            <div class="m-subtitle">诉求 <span class="sh-count">{{ cleanStrings(person.demands).length }}</span></div>
            <ul v-if="cleanStrings(person.demands).length > 0" class="sh-point-list is-demand">
              <li v-for="(d, di) in cleanStrings(person.demands)" :key="di" class="sh-point">
                <span class="sh-bullet" aria-hidden="true"></span>
                <span class="sh-point-text">{{ d }}</span>
              </li>
            </ul>
            <div v-else class="m-hint-line m-muted">未提及</div>
          </div>
        </article>
      </div>
    </section>

    <!-- 共识 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">🤝</span>
        <span class="m-block-title">共识</span>
        <span class="m-block-count">{{ agreements.length }} 项</span>
      </div>
      <div v-if="agreements.length === 0" class="m-empty">暂无达成一致的要点</div>
      <div v-else class="m-list">
        <article v-for="(item, idx) in agreements" :key="idx" class="m-card agreement-card">
          <div class="agreement-row">
            <span class="m-number">{{ idx + 1 }}</span>
            <div class="agreement-body">
              <div class="agreement-point">
                {{ item.point || '—' }}
                <EvidenceBadges :ids="item.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
              </div>
              <div v-if="cleanStrings(item.parties).length > 0" class="agreement-parties">
                <span class="party-label">参与方</span>
                <span v-for="(p, pi) in cleanStrings(item.parties)" :key="pi" class="party-chip">
                  {{ p }}
                </span>
              </div>
            </div>
          </div>
        </article>
      </div>
    </section>

    <!-- 分歧 -->
    <section class="m-block">
      <div class="m-block-head">
        <span class="m-block-icon" aria-hidden="true">⚡</span>
        <span class="m-block-title">分歧</span>
        <span class="m-block-count">{{ disagreements.length }} 项</span>
      </div>
      <div v-if="disagreements.length === 0" class="m-empty">暂无分歧</div>
      <div v-else class="m-list">
        <article v-for="(item, idx) in disagreements" :key="idx" class="m-card disagreement-card">
          <div class="disagreement-issue">
            <span class="m-number">{{ idx + 1 }}</span>
            <span class="disagreement-issue-text">{{ item.issue || '未命名分歧' }}</span>
          </div>

          <div v-if="Array.isArray(item.views) && item.views.length > 0" class="views-grid">
            <div v-for="(view, vi) in item.views" :key="vi" class="view-card">
              <div class="view-speaker">
                <span class="view-speaker-name">{{ view.speaker || '未知发言人' }}</span>
                <EvidenceBadges :ids="view.evidence_segment_ids" :segments="segments" :on-seek="onSeek" />
              </div>
              <p class="m-text view-text">{{ view.view || '—' }}</p>
            </div>
          </div>
          <div v-else class="m-empty">暂无各方观点</div>

          <div class="resolution" :class="{ 'resolution-none': !item.resolution }">
            <span class="resolution-label">解决结果</span>
            <span class="resolution-text">{{ item.resolution || '未明确' }}</span>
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

.stakeholder-view {
  min-width: 0;
}

// ---- 角色卡片：单列全宽纵向排列 ----
.stakeholder-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.stakeholder-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  padding: 14px 16px;
  border: 1px solid var(--color-stone-200);
  border-radius: 14px;
  background: #FFFFFF;
}

.sh-head {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.sh-avatar {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  font-weight: 700;
  color: #FFFFFF;
  flex-shrink: 0;
  background: #5B8DEF;
}

.sh-avatar-0 { background: #C68A75; }
.sh-avatar-1 { background: #2F9BB8; }
.sh-avatar-2 { background: #5B8DEF; }
.sh-avatar-3 { background: #7C6FD1; }
.sh-avatar-4 { background: #3FA66F; }
.sh-avatar-5 { background: #C46A9E; }

.sh-identity {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}

.sh-speaker {
  font-size: 14px;
  font-weight: 700;
  color: var(--color-stone-800);
  line-height: 1.45;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.sh-role {
  max-width: 100%;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--color-stone-100);
  color: var(--color-stone-600);
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.7;
  white-space: normal;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.sh-section {
  min-width: 0;
}

.sh-count {
  margin-left: 2px;
  font-weight: 500;
  color: var(--color-stone-400);
}

.sh-position {
  font-size: 13.5px;
  overflow-wrap: anywhere;
}

// 关注点 / 诉求：纵向列表项，自然换行
.sh-point-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.sh-point {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
  padding: 7px 10px;
  border-radius: 9px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-100);
}

.sh-bullet {
  flex-shrink: 0;
  width: 5px;
  height: 5px;
  margin-top: 8px;
  border-radius: 50%;
  background: var(--color-stone-400);
}

.sh-point-list.is-demand .sh-bullet {
  background: #3B6FD4;
}

.sh-point-text {
  flex: 1;
  min-width: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--color-stone-700);
  white-space: normal;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.sh-point-list.is-demand .sh-point {
  background: #F5F8FF;
  border-color: #E3ECFA;
}

// ---- 共识 ----
.agreement-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}

.agreement-body {
  flex: 1;
  min-width: 0;
}

.agreement-point {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.65;
  color: var(--color-stone-800);
  word-break: break-word;
  overflow-wrap: anywhere;
}

.agreement-parties {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
}

.party-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-stone-400);
}

.party-chip {
  max-width: 100%;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--color-stone-100);
  color: var(--color-stone-600);
  font-size: 12px;
  line-height: 1.7;
  white-space: normal;
  word-break: break-word;
  overflow-wrap: anywhere;
}

// ---- 分歧 ----
.disagreement-issue {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 10px;
  min-width: 0;
}

.disagreement-issue-text {
  flex: 1;
  min-width: 0;
  font-size: 14.5px;
  font-weight: 700;
  line-height: 1.55;
  color: var(--color-stone-800);
  word-break: break-word;
  overflow-wrap: anywhere;
}

.views-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
  min-width: 0;
}

.view-card {
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-100);
  min-width: 0;
}

.view-speaker {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
  min-width: 0;
}

.view-speaker-name {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--color-stone-700);
  min-width: 0;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.view-text {
  font-size: 13.5px;
  overflow-wrap: anywhere;
}

.resolution {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 10px;
  padding: 8px 12px;
  border-radius: 10px;
  background: #ECFDF5;
  font-size: 13px;
  line-height: 1.6;
  color: #065F46;

  &.resolution-none {
    background: var(--color-stone-100);
    color: var(--color-stone-500);
  }
}

.resolution-label {
  flex-shrink: 0;
  font-weight: 700;
}

.resolution-text {
  flex: 1;
  min-width: 0;
  word-break: break-word;
  overflow-wrap: anywhere;
}

@media (max-width: 640px) {
  .views-grid {
    grid-template-columns: 1fr;
  }
}
</style>
