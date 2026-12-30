// ============================================================
// 说话人配色 — 实时转录中不同说话人使用不同名字颜色
// 配色参考会议纪要详情页实时转录列表：暖橙 / 蓝青 / 蓝 / 紫 / 绿 / 粉 ...
// ============================================================

export const SPEAKER_COLOR_PALETTE = [
  '#C68A75', // 暖橙（说话人1）
  '#2F9BB8', // 蓝青（说话人2）
  '#5B8DEF', // 蓝
  '#7C6FD1', // 紫
  '#3FA66F', // 绿
  '#C46A9E', // 粉
  '#B08A3E', // 棕黄
  '#4F9A94', // 青绿
] as const

/** 去掉说话人名外层的方括号（如 "[test0822]" -> "test0822"） */
export function stripSpeakerBrackets(name: string | null | undefined): string {
  return (name || '').replace(/^\[|\]$/g, '').trim()
}

/** 按出现顺序为说话人分配颜色（index 从 0 开始循环取色） */
export function getSpeakerColorByIndex(index: number): string {
  if (!Number.isFinite(index) || index < 0) return SPEAKER_COLOR_PALETTE[0]
  return SPEAKER_COLOR_PALETTE[index % SPEAKER_COLOR_PALETTE.length]
}

/** 将原始时间戳字符串归一化为参考图的单时间点（如 "[00:00 ~ 00:02]" -> "00:00"） */
export function normalizeTranscriptTime(raw: string): string {
  const inner = trimTimeBrackets(raw)
  const parts = inner.split('~')
  return (parts[0] || inner).trim()
}

function trimTimeBrackets(raw: string): string {
  return (raw || '').replace(/^\[\s*/, '').replace(/\s*\]$/, '').trim()
}
