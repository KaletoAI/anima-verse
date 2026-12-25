/**
 * FaceViewTile — the face view (the bald close-up rendered from the profile picture that the face retexture projects)
 * with its own Regenerate, inside FaceSettings while the face texture source is the face view. A base-body character
 * has no other place to see or redo it: the dressed views of the Figure tab do not carry it.
 *
 * GET /characters/{n}/model-refs → `face_view` (url, stale, rendering, prompt, profile_url, created_at, model);
 * "Regenerate…" opens the image dialog (prefilled with the face view prompt, the profile picture slotted) and posts
 * POST …/model-refs/generate {kinds: ['tpose'], view: 'face', prompt, backend, loras, negative_prompt} — one image job,
 * nothing stored; the tile polls until the render ends and then calls `onRendered` (the face state line re-reads).
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { ImageGenDialog } from '../../components/ImageGenDialog'
import type { ImageGenSubmit } from '../../components/ImageGenDialog'
import { RefImage } from './RefImage'
import type { ImageTileMeta } from './RefImage'

/** The face view part of GET …/model-refs. */
export interface FaceViewInfo extends ImageTileMeta {
  exists?: boolean
  stale?: boolean
  rendering?: boolean
  url?: string
  prompt?: string
  profile_url?: string
  created_at?: string
}

export function FaceViewTile({ character, onRendered, initial }: {
  character: string
  /** The face view as already loaded (the UI check renders the tile without a fetch). */
  initial?: FaceViewInfo
  onRendered?: () => Promise<unknown> | void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const enc = encodeURIComponent(character)
  const [face, setFace] = useState<FaceViewInfo | null>(initial ?? null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const alive = useRef(true)

  const load = useCallback(async () => {
    try {
      const d = await apiGet<{ face_view?: FaceViewInfo }>(`/characters/${enc}/model-refs`)
      if (alive.current) setFace(d.face_view ?? null)
      return d.face_view ?? null
    } catch {
      return undefined   // no answer: the poll asks again
    }
  }, [enc])

  useEffect(() => {
    alive.current = true
    void load()
    return () => { alive.current = false; if (timer.current) clearTimeout(timer.current) }
  }, [load])

  // After a submit: poll until the render has started and ended (a queued render may wait minutes).
  const poll = useCallback((before: string, seen: boolean, tick = 0) => {
    timer.current = setTimeout(async () => {
      const f = await load()
      if (!alive.current) return
      if (f === undefined) { poll(before, seen, tick + 1); return }
      const running = !!f?.rendering
      const done = !running && (seen || (f?.created_at || '') !== before || tick > 20)
      if (done) {
        setBusy(false)
        void onRendered?.()
        return
      }
      poll(before, seen || running, tick + 1)
    }, tick < 60 ? 2000 : 10000)
  }, [load, onRendered])

  const submit = useCallback(async (p: ImageGenSubmit) => {
    if (busy) return
    setBusy(true)
    try {
      await apiPost(`/characters/${enc}/model-refs/generate`, {
        kinds: ['tpose'], view: 'face',
        prompt: p.prompt,
        backend: p.backend || '',
        loras: p.loras || [],
        negative_prompt: p.negative_prompt || '',
        ...(typeof p.magic_prompt === 'boolean' ? { magic_prompt: p.magic_prompt } : {}),
      })
      toast(t('Generating…'))
      poll(face?.created_at || '', false)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      setBusy(false)
    }
  }, [busy, enc, face?.created_at, poll, t, toast])

  if (!face) return null
  const rendering = busy || !!face.rendering
  const button = (
    <button type="button" className="ga-btn ga-btn-sm" style={face.exists ? { fontSize: 10, padding: '1px 5px' } : undefined}
      disabled={rendering || !face.profile_url}
      title={face.profile_url ? t('Renders the face view again from the profile picture (1 image job)') : t('No profile picture')}
      onClick={() => setOpen(true)} aria-label={`${t('Regenerate')} · ${t('Face view')}`}>
      {t('Regenerate')}…
    </button>
  )
  return (
    <div className="ga-face-view-tile" style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
      <div style={{ width: 110, flex: '0 0 110px' }}>
        {face.exists && face.url ? (
          <RefImage key={face.created_at || ''} src={`${face.url}?v=${encodeURIComponent(face.created_at || '')}`}
            height={110} radius={6} compact label={t('Face view')} meta={face} action={button} />
        ) : button}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
        <span>{t('Face view')}</span>
        <span className="ga-hint">{t('from profile picture')}</span>
        {rendering ? <span className="ga-hint" role="status">{t('Generating…')}</span>
          : !face.exists ? <span className="ga-hint">{t('No render yet')}</span>
          : face.stale ? <span className="ga-hint" style={{ color: 'var(--ga-warn, #c77d0a)' }}
              title={t('The profile picture changed — regenerate')}>{t('stale')}</span> : null}
      </div>
      <ImageGenDialog
        open={open}
        title={`${t('Generate face view')} · ${character}`}
        defaultPrompt={face.prompt || ''}
        sourceImageUrl={face.profile_url || undefined}
        defaultUseSource
        requireSourceReference
        sourceReferenceLabel={t('Profile picture as reference')}
        occasion="tpose_view"
        occasionCharacter={character}
        offerMagicPrompt
        magicDefaultOff
        onSubmit={submit}
        onClose={() => setOpen(false)}
      />
    </div>
  )
}
