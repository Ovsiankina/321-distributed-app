import type { FavoriteRef, User, Video } from './types'

// Every route follows the Gateway v2 contract (gateway.openapi.yaml).

const API_BASE = '/api/v2'

const TOKEN_KEY = '321-distributed-app_token'

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

let handleUnauthorized = () => {}

// Lets the auth context log out when the server rejects the stored token (expired after 1 h).
export function onUnauthorized(handler: () => void): void {
  handleUnauthorized = handler
}

// `authed` routes are the bearerAuth ones in the contract: only they carry the token, and only
// their 401 means a rejected session (login answers 401 for a wrong password).
export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

// The creator flag is the `channel_id` claim of the JWT (read for display only: the Gateway enforces it).
export function getChannelId(): string | null {
  const payload = getToken()?.split('.')[1]
  if (!payload) return null
  try {
    const claims = JSON.parse(atob(payload.replace(/-/g, '+').replace(/_/g, '/')))
    return typeof claims.channel_id === 'string' ? claims.channel_id : null
  } catch {
    return null
  }
}

async function request<T>(path: string, init: RequestInit = {}, authed = false): Promise<T> {
  const headers = new Headers(init.headers)
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
  const token = authed ? getToken() : null
  if (token) headers.set('Authorization', `Bearer ${token}`)

  const response = await fetch(`${API_BASE}${path}`, { ...init, headers })
  if (response.status === 401 && token) {
    setToken(null)
    handleUnauthorized()
  }
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    throw new ApiError(typeof data.detail === 'string' ? data.detail : 'Erreur réseau', response.status)
  }
  return data as T
}

interface TokenResponse {
  token: string
  email: string
  expires_in_hours: number
}

export const api = {
  videos: () => request<{ items: Video[]; total: number }>('/catalog/videos'),
  featured: () => request<{ items: Video[] }>('/catalog/featured'),
  search: (q: string) =>
    request<{ items: Video[]; q: string }>(`/catalog/search?q=${encodeURIComponent(q)}`),
  video: (id: string) => request<Video>(`/catalog/videos/${encodeURIComponent(id)}`),
  login: (email: string, password: string) =>
    request<TokenResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  register: (email: string, password: string) =>
    request<TokenResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  me: () => request<User>('/auth/me', {}, true),
  favorites: () =>
    request<{ video_ids: string[]; videos: FavoriteRef[] }>('/auth/favorites', {}, true),
  addFavorite: (id: string) =>
    request<{ ok: boolean; video_id: string }>(
      `/auth/favorites/${encodeURIComponent(id)}`,
      { method: 'POST' },
      true,
    ),
  removeFavorite: (id: string) =>
    request<void>(`/auth/favorites/${encodeURIComponent(id)}`, { method: 'DELETE' }, true),
}

const UPLOAD_ERRORS: Record<number, string> = {
  400: 'Formulaire invalide.',
  401: 'Session expirée : reconnectez-vous.',
  403: 'Compte créateur requis pour envoyer une vidéo.',
  413: 'Fichier trop volumineux.',
}

export async function uploadVideo(fields: {
  file: File
  title: string
  description: string
  tags: string[]
}): Promise<{ status: string; video_id: string }> {
  const body = new FormData()
  body.append('file', fields.file)
  body.append('title', fields.title)
  body.append('description', fields.description)
  fields.tags.forEach((tag) => body.append('tags', tag))
  try {
    return await request('/upload/videos', { method: 'POST', body }, true)
  } catch (err) {
    if (err instanceof ApiError && UPLOAD_ERRORS[err.status]) throw new Error(UPLOAD_ERRORS[err.status])
    throw err
  }
}

// Master playlist of the HLS ladder; its children are relative paths under the same prefix.
export function streamUrl(videoId: string): string {
  return `${API_BASE}/stream/${encodeURIComponent(videoId)}/master.m3u8`
}
