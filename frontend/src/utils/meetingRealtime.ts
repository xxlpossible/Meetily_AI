export interface MeetingLifecycleGuard {
  dispose: () => void
  isDisposed: () => boolean
  stopIfDisposed: (cleanup?: () => void) => boolean
}

export interface LoadMeetingRtcConfigurationOptions {
  attempts?: number
  retryDelayMs?: number
  requireTurn?: boolean
  sleep?: (delayMs: number) => Promise<void>
}

interface IdentifiedParticipant {
  id: number
}

interface SequencedTranscript {
  sequence?: number
}

export interface TerminalMeetingCloseAction {
  message: string
  route: '/login' | '/dashboard'
}

/** Advance a server-synchronized meeting clock without depending on client/server wall-clock alignment. */
export function calculateMeetingElapsedSeconds(
  snapshotElapsedSeconds: number,
  synchronizedAtMs: number,
  nowMs = Date.now(),
): number {
  const base = Number.isFinite(snapshotElapsedSeconds)
    ? Math.max(0, Math.floor(snapshotElapsedSeconds))
    : 0
  const delta = Number.isFinite(synchronizedAtMs)
    ? Math.max(0, Math.floor((nowMs - synchronizedAtMs) / 1000))
    : 0
  return base + delta
}

/** Merge snapshot and live final transcripts by their room-wide sequence number. */
export function mergeTranscriptHistory<T extends SequencedTranscript>(
  current: readonly T[],
  snapshot: readonly T[],
): T[] {
  const sequenced = new Map<number, T>()
  const unsequenced: T[] = []

  // Snapshot is authoritative for old entries; current wins on an equal
  // sequence so a live event racing with hydration is never rolled back.
  for (const entry of [...snapshot, ...current]) {
    if (Number.isInteger(entry.sequence)) {
      sequenced.set(entry.sequence as number, entry)
    } else {
      unsequenced.push(entry)
    }
  }

  return [
    ...[...sequenced.entries()]
      .sort(([left], [right]) => left - right)
      .map(([, entry]) => entry),
    ...unsequenced,
  ]
}

function wait(delayMs: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, delayMs))
}

function iceServerUrls(server: RTCIceServer): string[] {
  return Array.isArray(server.urls) ? server.urls : [server.urls]
}

export function hasTurnServer(configuration: RTCConfiguration): boolean {
  return Boolean(
    configuration.iceServers?.some((server) =>
      iceServerUrls(server).some((url) => /^turns?:/i.test(url)),
    ),
  )
}

export function getTerminalMeetingCloseAction(
  code: number,
): TerminalMeetingCloseAction | null {
  switch (code) {
    case 4400:
      return { message: '会议连接参数无效', route: '/dashboard' }
    case 4401:
      return { message: '认证失败，请重新登录', route: '/login' }
    case 4403:
      return { message: '无权加入该会议', route: '/dashboard' }
    case 4404:
      return { message: '会议不存在或已结束', route: '/dashboard' }
    default:
      return null
  }
}

/**
 * Load the ICE configuration on the meeting critical path.
 *
 * A production meeting cannot safely degrade to STUN-only: peers behind some
 * NAT/firewall combinations would join successfully but never form a full mesh.
 */
export async function loadMeetingRtcConfiguration(
  loader: () => Promise<RTCConfiguration>,
  options: LoadMeetingRtcConfigurationOptions = {},
): Promise<RTCConfiguration> {
  const attempts = Math.max(1, Math.floor(options.attempts ?? 2))
  const retryDelayMs = Math.max(0, options.retryDelayMs ?? 300)
  const requireTurn = options.requireTurn ?? true
  const sleep = options.sleep ?? wait

  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      const configuration = await loader()
      if (!configuration.iceServers?.length) {
        throw new Error('ICE server list is empty')
      }
      if (requireTurn && !hasTurnServer(configuration)) {
        throw new Error('TURN server is required')
      }
      return configuration
    } catch {
      if (attempt < attempts) {
        await sleep(retryDelayMs)
      }
    }
  }

  if (requireTurn) {
    throw new Error('WebRTC TURN 中继服务不可用，请稍后重试或联系管理员')
  }
  throw new Error('WebRTC ICE 服务不可用，请稍后重试')
}

/** Apply an authoritative participant snapshot and report every departed user. */
export function reconcileParticipantSnapshot<T extends IdentifiedParticipant>(
  target: Map<number, T>,
  snapshot: T[],
  onRemoved?: (userId: number, participant: T) => void,
): void {
  const currentIds = new Set(snapshot.map((participant) => participant.id))

  for (const [userId, participant] of target) {
    if (!currentIds.has(userId)) {
      target.delete(userId)
      onRemoved?.(userId, participant)
    }
  }

  for (const participant of snapshot) {
    target.set(participant.id, participant)
  }
}

/** Guard resources acquired after an async Vue setup has already been disposed. */
export function createMeetingLifecycleGuard(): MeetingLifecycleGuard {
  let disposed = false

  return {
    dispose(): void {
      disposed = true
    },
    isDisposed(): boolean {
      return disposed
    },
    stopIfDisposed(cleanup?: () => void): boolean {
      if (!disposed) return false
      cleanup?.()
      return true
    },
  }
}
