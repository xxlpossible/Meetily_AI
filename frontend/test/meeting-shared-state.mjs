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
  calculatePrependScrollOffset,
  calculateMeetingElapsedSeconds,
  estimateTranscriptItemHeight,
  findFirstTranscriptGap,
  findTranscriptItemsBeforeFirst,
  getLastTranscriptSequence,
  mergeTranscriptHistoryAvailability,
  mergeTranscriptHistory,
} = await import(moduleUrl)

assert.equal(
  calculateMeetingElapsedSeconds(90, 1_000, 1_000),
  90,
  'a participant joining at 01:30 must not start at zero',
)
assert.equal(
  calculateMeetingElapsedSeconds(90, 1_000, 3_450),
  92,
  'the shared meeting clock should advance from the server snapshot',
)

const snapshotEntry = {
  type: 'transcript',
  sequence: 1,
  speaker_id: 1,
  speaker_name: 'A',
  text: '加入前已经讨论的内容',
  elapsed_seconds: 75,
  is_final: true,
}
const racingLiveEntry = {
  type: 'transcript',
  sequence: 2,
  speaker_id: 1,
  speaker_name: 'A',
  text: '快照发送边界上的内容',
  elapsed_seconds: 90,
  is_final: true,
}

const merged = mergeTranscriptHistory([racingLiveEntry], [snapshotEntry])
assert.deepEqual(
  merged.map((entry) => entry.sequence),
  [1, 2],
  'snapshot hydration must preserve a racing live transcript',
)
assert.deepEqual(
  mergeTranscriptHistory(merged, [snapshotEntry]).map((entry) => entry.sequence),
  [1, 2],
  'reconnect hydration must be idempotent',
)

assert.equal(getLastTranscriptSequence(merged), 2)
assert.equal(
  calculatePrependScrollOffset(320, [80, 96, 112]),
  608,
  'prepending older rows must preserve the visible transcript anchor',
)
assert.equal(estimateTranscriptItemHeight('short'), 96)
assert.ok(
  estimateTranscriptItemHeight('很长的转录文本'.repeat(30)) > 96,
  'virtual rows must reserve enough height for wrapped transcript text',
)
assert.equal(
  findFirstTranscriptGap([
    { sequence: 1 },
    { sequence: 2 },
    { sequence: 205 },
    { sequence: 206 },
  ]),
  205,
  'a long reconnect must page backward from the first missing range',
)
assert.equal(findFirstTranscriptGap([{ sequence: 1 }, { sequence: 2 }]), null)
assert.deepEqual(
  findTranscriptItemsBeforeFirst(
    [{ sequence: 100 }, { sequence: 251 }],
    [{ sequence: 51 }, { sequence: 99 }, { sequence: 111 }, { sequence: 250 }],
  ).map((entry) => entry.sequence),
  [51, 99],
  'gap recovery must shift the viewport only for rows inserted before its old first row',
)
assert.equal(
  mergeTranscriptHistoryAvailability(true, false, [{ sequence: 201 }]),
  true,
  'a reconnect with no missed live rows must preserve an unfinished older-history cursor',
)
assert.equal(
  mergeTranscriptHistoryAvailability(false, true, [{ sequence: 1 }, { sequence: 2 }]),
  false,
  'server history availability is exhausted once the client is contiguous from sequence one',
)

console.log('PASS shared meeting clock and transcript history hydration')
