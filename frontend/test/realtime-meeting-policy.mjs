import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/utils/meetingRealtime.ts')

const bundled = await build({
  entryPoints: [source],
  bundle: true,
  format: 'esm',
  platform: 'node',
  write: false,
  logLevel: 'silent',
})
const moduleUrl = `data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].text).toString('base64')}`
const {
  createMeetingLifecycleGuard,
  getTerminalMeetingCloseAction,
  loadMeetingRtcConfiguration,
  reconcileParticipantSnapshot,
} = await import(moduleUrl)

const turnConfiguration = {
  iceServers: [
    { urls: ['stun:turn.test.invalid:3478'] },
    {
      urls: ['turn:turn.test.invalid:3478?transport=udp'],
      username: 'temporary-user',
      credential: 'temporary-credential',
    },
  ],
}

let attempts = 0
const retriedConfiguration = await loadMeetingRtcConfiguration(
  async () => {
    attempts += 1
    if (attempts === 1) throw new Error('transient failure')
    return turnConfiguration
  },
  { attempts: 2, retryDelayMs: 0, requireTurn: true },
)
assert.equal(attempts, 2, 'ICE configuration should retry a transient failure')
assert.deepEqual(retriedConfiguration, turnConfiguration)

await assert.rejects(
  () =>
    loadMeetingRtcConfiguration(
      async () => ({ iceServers: [{ urls: 'stun:stun.test.invalid:3478' }] }),
      { attempts: 2, retryDelayMs: 0, requireTurn: true },
    ),
  /TURN|中继/,
  'production policy must reject a STUN-only configuration',
)

const participants = new Map([
  [1, { id: 1, username: 'A' }],
  [2, { id: 2, username: 'B' }],
  [3, { id: 3, username: 'old C' }],
])
const removed = []
reconcileParticipantSnapshot(
  participants,
  [
    { id: 1, username: 'A' },
    { id: 3, username: 'new C' },
    { id: 4, username: 'D' },
  ],
  (id) => removed.push(id),
)
assert.deepEqual(removed, [2], 'snapshot reconciliation must report departed participants')
assert.deepEqual([...participants.keys()], [1, 3, 4])
assert.equal(participants.get(3).username, 'new C', 'snapshot data must replace stale data')

const lifecycle = createMeetingLifecycleGuard()
let cleanupCalls = 0
assert.equal(lifecycle.stopIfDisposed(() => cleanupCalls += 1), false)
lifecycle.dispose()
assert.equal(lifecycle.stopIfDisposed(() => cleanupCalls += 1), true)
assert.equal(cleanupCalls, 1, 'a resource acquired after disposal must be cleaned immediately')

assert.deepEqual(getTerminalMeetingCloseAction(4400), {
  message: '会议连接参数无效',
  route: '/dashboard',
})
assert.equal(getTerminalMeetingCloseAction(1006), null)

console.log('PASS realtime meeting TURN policy, participant snapshots, and lifecycle guard')
