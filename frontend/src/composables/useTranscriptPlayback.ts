// ============================================================
// useTranscriptPlayback — 音频进度 ↔ 转录句级高亮 / 定位
//
// 输入：segments getter（含 sequence / start_ms / end_ms）与当前播放时间（毫秒）
// 输出：activeSequence（当前播放句）、flashSequence（点击定位后的闪烁高亮）、
//       seekTo(sequence)（定位到该句并触发 onSeek 回调）
// 纯函数 findActiveSegment / findSegmentBySequence 便于单测。
// ============================================================

import { computed, ref, watch } from 'vue'

export interface TranscriptPlaybackSegment {
  sequence: number
  start_ms?: number | null
  end_ms?: number | null
}

export interface TranscriptSeekTarget {
  sequence: number
  /** 目标时间（毫秒，相对会议/音频起点） */
  timeMs: number
}

export interface UseTranscriptPlaybackOptions<T extends TranscriptPlaybackSegment = TranscriptPlaybackSegment> {
  /** 当前转录句列表（按 sequence 或时间升序） */
  segments: () => readonly T[]
  /** 当前播放时间（毫秒） */
  currentTimeMs: () => number
  /** 定位到某句时回调（如设置 audio.currentTime） */
  onSeek?: (target: TranscriptSeekTarget, segment: T) => void
  /** 点击定位后高亮闪烁持续时间（毫秒），默认 1600 */
  flashDurationMs?: number
}

function toFiniteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/** 计算某个转录句的起止毫秒（end_ms 缺失时退化为 start_ms） */
export function getSegmentRange(segment: TranscriptPlaybackSegment): { startMs: number; endMs: number } {
  const startMs = toFiniteNumber(segment.start_ms) ?? 0
  const rawEnd = toFiniteNumber(segment.end_ms)
  const endMs = rawEnd === null ? startMs : Math.max(startMs, rawEnd)
  return { startMs: Math.max(0, startMs), endMs: Math.max(0, endMs) }
}

/**
 * 找到当前时间所在的转录句（timeMs 落在 [start_ms, end_ms] 内）。
 * 多句重叠时取 sequence 更大的（更晚开始的）那一句。
 */
export function findActiveSegment<T extends TranscriptPlaybackSegment>(
  segments: readonly T[],
  timeMs: number,
): T | null {
  if (!Array.isArray(segments) || segments.length === 0) return null
  if (!Number.isFinite(timeMs) || timeMs < 0) return null

  let best: T | null = null
  for (const segment of segments) {
    const startMs = toFiniteNumber(segment.start_ms)
    if (startMs === null) continue
    const rawEnd = toFiniteNumber(segment.end_ms)
    const endMs = rawEnd === null ? startMs : Math.max(startMs, rawEnd)
    if (timeMs >= startMs && timeMs <= endMs) {
      if (!best || segment.sequence >= best.sequence) best = segment
    }
  }
  return best
}

/** 按 sequence 找到对应转录句 */
export function findSegmentBySequence<T extends TranscriptPlaybackSegment>(
  segments: readonly T[],
  sequence: number,
): T | null {
  if (!Array.isArray(segments) || !Number.isInteger(sequence)) return null
  let found: T | null = null
  for (const segment of segments) {
    if (segment.sequence === sequence) {
      found = segment
      break
    }
  }
  return found
}

export function useTranscriptPlayback<T extends TranscriptPlaybackSegment = TranscriptPlaybackSegment>(
  options: UseTranscriptPlaybackOptions<T>,
) {
  const flashDurationMs = options.flashDurationMs ?? 1600

  /** 由播放时间推导出的当前句 */
  const detectedSequence = computed<number | null>(() => {
    const active = findActiveSegment(options.segments(), options.currentTimeMs())
    return active ? active.sequence : null
  })

  /** seek 定位后、音频尚未播放时的临时高亮句 */
  const pendingSequence = ref<number | null>(null)

  /** 点击定位后的闪烁高亮句（定时自动清除） */
  const flashSequence = ref<number | null>(null)
  let flashTimer: ReturnType<typeof setTimeout> | null = null

  watch(detectedSequence, () => {
    // 音频时间已落到新的句子（或离开原句）后，清理 seek 临时高亮
    pendingSequence.value = null
  })

  const activeSequence = computed<number | null>(() => {
    return detectedSequence.value ?? pendingSequence.value
  })

  function clearFlashTimer() {
    if (flashTimer) {
      clearTimeout(flashTimer)
      flashTimer = null
    }
  }

  function clearFlash() {
    clearFlashTimer()
    flashSequence.value = null
  }

  /**
   * 定位到指定转录句：计算起点时间、触发 onSeek、设置高亮与闪烁。
   * @returns 目标时间（毫秒）；找不到该句时返回 null
   */
  function seekTo(sequence: number): number | null {
    const segment = findSegmentBySequence(options.segments(), sequence)
    if (!segment) return null

    const { startMs } = getSegmentRange(segment)
    pendingSequence.value = sequence

    clearFlashTimer()
    flashSequence.value = sequence
    if (flashDurationMs > 0) {
      flashTimer = setTimeout(() => {
        flashTimer = null
        if (flashSequence.value === sequence) flashSequence.value = null
      }, flashDurationMs)
    }

    options.onSeek?.({ sequence, timeMs: startMs }, segment)
    return startMs
  }

  /** 结束临时高亮（如停止播放/切换会议时） */
  function reset() {
    pendingSequence.value = null
    clearFlash()
  }

  return {
    activeSequence,
    flashSequence,
    detectedSequence,
    seekTo,
    reset,
    clearFlash,
  }
}
