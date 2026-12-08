import { expect, test, type CDPSession, type Page } from '@playwright/test'

// Chrome devtools network emulation. Throughput is in bytes per second, -1 means unlimited.
async function throttle(
  page: Page,
  conditions: { offline?: boolean; latency?: number; downloadThroughput?: number } = {},
): Promise<CDPSession> {
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Network.enable')
  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: -1,
    ...conditions,
  })
  return cdp
}

const SLOW = { latency: 300, downloadThroughput: 250 * 1024 }
const MIN_STREAM_BYTES = 1024 * 1024

let videoId = ''

// The catalog also holds tiny clips that download in one round trip, which no throttle can
// degrade: watch the one with the biggest stream.
test.beforeAll(async ({ request }) => {
  const catalog = await request.get('/api/v2/catalog/videos')
  const { items } = (await catalog.json()) as { items: { id: string }[] }
  let biggest = 0
  for (const { id } of items) {
    const res = await request.get(`/api/v2/stream/${id}?quality=720p`, { headers: { Range: 'bytes=0-0' } })
    const size = Number(res.headers()['content-range']?.split('/')[1] ?? 0)
    if (size > biggest) [videoId, biggest] = [id, size]
  }
  test.skip(biggest < MIN_STREAM_BYTES, 'no video big enough to be throttled in the catalog')
})

function videoState(page: Page) {
  return page.locator('video').evaluate((el: HTMLVideoElement) => ({
    readyState: el.readyState,
    currentTime: el.currentTime,
    paused: el.paused,
    ended: el.ended,
  }))
}

test('playback starts and seeking works on a slow link', async ({ page }) => {
  await throttle(page, SLOW)
  await page.goto(`/watch/${videoId}`)
  const video = page.locator('video')
  await expect(video).toBeVisible()

  await expect.poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 }).toBeGreaterThan(0.5)

  const { target, landed } = await video.evaluate(
    (el: HTMLVideoElement) => new Promise<{ target: number; landed: number }>((resolve) => {
      const target = el.duration / 2
      el.addEventListener('seeked', () => resolve({ target, landed: el.currentTime }), { once: true })
      el.currentTime = target
    }),
  )
  expect(landed).toBeCloseTo(target, 0)
  await expect.poll(async () => (await videoState(page)).readyState, { timeout: 60_000 }).toBeGreaterThanOrEqual(3)
})

test('playback resumes after a network cut', async ({ page }) => {
  const cdp = await throttle(page, SLOW)
  await page.goto(`/watch/${videoId}`)
  await expect.poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 }).toBeGreaterThan(0.5)

  await throttle(page, { offline: true })
  // Let the buffer drain: the player must stall, not keep playing from a full cache.
  await page.waitForTimeout(5_000)
  const stalled = await videoState(page)
  expect(stalled.readyState).toBeLessThan(3)
  const stalledAt = stalled.currentTime

  await cdp.send('Network.emulateNetworkConditions', {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: -1,
  })
  await expect
    .poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 })
    .toBeGreaterThan(stalledAt + 1)
})

// Blocked by #67 (adaptive streaming): today the quality <select> only reloads the same MP4
// at another `quality` query. Enable once the player switches rendition without a reload.
test.fixme('quality change keeps playing on a slow link (#67)', async ({ page }) => {
  await throttle(page, SLOW)
  await page.goto(`/watch/${videoId}`)
  await expect.poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 }).toBeGreaterThan(0.5)

  const before = (await videoState(page)).currentTime
  await page.getByLabel('Qualité').selectOption('360p')
  await expect
    .poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 })
    .toBeGreaterThan(before)
})
