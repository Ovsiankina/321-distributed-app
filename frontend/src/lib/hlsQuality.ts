export const AUTO = 'auto'

// hls.js level for a catalogue quality such as "720p": matched on the rendition height (or
// name), never on the index, since hls.js sorts levels by bitrate. Auto and unknown give -1.
export function levelForQuality(levels: { height?: number; name?: string }[], quality: string): number {
  if (quality === AUTO) return -1
  const height = Number.parseInt(quality, 10)
  return levels.findIndex((level) => level.height === height || level.name === quality)
}
