import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/composables/useMeetingWebSocket.ts')

class FakeWebSocket {
  static OPEN = 1
  static CLOSED = 3
  static instances = []

  constructor() {
    this.readyState = 0
    this.sent = []
    FakeWebSocket.instances.push(this)
  }

  send(payload) { this.sent.push(payload) }
  close() { this.readyState = FakeWebSocket.CLOSED }
  open() {
    this.readyState = FakeWebSocket.OPEN
    this.onopen?.()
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

const meetingSocket = useMeetingWebSocket()
meetingSocket.connect('wss://meeting.test.invalid/ws', () => {})
const socket = FakeWebSocket.instances[0]
socket.open()

const frame = {
  captureSessionId: Uint8Array.from([
    0, 1, 2, 3, 4, 5, 6, 7,
    8, 9, 10, 11, 12, 13, 14, 15,
  ]),
  startSample: 8192,
  pcm: Int16Array.from([1234]).buffer,
}
assert.equal(meetingSocket.sendAudio(frame), true)

const encoded = new Uint8Array(socket.sent[0])
assert.deepEqual([...encoded.slice(0, 4)], [77, 80, 67, 49])
assert.deepEqual([...encoded.slice(4, 20)], [...frame.captureSessionId])
assert.equal(new DataView(encoded.buffer).getBigUint64(20, true), 8192n)
assert.deepEqual([...encoded.slice(28)], [210, 4])

meetingSocket.disconnect()
console.log('PASS meeting WebSocket transports sample-positioned PCM frames')
