import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/composables/useAudioCapture.ts')

class FakeAudioNode {
  connect() {}
  disconnect() {}
}

class FakeProcessor extends FakeAudioNode {
  onaudioprocess = null

  emit(samples) {
    this.onaudioprocess?.({
      inputBuffer: { getChannelData: () => Float32Array.from(samples) },
    })
  }
}

const processor = new FakeProcessor()
const stream = {
  getTracks: () => [{ stop() {} }],
  getAudioTracks: () => [{ enabled: true }],
}

globalThis.window = { isSecureContext: true }
Object.defineProperty(globalThis, 'navigator', {
  configurable: true,
  value: { mediaDevices: { getUserMedia: async () => stream } },
})
globalThis.AudioContext = class {
  destination = new FakeAudioNode()
  createMediaStreamSource() { return new FakeAudioNode() }
  createScriptProcessor() { return processor }
  createGain() { return { ...new FakeAudioNode(), gain: { value: 1 }, connect() {} } }
  async close() {}
}

const bundled = await build({
  entryPoints: [source],
  bundle: true,
  format: 'esm',
  platform: 'node',
  write: false,
  logLevel: 'silent',
})
const moduleUrl = `data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].text).toString('base64')}`
const { useAudioCapture } = await import(moduleUrl)

const received = []
const capture = useAudioCapture()
await capture.start((frame) => received.push(frame))

processor.emit([0.25, -0.25, 0.5, -0.5])
processor.emit([0.1, 0.2, 0.3, 0.4])

assert.equal(received.length, 2)
assert.equal(received[0].startSample, 0)
assert.equal(received[1].startSample, 4)
assert.equal(received[0].captureSessionId.byteLength, 16)
assert.deepEqual(
  [...received[1].captureSessionId],
  [...received[0].captureSessionId],
  'all frames from one capture lifecycle must share an identity',
)
assert.equal(received[0].pcm.byteLength, 8)
assert.equal(received[1].pcm.byteLength, 8)

capture.stop()
console.log('PASS audio capture preserves sample positions across discarded frames')
