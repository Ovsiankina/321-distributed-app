export interface Video {
  id: string
  title: string
  description: string
  tags: string[]
  duration_seconds: number
  thumbnail_url: string
  qualities: string[]
  featured: boolean
  subtitle_langs: string[]
  stream_modes: string[]
  subtitle_formats: string[]
}

export interface User {
  id: number
  email: string
}

// v2 favorites carry only what the Auth service knows; details come from the catalogue.
export interface FavoriteRef {
  id: string
  title: string
  channel_id: string
}
