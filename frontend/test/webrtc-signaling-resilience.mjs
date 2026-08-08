import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/composables/useWebRTC.ts')

let nextTimerId = 1
const timers = new Map()
const originalSetTimeout = globalThis.setTimeout
const originalClearTimeout = globalThis.clearTimeout
const originalConsoleWarn = console.warn
const originalConsoleError = console.error
globalThis.setTimeout = (callback, delay = 0) => {
  const id = nextTimerId++
  timers.set(id, { callback, delay })
  return id
}
globalThis.clearTimeout = (id) => timers.delete(id)
console.warn = () => {}
console.error = () => {}

class FakeAudio {
  play() { return Promise.resolve() }
  remove() {}
}

class FakeRTCPeerConnection {
  static instances = []
  static failNextAnswer = false

  constructor(config) {
    this.config = config
    this.signalingState = 'stable'
    this.iceConnectionState = 'new'
    this.connectionState = 'new'
    this.localDescription = null
    this.remoteDescription = null
    this.addedCandidates = []
    this.ontrack = null
    this.onicecandidate = null
    this.oniceconnectionstatechange = null
    this.onconnectionstatechange = null
    FakeRTCPeerConnection.instances.push(this)
  }

  addTrack() {}

  async createOffer() {
    return { type: 'offer', sdp: 'offer' }
  }

  async setRemoteDescription(description) {
    this.remoteDescription = description
    this.signalingState = description.type === 'offer' ? 'have-remote-offer' : 'stable'
  }

  async createAnswer() {
    if (FakeRTCPeerConnection.failNextAnswer) {
      FakeRTCPeerConnection.failNextAnswer = false
      throw new Error('answer probe failure')
    }
    return { type: 'answer', sdp: 'answer' }
  }

  async setLocalDescription(description) {
    this.localDescription = description
    this.signalingState = description.type === 'offer' ? 'have-local-offer' : 'stable'
  }

  async addIceCandidate(candidate) {
    this.addedCandidates.push(candidate)
  }

  close() {
    this.iceConnectionState = 'closed'
    this.connectionState = 'closed'
  }
}

globalThis.Audio = FakeAudio
globalThis.RTCPeerConnection = FakeRTCPeerConnection
globalThis.RTCSessionDescription = class {
  constructor(init) { Object.assign(this, init) }
}
globalThis.RTCIceCandidate = class {
  constructor(init) { Object.assign(this, init) }
}

const localStream = {
  getAudioTracks() { return [{ kind: 'audio', enabled: true }] },
}

function runTimerWithDelay(expectedDelay) {
  const entry = [...timers.entries()].find(([, timer]) => timer.delay === expectedDelay)
  assert.ok(entry, `expected an active ${expectedDelay}ms timer`)
  const [id, timer] = entry
  timers.delete(id)
  timer.callback()
}

try {
  const bundled = await build({
    stdin: {
      contents: readFileSync(source, 'utf8'),
      loader: 'ts',
      resolveDir: path.dirname(source),
      sourcefile: source,
    },
    bundle: true,
    format: 'esm',
    platform: 'node',
    write: false,
    logLevel: 'silent',
  })
  const moduleUrl = `data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].text).toString('base64')}`
  const { useWebRTC } = await import(moduleUrl)

  const rtc = useWebRTC()
  rtc.initialize(localStream, 1, () => {})
  await rtc.handleSignal({
    signal_type: 'ice',
    from: 2,
    data: { candidate: 'early-candidate' },
  })
  assert.equal(FakeRTCPeerConnection.instances.length, 0, 'ICE must not create a premature PC')

  await rtc.handleSignal({
    signal_type: 'offer',
    from: 2,
    data: { type: 'offer', sdp: 'offer' },
  })
  const pc = FakeRTCPeerConnection.instances.at(-1)
  assert.equal(pc.addedCandidates.length, 1, 'early ICE must flush after remote description')
  assert.equal(pc.addedCandidates[0].candidate, 'early-candidate')

  pc.iceConnectionState = 'failed'
  pc.oniceconnectionstatechange()
  pc.connectionState = 'failed'
  pc.onconnectionstatechange()
  assert.equal(timers.size, 1, 'duplicate failure callbacks must share one rebuild timer')
  assert.equal([...timers.values()][0].delay, 1000)
  rtc.closeAll()
  assert.equal(timers.size, 0)

  // A higher-ID responder that alone detects failure must actively renegotiate.
  const higherSignals = []
  const higherRtc = useWebRTC()
  higherRtc.initialize(localStream, 3, (to, signalType, data) => {
    higherSignals.push({ to, signalType, data })
  })
  await higherRtc.handleSignal({
    signal_type: 'offer',
    from: 2,
    data: { type: 'offer', sdp: 'offer' },
  })
  higherSignals.length = 0
  const responderPc = FakeRTCPeerConnection.instances.at(-1)
  responderPc.connectionState = 'failed'
  responderPc.onconnectionstatechange()
  runTimerWithDelay(1000)
  runTimerWithDelay(0)
  for (let index = 0; index < 5; index++) await Promise.resolve()
  assert.equal(higherSignals.at(-1)?.signalType, 'offer')
  assert.equal(higherSignals.at(-1)?.to, 2)
  higherRtc.closeAll()
  assert.equal(timers.size, 0)

  // A transient disconnected state gets a grace period, is deduplicated across
  // ICE/connection callbacks, and is cancelled if the connection recovers.
  const disconnectedRtc = useWebRTC()
  disconnectedRtc.initialize(localStream, 1, () => {})
  await disconnectedRtc.handleSignal({
    signal_type: 'offer',
    from: 5,
    data: { type: 'offer', sdp: 'offer' },
  })
  const disconnectedPc = FakeRTCPeerConnection.instances.at(-1)
  disconnectedPc.iceConnectionState = 'disconnected'
  disconnectedPc.oniceconnectionstatechange()
  disconnectedPc.connectionState = 'disconnected'
  disconnectedPc.onconnectionstatechange()
  assert.equal(timers.size, 1, 'duplicate disconnected callbacks must share one grace timer')
  assert.equal([...timers.values()][0].delay, 5000)
  disconnectedPc.connectionState = 'connected'
  disconnectedPc.onconnectionstatechange()
  assert.equal(timers.size, 0, 'recovery must cancel the disconnected rebuild timer')
  disconnectedRtc.closeAll()

  const failingRtc = useWebRTC()
  failingRtc.initialize(localStream, 1, () => {})
  FakeRTCPeerConnection.failNextAnswer = true
  await failingRtc.handleSignal({
    signal_type: 'offer',
    from: 3,
    data: { type: 'offer', sdp: 'offer' },
  })
  assert.equal(timers.size, 1, 'answer negotiation failure must schedule recovery')
  assert.equal([...timers.values()][0].delay, 1000)
  failingRtc.closeAll()

  const unavailableSignalRtc = useWebRTC()
  unavailableSignalRtc.initialize(localStream, 1, () => false)
  await unavailableSignalRtc.handleSignal({
    signal_type: 'offer',
    from: 4,
    data: { type: 'offer', sdp: 'offer' },
  })
  assert.equal(timers.size, 1, 'failed answer delivery must schedule a fresh negotiation')
  unavailableSignalRtc.closeAll()

  console.log('PASS WebRTC early ICE buffering and recovery scheduling')
} finally {
  globalThis.setTimeout = originalSetTimeout
  globalThis.clearTimeout = originalClearTimeout
  console.warn = originalConsoleWarn
  console.error = originalConsoleError
}
