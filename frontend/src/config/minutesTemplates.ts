// ============================================================
// 会议纪要模板元数据（与后端 TEMPLATE_LABELS 保持一致）
// 卡片文案参照设计稿：标题、简介、角色标签（badge）、能力标签（tags）、图标键
// ============================================================

import type { MinutesTemplate } from '@/api/types'

export interface MinutesTemplateTag {
  text: string
  /** 色调：决定标签的边框/文字颜色 */
  tone: 'blue' | 'purple' | 'green' | 'orange' | 'cyan' | 'red'
}

export interface MinutesTemplateMeta {
  value: MinutesTemplate
  /** 完整标题（卡片主标题 / 按钮文案） */
  label: string
  /** 短名称（列表标签、窄屏按钮等空间受限处） */
  shortLabel: string
  /** 简述（下拉/提示） */
  description: string
  /** 卡片简介（较完整） */
  summary: string
  /** 描述中需要加粗的关键词 */
  emphasis?: string[]
  /** 右上角角色徽标（文案 + 色系） */
  badge: { text: string; tone: 'dark' | 'blue' | 'orange' | 'green' }
  /** 底部能力标签 */
  tags: MinutesTemplateTag[]
  /** 图标键（MinutesTemplateIcon 组件使用） */
  icon: 'drucker' | 'cornell' | 'stakeholder' | 'okr'
  /** 结构提示 */
  hint: string
}

export const MINUTES_TEMPLATES: MinutesTemplateMeta[] = [
  {
    value: 'drucker',
    label: '高效会议纪要（德鲁克有效会议）',
    shortLabel: '德鲁克会议纪要',
    description: '以贡献为导向：目的、决定、行动承诺、遗留问题',
    summary:
      '源自“现代管理学之父”彼得·德鲁克在《卓有成效的管理者》中提出的理念，强调会议应以贡献为导向，明确目的并锁定结论与行动承诺。',
    emphasis: ['贡献为导向'],
    badge: { text: '使用中', tone: 'dark' },
    tags: [
      { text: '全面细节', tone: 'cyan' },
      { text: '结构化输出', tone: 'purple' },
    ],
    icon: 'drucker',
    hint: '适合常规例会、项目推进会的决议与行动跟进',
  },
  {
    value: 'cornell',
    label: '康奈尔笔记（Cornell Notes）',
    shortLabel: '康奈尔笔记',
    description: '线索 + 笔记 + 总结 + 自测题，便于复习回顾',
    summary:
      '康奈尔笔记法由教育学教授沃尔特·鲍克于20世纪40年代研发，目前是全球知名度最高的笔记方法论之一。三分区结构配合线索自测，帮助学习者主动回顾、巩固记忆。',
    emphasis: ['全球知名度最高的笔记方法论之一', '三分区结构配合线索自测，帮助学习者主动回顾、巩固记忆'],
    badge: { text: '学生', tone: 'blue' },
    tags: [
      { text: '“三分区”格式', tone: 'blue' },
      { text: '流水账变知识资产', tone: 'orange' },
    ],
    icon: 'cornell',
    hint: '适合培训、分享、学习型会议的记录与复盘',
  },
  {
    value: 'stakeholder',
    label: '角色总结纪要',
    shortLabel: '角色总结纪要',
    description: '按发言人归纳立场、关切、诉求，分歧逐方对照',
    summary:
      '借鉴项目管理中的利益相关者分析框架，按发言人归纳各方立场、关注点与诉求，梳理观点关联和分歧，方便会后对照不同角色的意见，追溯来源。',
    emphasis: ['利益相关者分析框架', '按发言人归纳', '对照不同角色'],
    badge: { text: '秘书', tone: 'orange' },
    tags: [
      { text: '角色观点总结', tone: 'red' },
      { text: '立场对照', tone: 'green' },
    ],
    icon: 'stakeholder',
    hint: '适合多方沟通、需求评审、谈判类会议',
  },
  {
    value: 'okr',
    label: '例会/复盘纪要（OKR目标与关键结果法）',
    shortLabel: 'OKR复盘纪要',
    description: '目标、关键结果、进展、信心指数、风险阻塞',
    summary:
      '借鉴安迪·格鲁夫倡导、经谷歌等企业推广的OKR目标管理方法，现为全球科技企业普遍采用的目标管理方法。其结构，天然适配周期例会、季度复盘等场景的转写整理。',
    emphasis: ['目标管理方法', '周期例会、季度复盘'],
    badge: { text: '项目团队', tone: 'blue' },
    tags: [
      { text: '目标对齐', tone: 'blue' },
      { text: '进度跟踪', tone: 'purple' },
    ],
    icon: 'okr',
    hint: '适合季度复盘、目标对齐与进度同步会议',
  },
]

export const DEFAULT_MINUTES_TEMPLATE: MinutesTemplate = 'drucker'

const TEMPLATE_LABEL_MAP: Record<string, string> = MINUTES_TEMPLATES.reduce(
  (acc, item) => {
    acc[item.value] = item.label
    return acc
  },
  {} as Record<string, string>,
)

/** 模板标识 → 完整标题（未知值原样返回） */
export function getMinutesTemplateLabel(template: string | null | undefined): string {
  if (!template) return '高效会议纪要（德鲁克有效会议）'
  return TEMPLATE_LABEL_MAP[template] || template
}

/** 模板标识 → 短名称（列表标签等空间受限处） */
export function getMinutesTemplateShortLabel(template: string | null | undefined): string {
  return getMinutesTemplateMeta(template).shortLabel
}

/** 模板元数据（未知值回退默认模板） */
export function getMinutesTemplateMeta(template: string | null | undefined): MinutesTemplateMeta {
  return (
    MINUTES_TEMPLATES.find((t) => t.value === template) ||
    MINUTES_TEMPLATES.find((t) => t.value === DEFAULT_MINUTES_TEMPLATE) ||
    MINUTES_TEMPLATES[0]
  )
}

/** 是否为合法模板标识 */
export function isMinutesTemplate(value: unknown): value is MinutesTemplate {
  return typeof value === 'string' && value in TEMPLATE_LABEL_MAP
}

/** 归一化模板值（未知值回退默认模板） */
export function normalizeMinutesTemplate(value: unknown): MinutesTemplate {
  return isMinutesTemplate(value) ? value : DEFAULT_MINUTES_TEMPLATE
}

/** 把简介按 emphasis 关键词分段（用于加粗高亮渲染） */
export function splitSummaryByEmphasis(
  summary: string,
  emphasis: string[] = [],
): Array<{ text: string; strong: boolean }> {
  const keys = emphasis.filter(Boolean).sort((a, b) => b.length - a.length)
  if (keys.length === 0) return [{ text: summary, strong: false }]
  const segments: Array<{ text: string; strong: boolean }> = []
  let cursor = 0
  while (cursor < summary.length) {
    let nextIndex = -1
    let nextKey = ''
    for (const key of keys) {
      const idx = summary.indexOf(key, cursor)
      if (idx !== -1 && (nextIndex === -1 || idx < nextIndex)) {
        nextIndex = idx
        nextKey = key
      }
    }
    if (nextIndex === -1) {
      segments.push({ text: summary.slice(cursor), strong: false })
      break
    }
    if (nextIndex > cursor) {
      segments.push({ text: summary.slice(cursor, nextIndex), strong: false })
    }
    segments.push({ text: nextKey, strong: true })
    cursor = nextIndex + nextKey.length
  }
  return segments
}
