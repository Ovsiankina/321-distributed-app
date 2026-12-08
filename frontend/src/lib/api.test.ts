import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, getToken, onUnauthorized, setToken, streamUrl, uploadVideo } from './api'

function respond(status: number, body: unknown) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })))
}

describe('request on 401', () => {
  const loggedOut = vi.fn()

  beforeEach(() => {
    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => store.set(key, value),
      removeItem: (key: string) => store.delete(key),
    })
    loggedOut.mockReset()
    onUnauthorized(loggedOut)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('drops a rejected token and reports the logout', async () => {
    setToken('expired')
    respond(401, { detail: 'Authentification requise' })
    await expect(api.favorites()).rejects.toThrow('Authentification requise')
    expect(getToken()).toBeNull()
    expect(loggedOut).toHaveBeenCalledOnce()
  })

  it('keeps the session when a login fails with a token stored', async () => {
    setToken('valid')
    respond(401, { detail: 'Identifiants incorrects' })
    await expect(api.login('a@b.ch', 'wrong')).rejects.toThrow('Identifiants incorrects')
    expect(getToken()).toBe('valid')
    expect(loggedOut).not.toHaveBeenCalled()
  })

  it('does not send the token to login', async () => {
    setToken('valid')
    respond(200, { token: 'new', email: 'a@b.ch', expires_in_hours: 1 })
    await api.login('a@b.ch', 'right')
    const init = vi.mocked(fetch).mock.calls[0][1]
    expect(new Headers(init?.headers).has('Authorization')).toBe(false)
  })
})

describe('v2 contract', () => {
  beforeEach(() => {
    const store = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => store.set(key, value),
      removeItem: (key: string) => store.delete(key),
    })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('calls the v2 catalogue and stream paths', async () => {
    respond(200, { items: [], total: 0 })
    await api.videos()
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v2/catalog/videos')
    expect(streamUrl('abc', '720p')).toBe('/api/v2/stream/abc?quality=720p')
  })

  it('returns the reduced favorites shape', async () => {
    setToken('t')
    const body = {
      video_ids: ['a'],
      videos: [{ id: 'a', title: 'Intro', channel_id: 'UC-demo' }],
    }
    respond(200, body)
    expect(await api.favorites()).toEqual(body)
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v2/auth/favorites')
  })

  it('uploads a multipart form with the bearer token', async () => {
    setToken('t')
    respond(202, { status: 'processing', video_id: 'v1' })
    const file = new File(['x'], 'a.mp4', { type: 'video/mp4' })
    await uploadVideo({ file, title: 'T', description: 'D', tags: ['x', 'y'] })
    const [url, init] = vi.mocked(fetch).mock.calls[0]
    expect(url).toBe('/api/v2/upload/videos')
    expect(init?.method).toBe('POST')
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer t')
    expect(new Headers(init?.headers).has('Content-Type')).toBe(false)
    const body = init?.body as FormData
    expect(body.get('title')).toBe('T')
    expect(body.get('description')).toBe('D')
    expect(body.getAll('tags')).toEqual(['x', 'y'])
    expect((body.get('file') as File).name).toBe('a.mp4')
  })

  it('maps a 403 upload to a French message', async () => {
    setToken('t')
    respond(403, {})
    const file = new File(['x'], 'a.mp4', { type: 'video/mp4' })
    await expect(uploadVideo({ file, title: 'T', description: '', tags: [] })).rejects.toThrow(
      'Compte créateur requis',
    )
  })
})
