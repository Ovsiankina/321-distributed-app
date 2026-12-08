import Hls from 'hls.js'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { api, streamUrl } from '../lib/api'
import { AUTO, levelForQuality } from '../lib/hlsQuality'
import type { Video } from '../lib/types'
import './WatchPage.css'

export function WatchPage() {
  const { videoId } = useParams()
  const { user } = useAuth()
  const navigate = useNavigate()
  const videoRef = useRef<HTMLVideoElement>(null)
  const hlsRef = useRef<Hls | null>(null)
  const [video, setVideo] = useState<Video | null>(null)
  const [quality, setQuality] = useState(AUTO)
  // hls.js first (also on recent iPadOS); native HLS (Safari) only where hls.js cannot run.
  const [player] = useState<'hlsjs' | 'native' | 'none'>(() =>
    Hls.isSupported()
      ? 'hlsjs'
      : document.createElement('video').canPlayType('application/vnd.apple.mpegurl')
        ? 'native'
        : 'none',
  )
  const native = player === 'native'
  const [playerError, setPlayerError] = useState<string | null>(null)
  const [favorite, setFavorite] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [favoriteError, setFavoriteError] = useState<string | null>(null)

  useEffect(() => {
    if (!videoId) return
    // A late answer for the previous URL must not replace this one.
    let current = true
    api
      .video(videoId)
      .then((loaded) => {
        if (!current) return
        setVideo(loaded)
        setQuality(AUTO)
        setPlayerError(null)
      })
      .catch((err: Error) => current && setError(err.message))
    return () => {
      current = false
    }
  }, [videoId])

  useEffect(() => {
    if (!user || !videoId) return
    let current = true
    api
      .favorites()
      .then((res) => current && setFavorite(res.video_ids.includes(videoId)))
      .catch(() => undefined)
    return () => {
      current = false
    }
  }, [user, videoId])

  // The <video> exists once the video is loaded. One Hls instance per video, destroyed on change.
  const loadedId = video?.id
  useEffect(() => {
    const el = videoRef.current
    if (!loadedId || !el) return
    const url = streamUrl(loadedId)
    if (player === 'hlsjs') {
      const hls = new Hls()
      hlsRef.current = hls
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (data.fatal) setPlayerError('Lecture impossible pour le moment.')
      })
      hls.loadSource(url)
      hls.attachMedia(el)
      return () => {
        hls.destroy()
        hlsRef.current = null
      }
    }
    // Safari plays HLS itself: no level API, so the browser alone picks the rendition.
    if (player === 'native') {
      el.src = url
      return () => {
        el.removeAttribute('src')
        el.load()
      }
    }
  }, [loadedId, player])

  // No source reload: only the hls.js level changes, so position and play/pause stay.
  function changeQuality(next: string) {
    const hls = hlsRef.current
    if (!hls) return
    const level = levelForQuality(hls.levels, next)
    hls.currentLevel = level
    // Snap back to Auto when the ladder has no such rendition, so the selector never lies.
    setQuality(level === -1 ? AUTO : next)
  }

  async function toggleFavorite() {
    if (!videoId) return
    if (!user) {
      navigate('/login')
      return
    }
    setFavoriteError(null)
    try {
      if (favorite) {
        await api.removeFavorite(videoId)
      } else {
        await api.addFavorite(videoId)
      }
      setFavorite(!favorite)
    } catch (e) {
      setFavoriteError(e instanceof Error ? e.message : 'Favori impossible pour le moment.')
    }
  }

  if (error) return <p className="error">{error}</p>
  if (!video || !videoId) return <p className="muted">Chargement…</p>

  return (
    <>
      <video
        ref={videoRef}
        className="watch-player"
        controls
        autoPlay
      />
      {(playerError || player === 'none') && (
        <p className="error">{playerError ?? 'Ce navigateur ne sait pas lire ce format vidéo.'}</p>
      )}
      <h1 className="watch-title">{video.title}</h1>
      <div className="watch-actions">
        <label>
          Qualité
          <select value={quality} onChange={(event) => changeQuality(event.target.value)}>
            <option value={AUTO}>Auto</option>
            {!native &&
              video.qualities.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
          </select>
        </label>
        {native && <span className="muted">Lecteur natif : le navigateur choisit la qualité.</span>}
        <button type="button" onClick={() => void toggleFavorite()}>
          {user ? (favorite ? 'Retirer des favoris' : 'Ajouter aux favoris') : 'Favori (compte requis)'}
        </button>
      </div>
      {favoriteError && <p className="error">{favoriteError}</p>}
      <p className="watch-description">{video.description}</p>
      <div className="watch-tags">
        {video.tags.map((tag) => (
          <Link key={tag} className="watch-tag" to={`/?tag=${encodeURIComponent(tag)}`}>
            {tag}
          </Link>
        ))}
      </div>
    </>
  )
}
