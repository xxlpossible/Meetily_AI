export interface MeetingPcmFrame {
  captureSessionId: Uint8Array
  startSample: number
  pcm: ArrayBuffer
}

const PROTOCOL_MARKER = Uint8Array.from([77, 80, 67, 49]) // "MPC1"
const CAPTURE_SESSION_ID_BYTES = 16
const HEADER_BYTES = PROTOCOL_MARKER.length + CAPTURE_SESSION_ID_BYTES + 8

export function encodeMeetingPcmFrame(frame: MeetingPcmFrame): ArrayBuffer {
  if (frame.captureSessionId.byteLength !== CAPTURE_SESSION_ID_BYTES) {
    throw new RangeError('captureSessionId must contain exactly 16 bytes')
  }
  if (!Number.isSafeInteger(frame.startSample) || frame.startSample < 0) {
    throw new RangeError('startSample must be a non-negative safe integer')
  }
  if (frame.pcm.byteLength % 2 !== 0) {
    throw new RangeError('PCM payload must contain complete Int16 samples')
  }

  const encoded = new Uint8Array(HEADER_BYTES + frame.pcm.byteLength)
  encoded.set(PROTOCOL_MARKER, 0)
  encoded.set(frame.captureSessionId, PROTOCOL_MARKER.length)
  new DataView(encoded.buffer).setBigUint64(
    PROTOCOL_MARKER.length + CAPTURE_SESSION_ID_BYTES,
    BigInt(frame.startSample),
    true,
  )
  encoded.set(new Uint8Array(frame.pcm), HEADER_BYTES)
  return encoded.buffer
}
