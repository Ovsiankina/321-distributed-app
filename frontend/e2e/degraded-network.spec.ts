import { expect, test, type CDPSession, type Page, type Route } from '@playwright/test'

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
// Ten 6 s segments at least: shorter clips are fetched in a few round trips, which no throttle degrades.
const MIN_DURATION_SECONDS = 60

let videoId = ''

// Watch the longest video that has both renditions (the quality test needs a 720p to switch to).
test.beforeAll(async ({ request }) => {
  const catalog = await request.get('/api/v2/catalog/videos')
  const { items } = (await catalog.json()) as {
    items: { id: string; duration_seconds: number; qualities: string[] }[]
  }
  const longest = items
    .filter((item) => item.qualities.includes('360p') && item.qualities.includes('720p'))
    .sort((a, b) => b.duration_seconds - a.duration_seconds)[0]
  test.skip(
    !longest || longest.duration_seconds < MIN_DURATION_SECONDS,
    'no video of 60 s with 360p and 720p in the catalog',
  )
  videoId = longest.id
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
  test.setTimeout(240_000)
  const cdp = await throttle(page, SLOW)
  await page.goto(`/watch/${videoId}`)
  await expect.poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 }).toBeGreaterThan(0.5)

  // Chromium's offline emulation did not stop the hls.js segment loads (the buffer kept
  // growing): refuse them as a dropped connection would.
  const cut = (route: Route) => route.abort('internetdisconnected')
  await page.context().route('**/api/v2/stream/**', cut)
  // hls.js buffers ahead: stay offline until the buffer is drained and the player stalls.
  await expect.poll(async () => (await videoState(page)).readyState, { timeout: 90_000 }).toBeLessThan(3)
  const stalledAt = (await videoState(page)).currentTime

  await page.context().unroute('**/api/v2/stream/**', cut)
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

// The rendition is read from the segment requests (/api/v2/stream/{id}/{quality}/seg_NNN.ts):
// the page exposes no hls.js internals.
test('quality change keeps position and playing on a slow link (#67, #69)', async ({ page }) => {
  test.setTimeout(240_000)
  const requested: string[] = []
  page.on('request', (req) => {
    const match = new URL(req.url()).pathname.match(/\/stream\/[^/]+\/(\d+p)\/seg_\d+\.ts$/)
    if (match) requested.push(match[1])
  })
  await throttle(page, SLOW)
  await page.goto(`/watch/${videoId}`)
  await expect.poll(async () => (await videoState(page)).currentTime, { timeout: 60_000 }).toBeGreaterThan(0.5)

  for (const quality of ['360p', '720p']) {
    const before = await videoState(page)
    requested.length = 0
    await page.getByLabel('Qualité').selectOption(quality)
    // The switch must not reload the source: same position (within 1 s), same play state.
    const after = await videoState(page)
    expect(Math.abs(after.currentTime - before.currentTime)).toBeLessThan(1)
    expect(after.paused).toBe(false)
    // The player really fetches the chosen rendition from now on.
    await expect.poll(() => requested.at(-1), { timeout: 60_000 }).toBe(quality)
  }

  // Back to the cheap rendition on the slow link: playback must carry on.
  const before = (await videoState(page)).currentTime
  await page.getByLabel('Qualité').selectOption('360p')
  await expect
    .poll(async () => (await videoState(page)).currentTime, { timeout: 120_000 })
    .toBeGreaterThan(before + 1)
  expect((await videoState(page)).paused).toBe(false)
})
