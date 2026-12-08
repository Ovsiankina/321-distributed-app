import { useState, type FormEvent } from 'react'
import { Navigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { uploadVideo } from '../lib/api'
import './AuthPage.css'

export function UploadPage() {
  const { user, ready, isCreator } = useAuth()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState(false)

  if (!ready) return <p className="muted">Chargement…</p>
  if (!user) return <Navigate to="/login" replace />
  if (!isCreator) return <Navigate to="/" replace />

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    setError(null)
    setDone(false)
    setPending(true)
    try {
      await uploadVideo({
        file: data.get('file') as File,
        title: String(data.get('title')),
        description: String(data.get('description')),
        tags: String(data.get('tags'))
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean),
      })
      setDone(true)
      form.reset()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Envoi impossible")
    } finally {
      setPending(false)
    }
  }

  return (
    <form className="auth-form" onSubmit={(event) => void handleSubmit(event)}>
      <h1>Envoyer une vidéo</h1>
      <label>
        Fichier MP4
        <input name="file" type="file" accept="video/mp4" required />
      </label>
      <label>
        Titre
        <input name="title" type="text" required />
      </label>
      <label>
        Description
        <input name="description" type="text" />
      </label>
      <label>
        Tags (séparés par des virgules)
        <input name="tags" type="text" />
      </label>
      {error ? <p className="error">{error}</p> : null}
      {done ? <p>Vidéo en cours de traitement : la conversion peut durer plusieurs minutes avant son arrivée au catalogue.</p> : null}
      <button type="submit" disabled={pending}>
        {pending ? 'Envoi en cours…' : 'Envoyer'}
      </button>
    </form>
  )
}
