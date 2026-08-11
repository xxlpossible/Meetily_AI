import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/composables/useMeetingWebSocket.ts')

let nextTimerId = 1
const timers = new Map()
globalThis.setTimeout = (callback, delay = 0) => {
  const id = nextTimerId++
  timers.set(id, { callback, delay, cleared: false })
  return id
}
globalThis.clearTimeout = (id) => {
  const timer = timers.get(id)
  if (timer) timer.cleared = true
}

function runTimerWithDelay(delay) {
  const entry = [...timers.entries()].find(
    ([, timer]) => !timer.cleared && timer.delay === delay,
  )
  assert.ok(entry, `No active ${delay}ms timer was scheduled`)
  const [id, timer] = entry
  timers.delete(id)
  timer.callback()
}

class FakeWebSocket {
  static CONNECTING = 0
  static OPEN = 1
  static CLOSING = 2
  static CLOSED = 3
  static instances = []

  constructor(url) {
    this.url = url
    this.readyState = FakeWebSocket.CONNECTING
    this.sent = []
    this.onopen = null
    this.onmessage = null
    this.onclose = null
    this.onerror = null
    FakeWebSocket.instances.push(this)
  }

  send(payload) {
    if (this.readyState !== FakeWebSocket.OPEN) throw new Error('socket is not open')
    this.sent.push(payload)
  }

  close() {
    this.readyState = FakeWebSocket.CLOSED
  }

  open() {
    this.readyState = FakeWebSocket.OPEN
    this.onopen?.()
  }

  closeFromServer(code) {
    this.readyState = FakeWebSocket.CLOSED
    this.onclose?.({ code })
  }
}

globalThis.WebSocket = FakeWebSocket

const bundled = await build({
  entryPoints: [source],
  bundle: true,
  format: 'esm',
  platform: 'node',
  write: false,
  logLevel: 'silent',
})
const moduleUrl = `data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].text).toString('base64')}`
const { useMeetingWebSocket } = await import(moduleUrl)

const captureSessionId = Uint8Array.from([
  0, 1, 2, 3, 4, 5, 6, 7,
  8, 9, 10, 11, 12, 13, 14, 15,
])

function audioFrame(value, startSample) {
  return {
    captureSessionId,
    startSample,
    pcm: Int16Array.from([value]).buffer,
  }
}

function decodeAudioFrame(payload) {
  const encoded = new Uint8Array(payload)
  assert.deepEqual([...encoded.slice(0, 4)], [77, 80, 67, 49])
  return {
    startSample: Number(new DataView(encoded.buffer).getBigUint64(20, true)),
    value: new DataView(encoded.buffer).getInt16(28, true),
  }
}

const messages = []
const closes = []
const meetingSocket = useMeetingWebSocket()
let currentToken = 'first-token'
meetingSocket.connect(
  () => `wss://meeting.test.invalid/ws?token=${currentToken}`,
  (message) => messages.push(message),
  (code) => closes.push(code),
)

const firstSocket = FakeWebSocket.instances[0]
assert.equal(firstSocket.url, 'wss://meeting.test.invalid/ws?token=first-token')
const startupPcm = audioFrame(99, 0)
assert.equal(meetingSocket.sendAudio(startupPcm), true, 'startup PCM should be buffered')
firstSocket.open()
assert.deepEqual(decodeAudioFrame(firstSocket.sent[0]), { startSample: 0, value: 99 })
assert.equal(meetingSocket.connected.value, true)

firstSocket.closeFromServer(1006)
assert.equal(meetingSocket.connected.value, false)
assert.equal(meetingSocket.reconnecting.value, true)
assert.deepEqual(closes, [1006])
currentToken = 'refreshed-token'

// Queue ten frames while disconnected. The production queue retains the most
// recent eight, preventing stale transcript catch-up after a long outage.
for (let value = 1; value <= 10; value += 1) {
  assert.equal(meetingSocket.sendAudio(audioFrame(value, value * 4096)), true)
}

runTimerWithDelay(1000)
assert.equal(FakeWebSocket.instances.length, 2)
const secondSocket = FakeWebSocket.instances[1]
assert.equal(
  secondSocket.url,
  'wss://meeting.test.invalid/ws?token=refreshed-token',
  'each reconnect must resolve a fresh URL/token',
)
secondSocket.open()
assert.deepEqual(
  secondSocket.sent.map(decodeAudioFrame),
  [3, 4, 5, 6, 7, 8, 9, 10].map((value) => ({
    startSample: value * 4096,
    value,
  })),
)
assert.equal(meetingSocket.reconnecting.value, false)

assert.equal(meetingSocket.sendSignal(2, 'offer', { sdp: 'test' }), true)
assert.deepEqual(JSON.parse(secondSocket.sent.at(-1)), {
  to_user_id: 2,
  signal_type: 'offer',
  data: { sdp: 'test' },
})

meetingSocket.disconnect()
assert.equal(meetingSocket.sendAudio(audioFrame(11, 11 * 4096)), false)
assert.equal(meetingSocket.connected.value, false)
assert.equal(meetingSocket.reconnecting.value, false)

// Authentication/meeting terminal errors must not spin forever.
meetingSocket.connect('wss://meeting.test.invalid/ws', () => {})
const terminalSocket = FakeWebSocket.instances.at(-1)
terminalSocket.open()
terminalSocket.closeFromServer(4401)
assert.equal(meetingSocket.reconnecting.value, false)

console.log('PASS meeting WebSocket reconnect, PCM buffering, and terminal-close handling')
