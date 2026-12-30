// ============================================================
// 四模板纪要 → Markdown 纯函数（导出 Markdown / 复制 / 下载 .txt 复用）
// 结构契约见 backend/agent/minutes/schemas.py
// ============================================================

import type { MinutesTemplate } from '@/api/types'

type AnyRecord = Record<string, any>

function str(value: unknown): string {
  return typeof value === 'string' ? value.trim() : value === null || value === undefined ? '' : String(value)
}

function list<T = any>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : []
}

/** 证据引用格式：[seg-3, seg-5]；无证据返回空串 */
function evidenceRef(ids: unknown): string {
  const nums = list<number>(ids)
    .filter((n) => Number.isInteger(n))
    .map((n) => `seg-${n}`)
  return nums.length > 0 ? ` 〔${nums.join('、')}〕` : ''
}

function cell(value: unknown, fallback = '—'): string {
  const text = str(value)
  if (!text) return fallback
  return text.replace(/\|/g, '\\|').replace(/\r?\n/g, '<br>')
}

const PRIORITY_LABEL: Record<string, string> = {
  high: '高',
  medium: '中',
  low: '低',
}

function priorityLabel(value: unknown): string {
  const key = str(value)
  return PRIORITY_LABEL[key] || '—'
}

function uncertaintiesSection(uncertainties: unknown): string[] {
  const items = list(uncertainties).map((u) => str(u)).filter(Boolean)
  if (items.length === 0) return []
  return ['', '## 不确定事项', ...items.map((u) => `- ${u}`)]
}

/** 德鲁克有效会议 */
export function druckerToMarkdown(content: AnyRecord | null | undefined): string {
  const c = content || {}
  const lines: string[] = []

  lines.push('## 会议目的', '', str(c.meeting_purpose) || '—', '')

  lines.push('## 决定')
  const decisions = list<AnyRecord>(c.decisions)
  if (decisions.length === 0) {
    lines.push('', '暂无决定')
  } else {
    lines.push('')
    decisions.forEach((d, i) => {
      lines.push(`${i + 1}. **${str(d.decision) || '—'}**${evidenceRef(d.evidence_segment_ids)}`)
      if (str(d.rationale)) lines.push(`   - 理由：${str(d.rationale)}`)
    })
  }
  lines.push('')

  lines.push('## 行动项')
  const actions = list<AnyRecord>(c.action_items)
  if (actions.length === 0) {
    lines.push('', '暂无行动项')
  } else {
    lines.push('', '| 任务 | 负责人 | 期限 | 优先级 | 证据 |', '| --- | --- | --- | --- | --- |')
    actions.forEach((a) => {
      lines.push(
        `| ${cell(a.task)} | ${cell(a.owner)} | ${cell(a.due_date)} | ${priorityLabel(a.priority)} | ${evidenceRef(a.evidence_segment_ids).replace(/[〔〕]/g, '').trim() || '—'} |`,
      )
    })
  }
  lines.push('')

  lines.push('## 遗留问题')
  const questions = list<AnyRecord>(c.open_questions)
  if (questions.length === 0) {
    lines.push('', '暂无遗留问题')
  } else {
    lines.push('')
    questions.forEach((q, i) => {
      lines.push(`${i + 1}. **${str(q.question) || '—'}**${evidenceRef(q.evidence_segment_ids)}`)
      if (str(q.context)) lines.push(`   - 背景：${str(q.context)}`)
    })
  }
  lines.push('')

  lines.push('## 下一步', '', str(c.next_steps) || '—')
  lines.push(...uncertaintiesSection(c.uncertainties))

  return lines.join('\n')
}

/** 康奈尔笔记 */
export function cornellToMarkdown(content: AnyRecord | null | undefined): string {
  const c = content || {}
  const lines: string[] = []
  const notes = list<AnyRecord>(c.notes)
  const cues = list<AnyRecord>(c.cues)

  lines.push('## 线索')
  if (cues.length === 0) {
    lines.push('', '暂无线索')
  } else {
    lines.push('')
    cues.forEach((cue) => {
      const refs = list<number>(cue.note_refs)
        .filter((n) => Number.isInteger(n) && n >= 0 && n < notes.length)
        .map((n) => `#${n + 1}`)
      lines.push(`- ${str(cue.cue) || '—'}${refs.length ? `（关联笔记 ${refs.join('、')}）` : ''}`)
    })
  }
  lines.push('')

  lines.push('## 笔记')
  if (notes.length === 0) {
    lines.push('', '暂无笔记')
  } else {
    notes.forEach((note, i) => {
      lines.push('', `### ${i + 1}. ${str(note.topic) || '未命名主题'}${evidenceRef(note.evidence_segment_ids)}`, '', str(note.content) || '—')
    })
  }
  lines.push('')

  lines.push('## 总结', '', str(c.summary) || '—', '')

  lines.push('## 自测复习题')
  const questions = list<AnyRecord>(c.review_questions)
  if (questions.length === 0) {
    lines.push('', '暂无自测题')
  } else {
    lines.push('')
    questions.forEach((q, i) => {
      lines.push(`${i + 1}. **${str(q.question) || '—'}**${evidenceRef(q.evidence_segment_ids)}`)
      lines.push(`   - 答案：${str(q.answer) || '—'}`)
    })
  }
  lines.push(...uncertaintiesSection(c.uncertainties))

  return lines.join('\n')
}

/** 角色总结（Stakeholder） */
export function stakeholderToMarkdown(content: AnyRecord | null | undefined): string {
  const c = content || {}
  const lines: string[] = []
  const stakeholders = list<AnyRecord>(c.stakeholders)

  lines.push('## 角色概览')
  if (stakeholders.length === 0) {
    lines.push('', '暂无角色总结')
  } else {
    stakeholders.forEach((s) => {
      const role = str(s.role_label)
      lines.push('', `### ${str(s.speaker) || '未知发言人'}${role ? `（${role}）` : ''}${evidenceRef(s.evidence_segment_ids)}`, '')
      lines.push(`- **立场**：${str(s.position) || '—'}`)
      const concerns = list(s.concerns).map((x) => str(x)).filter(Boolean)
      const demands = list(s.demands).map((x) => str(x)).filter(Boolean)
      if (concerns.length) lines.push(`- **关注点**：${concerns.join('；')}`)
      if (demands.length) lines.push(`- **诉求**：${demands.join('；')}`)
    })
  }
  lines.push('')

  lines.push('## 共识')
  const agreements = list<AnyRecord>(c.agreements)
  if (agreements.length === 0) {
    lines.push('', '暂无共识')
  } else {
    lines.push('')
    agreements.forEach((a, i) => {
      const parties = list(a.parties).map((p) => str(p)).filter(Boolean)
      lines.push(`${i + 1}. ${str(a.point) || '—'}${parties.length ? `（${parties.join('、')}）` : ''}${evidenceRef(a.evidence_segment_ids)}`)
    })
  }
  lines.push('')

  lines.push('## 分歧')
  const disagreements = list<AnyRecord>(c.disagreements)
  if (disagreements.length === 0) {
    lines.push('', '暂无分歧')
  } else {
    disagreements.forEach((d, i) => {
      lines.push('', `### ${i + 1}. ${str(d.issue) || '未命名分歧'}`, '')
      const views = list<AnyRecord>(d.views)
      views.forEach((v) => {
        lines.push(`- **${str(v.speaker) || '未知发言人'}**：${str(v.view) || '—'}${evidenceRef(v.evidence_segment_ids)}`)
      })
      lines.push(`- **解决结果**：${str(d.resolution) || '未明确'}`)
    })
  }
  lines.push(...uncertaintiesSection(c.uncertainties))

  return lines.join('\n')
}

/** OKR 复盘 */
export function okrToMarkdown(content: AnyRecord | null | undefined): string {
  const c = content || {}
  const lines: string[] = []
  const objectives = list<AnyRecord>(c.objectives)

  lines.push('## 目标与关键结果')
  if (objectives.length === 0) {
    lines.push('', '暂无目标')
  } else {
    objectives.forEach((obj, oi) => {
      lines.push('', `### O${oi + 1}：${str(obj.objective) || '未命名目标'}`, '')
      const krs = list<AnyRecord>(obj.key_results)
      if (krs.length === 0) {
        lines.push('暂无关键结果')
        return
      }
      krs.forEach((kr, ki) => {
        const confidence = Number.isFinite(Number(kr.confidence)) ? Number(kr.confidence) : 0
        lines.push(`#### KR${oi + 1}.${ki + 1}：${str(kr.kr) || '—'}${evidenceRef(kr.evidence_segment_ids)}`, '')
        lines.push(`- **进展**：${str(kr.progress) || '—'}`)
        lines.push(`- **信心指数**：${confidence}/10`)
        lines.push(`- **差距**：${str(kr.gap) || '—'}`)
        const actions = list(kr.next_actions).map((x) => str(x)).filter(Boolean)
        if (actions.length) lines.push(`- **下一步行动**：${actions.join('；')}`)
        lines.push('')
      })
    })
  }

  lines.push('## 风险与阻塞')
  const risks = list<AnyRecord>(c.risks_blockers)
  if (risks.length === 0) {
    lines.push('', '暂无风险与阻塞')
  } else {
    lines.push('', '| 风险/阻塞 | 影响 | 应对措施 | 证据 |', '| --- | --- | --- | --- |')
    risks.forEach((r) => {
      lines.push(
        `| ${cell(r.risk)} | ${cell(r.impact)} | ${cell(r.mitigation, '未明确')} | ${evidenceRef(r.evidence_segment_ids).replace(/[〔〕]/g, '').trim() || '—'} |`,
      )
    })
  }
  lines.push('')

  lines.push('## 复盘备注', '', str(c.review_notes) || '—')
  lines.push(...uncertaintiesSection(c.uncertainties))

  return lines.join('\n')
}

/** 按模板生成纪要 Markdown 正文（无标题前缀，调用方自行添加标题） */
export function minutesToMarkdown(
  template: MinutesTemplate | string | null | undefined,
  content: AnyRecord | null | undefined,
): string {
  if (!content) return ''
  switch (template) {
    case 'cornell':
      return cornellToMarkdown(content)
    case 'stakeholder':
      return stakeholderToMarkdown(content)
    case 'okr':
      return okrToMarkdown(content)
    case 'drucker':
    default:
      return druckerToMarkdown(content)
  }
}
