import { describe, expect, it } from 'vitest'
import { AUTO, levelForQuality } from './hlsQuality'

// hls.js orders levels by bitrate, and a ladder may be listed in any order in the master.
const levels = [{ height: 720, name: '720p' }, { height: 360, name: '360p' }]

describe('levelForQuality', () => {
  it('maps a quality to the level of the same height, not to its position', () => {
    expect(levelForQuality(levels, '360p')).toBe(1)
    expect(levelForQuality(levels, '720p')).toBe(0)
  })

  it('falls back to the level name when the playlist has no RESOLUTION', () => {
    expect(levelForQuality([{ name: '360p' }, { name: '720p' }], '720p')).toBe(1)
  })

  it('returns -1 (automatic) for Auto and for a quality the ladder lacks', () => {
    expect(levelForQuality(levels, AUTO)).toBe(-1)
    expect(levelForQuality([{ height: 360 }], '720p')).toBe(-1)
  })
})
