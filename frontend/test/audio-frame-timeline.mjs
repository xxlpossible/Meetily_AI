import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = path.resolve(here, '../src/utils/audioFrameProtocol.ts')

const bundled = await build({
  entryPoints: [source],
  bundle: true,
  format: 'esm',
  platform: 'node',
  write: false,
  logLevel: 'silent',
})
const moduleUrl = `data:text/javascript;base64,${Buffer.from(bundled.outputFiles[0].text).toString('base64')}`
const { encodeMeetingPcmFrame } = await import(moduleUrl)

const captureSessionId = Uint8Array.from([
  0, 1, 2, 3, 4, 5, 6, 7,
  8, 9, 10, 11, 12, 13, 14, 15,
])
const pcm = Int16Array.from([1, -2]).buffer

const encoded = new Uint8Array(
  encodeMeetingPcmFrame({ captureSessionId, startSample: 4096, pcm }),
)

assert.deepEqual(
  [...encoded],
  [
    // "MPC1" protocol marker.
    77, 80, 67, 49,
    // Stable capture-session identity.
    0, 1, 2, 3, 4, 5, 6, 7,
    8, 9, 10, 11, 12, 13, 14, 15,
    // startSample=4096 as little-endian uint64.
    0, 16, 0, 0, 0, 0, 0, 0,
    // Two little-endian Int16 PCM samples: 1, -2.
    1, 0, 254, 255,
  ],
)

console.log('PASS meeting PCM frames carry capture identity and sample position')
