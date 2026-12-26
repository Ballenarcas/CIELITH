/** What the server takes: one channel, 16 bits, this many samples a second. */
const SAMPLE_RATE = 16_000

/** Browsers offer the microphone only over HTTPS or on localhost. */
export function canRecord(): boolean {
  return (
    // Without HTTPS `mediaDevices` is missing, whatever its type says.
    Boolean((navigator.mediaDevices as MediaDevices | undefined)?.getUserMedia) &&
    'MediaRecorder' in window &&
    'OfflineAudioContext' in window
  )
}

/** Each browser records in its own format; the plain samples are the same in all of them. */
export async function toSamples(
  recording: Blob,
  maxSeconds: number,
  fromSecond = 0,
): Promise<Int16Array<ArrayBuffer>> {
  const context = new OfflineAudioContext(1, 1, SAMPLE_RATE) // decoding resamples to its rate
  const audio = await context.decodeAudioData(await recording.arrayBuffer())
  const from = Math.floor(Math.max(0, fromSecond) * SAMPLE_RATE)
  const heard = audio.getChannelData(0).subarray(from, from + maxSeconds * SAMPLE_RATE)
  return Int16Array.from(heard, (sample) => Math.max(-1, Math.min(1, sample)) * 0x7fff)
}

export function microphoneError(error: unknown): string {
  const name = error instanceof DOMException ? error.name : ''
  if (name === 'NotAllowedError')
    return 'CIELITH may not use the microphone. Allow it in the settings of the browser for this site.'
  if (name === 'NotFoundError') return 'No microphone was found.'
  return 'The microphone could not be started. Check that no other app is using it.'
}
