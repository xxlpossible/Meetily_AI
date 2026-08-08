import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/composables/useWebRTC.ts')

let activeClientId = null
const heardByClient = new Map()

class FakeMediaStream {
  constructor(ownerId) {
    this.ownerId = ownerId
    this.track = { kind: 'audio', enabled: true, stop() {} }
  }

  getAudioTracks() {
    return [this.track]
  }

  getTracks() {
    return [this.track]
  }
}

class FakeAudio {
  constructor() {
    this.listenerId = activeClientId
    this._srcObject = null
  }

  set srcObject(stream) {
    this._srcObject = stream
    if (stream && this.listenerId !== null) {
      heardByClient.get(this.listenerId).add(stream.ownerId)
    }
  }

  get srcObject() {
    return this._srcObject
  }

  play() {
    return Promise.resolve()
  }

  remove() {}
}

function iceServerUrls(server) {
  return Array.isArray(server.urls) ? server.urls : [server.urls]
}

class FakeRTCPeerConnection {
  constructor(config = {}) {
    this.config = config
    this.signalingState = 'stable'
    this.iceConnectionState = 'new'
    this.connectionState = 'new'
    this.localDescription = null
    this.remoteDescription = null
    this.ownerId = null
    this.remoteOwnerId = null
    this.ontrack = null
    this.onicecandidate = null
    this.oniceconnectionstatechange = null
    this.onconnectionstatechange = null
  }

  addTrack(_track, stream) {
    this.ownerId = stream.ownerId
  }

  async createOffer() {
    return { type: 'offer', sdp: JSON.stringify({ ownerId: this.ownerId }) }
  }

  async createAnswer() {
    return { type: 'answer', sdp: JSON.stringify({ ownerId: this.ownerId }) }
  }

  async setLocalDescription(description) {
    if (description.type === 'rollback') {
      this.localDescription = null
      this.signalingState = 'stable'
      return
    }
    this.localDescription = description
    this.signalingState = description.type === 'offer' ? 'have-local-offer' : 'stable'
    if (description.type === 'answer') this.#emitRemoteTrackWhenReachable()
  }

  async setRemoteDescription(description) {
    this.remoteDescription = description
    this.remoteOwnerId = JSON.parse(description.sdp).ownerId
    this.signalingState = description.type === 'offer' ? 'have-remote-offer' : 'stable'
    if (description.type === 'answer') this.#emitRemoteTrackWhenReachable()
  }

  async addIceCandidate() {}

  close() {
    this.connectionState = 'closed'
    this.iceConnectionState = 'closed'
  }

  #emitRemoteTrackWhenReachable() {
    if (this.remoteOwnerId === null || !this.#isReachable()) return
    this.connectionState = 'connected'
    this.iceConnectionState = 'connected'
    this.ontrack?.({ streams: [new FakeMediaStream(this.remoteOwnerId)] })
  }

  #isReachable() {
    const pair = [this.ownerId, this.remoteOwnerId].sort((a, b) => a - b).join('-')
    if (pair !== '1-3') return true

    // This pair models two real-world NAT/firewall endpoints that cannot form a
    // direct host/srflx path. It becomes reachable only when TURN is configured.
    return (this.config.iceServers || []).some((server) =>
      iceServerUrls(server).some((url) => /^turns?:/i.test(url)),
    )
  }
}

globalThis.Audio = FakeAudio
globalThis.MediaStream = FakeMediaStream
globalThis.RTCPeerConnection = FakeRTCPeerConnection
globalThis.RTCSessionDescription = class {
  constructor(init) {
    Object.assign(this, init)
  }
}
globalThis.RTCIceCandidate = class {
  constructor(init) {
    Object.assign(this, init)
  }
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
const { useWebRTC } = await import(moduleUrl)

const clients = new Map()
const signals = []

function createClient(id) {
  heardByClient.set(id, new Set())
  const rtc = useWebRTC()
  rtc.initialize(new FakeMediaStream(id), id, (to, signalType, data) => {
    signals.push({ from: id, to, signal_type: signalType, data })
  }, {
    iceServers: [
      { urls: 'stun:turn.test.invalid:3478' },
      {
        urls: [
          'turn:turn.test.invalid:3478?transport=udp',
          'turn:turn.test.invalid:3478?transport=tcp',
        ],
        username: 'temporary-user',
        credential: 'temporary-credential',
      },
    ],
  })
  clients.set(id, rtc)
  return rtc
}

async function asClient(id, operation) {
  activeClientId = id
  try {
    return await operation()
  } finally {
    activeClientId = null
  }
}

async function drainSignals() {
  while (signals.length > 0) {
    const signal = signals.shift()
    await asClient(signal.to, () => clients.get(signal.to).handleSignal(signal))
  }
}

// A enters first, B follows, C enters last — the same ordering as production.
const a = createClient(1)
const b = createClient(2)
await asClient(2, () => b.connectToPeer(1))
await asClient(1, () => a.connectToPeer(2))
await drainSignals()

const c = createClient(3)
await asClient(3, () => c.connectToPeer(1))
await asClient(3, () => c.connectToPeer(2))
await asClient(1, () => a.connectToPeer(3))
await asClient(2, () => b.connectToPeer(3))
await drainSignals()

const actual = Object.fromEntries(
  [...heardByClient.entries()].map(([id, peers]) => [id, [...peers].sort((x, y) => x - y)]),
)
const expectedFullMesh = { 1: [2, 3], 2: [1, 3], 3: [1, 2] }
assert.deepEqual(
  actual,
  expectedFullMesh,
  `Three-party audio mesh is incomplete. heardByClient=${JSON.stringify(actual)}`,
)

console.log(`PASS three-party audio mesh: ${JSON.stringify(actual)}`)
