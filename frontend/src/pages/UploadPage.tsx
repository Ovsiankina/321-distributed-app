import { useState, type FormEvent } from 'react'
import { Navigate, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { api } from '../lib/api'
import './UploadPage.css'

const WAIT_ATTEMPTS = 15
const WAIT_MS = 1000

async function waitForVideo(id: string): Promise<boolean> {
  for (let attempt = 0; attempt < WAIT_ATTEMPTS; attempt += 1) {
    try {
      await api.video(id)
      return true
    } catch {
      await new Promise((resolve) => window.setTimeout(resolve, WAIT_MS))
    }
  }
  return false
}

export function UploadPage() {
  const { user, ready } = useAuth()
  const navigate = useNavigate()
  const [title, setTitle] = useState('')
  const [description, setDescription] = useState('')
  const [tags, setTags] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [phase, setPhase] = useState<'idle' | 'sending' | 'waiting' | 'late'>('idle')

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!file) {
      setError('Fichier requis')
      return
    }
    setError(null)
    setPhase('sending')
    try {
      const accepted = await api.uploadVideo(file, title, description, tags)
      setPhase('waiting')
      const found = await waitForVideo(accepted.video_id)
      if (found) navigate(`/watch/${accepted.video_id}`)
      else setPhase('late')
    } catch (err) {
      setPhase('idle')
      setError(err instanceof Error ? err.message : 'Envoi impossible')
    }
  }

  if (!ready) return <p className="muted">Chargement…</p>
  if (!user) return <Navigate to="/login" replace />

  const busy = phase === 'sending' || phase === 'waiting'

  return (
    <form className="upload-form" onSubmit={(event) => void handleSubmit(event)}>
      <h1>Envoyer une vidéo</h1>
      <label>
        Fichier MP4
        <input
          type="file"
          accept="video/mp4"
          required
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
      </label>
      <label>
        Titre
        <input value={title} onChange={(event) => setTitle(event.target.value)} required />
      </label>
      <label>
        Description
        <textarea value={description} onChange={(event) => setDescription(event.target.value)} rows={4} />
      </label>
      <label>
        Tags
        <input
          value={tags}
          onChange={(event) => setTags(event.target.value)}
          placeholder="démo, cours"
        />
      </label>
      {error ? <p className="error">{error}</p> : null}
      {phase === 'waiting' ? <p className="muted">Vidéo en cours de traitement.</p> : null}
      {phase === 'late' ? (
        <p className="muted">Vidéo en cours de traitement. Elle peut encore apparaître dans le catalogue.</p>
      ) : null}
      <button type="submit" disabled={busy}>
        {busy ? 'Envoi…' : 'Envoyer'}
      </button>
    </form>
  )
}
