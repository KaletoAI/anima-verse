/**
 * GalleryTab — a character's image gallery in the Game-Admin.
 * Thumbnail grid · select profile image · delete after the question ·
 * regenerate (ImageGenDialog, incl. the LLM "Improve prompt") · generate a
 * video from a still (AnimateDialog) · view enlarged in the lightbox.
 *
 * Source: GET /characters/{name}/images · delete: DELETE …/images/{file}
 * · select portrait: POST …/profile-image/{file} · regenerate:
 * POST …/images/{file}/detect-characters, then …/images/{file}/regenerate
 * (the same routes as the player gallery; the render runs in the background,
 * so the tab polls until the image changed) · generate video:
 * POST …/images/{file}/animate (+ …/suggest-animate-prompt), the MP4 lands
 * next to the still as {stem}.mp4 — the tab polls until it appears, or until
 * the render's track (`track_id`) shows up failed in GET /queue/status
 * `recent_tasks`; then it stops and toasts the error.
 * The lightbox is the shared singleton; its ONE host is mounted in main.tsx.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiDelete, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { openLightbox } from '../../components/Lightbox'
import { GalleryAccess } from './GalleryAccess'
import { ImageGenDialog, type ImageGenSubmit } from '../../components/ImageGenDialog'
import { AnimateDialog, type AnimateSubmit } from '../../components/AnimateDialog'
import { pressable, thumbUrl, thumbWidth } from '@anima/player-ui'
import { useConfirm } from '../../lib/useConfirm'
import { trackResult } from '../../lib/trackResult'

/** Grid tile: `minmax(120px, 1fr)`. The lightbox keeps the ORIGINAL. */
const TILE_W = thumbWidth(120)

interface ImagesResp {
  character: string
  images: string[]
  profile_image: string | null
  urls: string[]
  /** Image file name -> its companion video ({stem}.mp4). */
  image_videos: Record<string, string>
  image_prompts?: Record<string, string>
  image_metadata?: Record<string, {
    created_at?: string
    /** Motion prompt + stamp of the image's last animation. */
    animate_prompt?: string
    animate_created_at?: string
    /** Whether Magic Prompt was sent for this image (absent = not sent). */
    magic_prompt?: boolean
  }>
}

/** The open regenerate dialog: which file + who the server saw in it. */
interface RegenTarget { file: string; detected: string[]; available: string[] }

/** How long the tab waits for a background regenerate to land. */
const REGEN_POLL_MS = 4000
const REGEN_POLL_MAX = 45  // × 4 s = 3 min
/** A video renders for minutes (often on a remote hub). */
const VIDEO_POLL_MS = 8000
const VIDEO_POLL_MAX = 113  // × 8 s ≈ 15 min

export function GalleryTab({ character, viewers, onViewers }: {
  character: string
  /** Who may browse this gallery: a field of the character sheet, stored by the sheet's Save. */
  viewers: string[]
  onViewers: (viewers: string[]) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [data, setData] = useState<ImagesResp | null>(null)
  const { ask, dialog: confirmDialog } = useConfirm()
  const [busy, setBusy] = useState(false)
  const [regen, setRegen] = useState<RegenTarget | null>(null)
  // The still the animate dialog is open for.
  const [animate, setAnimate] = useState<string | null>(null)
  // A replaced image keeps its file name — `rev` busts the browser cache of
  // the tiles and the lightbox once a regenerate landed.
  const [rev, setRev] = useState(0)
  const pollTimer = useRef<number | null>(null)

  const fetchImages = useCallback(
    () => apiGet<ImagesResp>(`/characters/${encodeURIComponent(character)}/images`), [character])
  const load = useCallback(async () => {
    if (!character) { setData(null); return }
    try { setData(await fetchImages()) }
    catch { setData(null) }
  }, [character, fetchImages])
  const stopPoll = () => {
    if (pollTimer.current !== null) window.clearTimeout(pollTimer.current)
    pollTimer.current = null
  }
  useEffect(() => { load(); setRegen(null); setAnimate(null); stopPoll() }, [load])
  useEffect(() => stopPoll, [])

  const imgUrl = (f: string) => `/characters/${encodeURIComponent(character)}/images/${encodeURIComponent(f)}`
  const withRev = (url: string) => (rev ? `${url}${url.includes('?') ? '&' : '?'}r=${rev}` : url)
  // `image_videos` is keyed by the image's FULL file name.
  const videoOf = (f: string): string => {
    const v = data?.image_videos?.[f]
    return v ? withRev(`/characters/${encodeURIComponent(character)}/images/${encodeURIComponent(v)}`) : ''
  }
  const openOne = (f: string) => {
    const v = videoOf(f)
    openLightbox(v ? { video: v, alt: f } : { src: withRev(imgUrl(f)), alt: f })
  }

  const openRegen = async (f: string) => {
    if (busy) return
    let detected: string[] = []
    let available: string[] = []
    try {
      const cd = await apiPost<{ detected?: string[]; available?: { name: string }[] }>(
        `${imgUrl(f)}/detect-characters`, {})
      detected = cd.detected || []
      available = (cd.available || []).map((c) => c.name)
    } catch { /* proceed without detection */ }
    setRegen({ file: f, detected, available })
  }

  // Poll until `stamp` of the gallery answer changed (then refresh the tiles),
  // or until `failure` reports why the background job gave up.
  const waitForChange = (before: ImagesResp | null, stamp: (d: ImagesResp | null) => string,
    intervalMs: number, maxRounds: number, onDone?: () => void,
    failure?: () => Promise<string>) => {
    stopPoll()
    const was = stamp(before)
    let round = 0
    const tick = async () => {
      pollTimer.current = null
      round += 1
      try {
        const d = await fetchImages()
        if (stamp(d) !== was) { setData(d); setRev((r) => r + 1); onDone?.(); return }
        const error = failure ? await failure() : ''
        if (error) { toast(t('Video generation failed: {error}').replace('{error}', error), 'error'); return }
      } catch { /* try again */ }
      if (round < maxRounds) pollTimer.current = window.setTimeout(() => { void tick() }, intervalMs)
    }
    pollTimer.current = window.setTimeout(() => { void tick() }, intervalMs)
  }
  // Regenerate: the file list or the regenerated file's stamp changed.
  const waitForRegen = (f: string, before: ImagesResp | null) =>
    waitForChange(before,
      (d) => `${d?.images.length ?? 0}|${d?.image_metadata?.[f]?.created_at ?? ''}`,
      REGEN_POLL_MS, REGEN_POLL_MAX)
  // Animate: the still's companion video appeared or was replaced.
  const waitForVideo = (f: string, before: ImagesResp | null, trackId: string) =>
    waitForChange(before,
      (d) => `${d?.image_videos?.[f] ?? ''}|${d?.image_metadata?.[f]?.animate_created_at ?? ''}`,
      VIDEO_POLL_MS, VIDEO_POLL_MAX, () => toast(t('Video ready')),
      trackId ? async () => (await trackResult(trackId)) || '' : undefined)

  const suggestAnimate = async (f: string, opts: { system_prompt: string }) => {
    try {
      const res = await apiPost<{ prompt?: string }>(`${imgUrl(f)}/suggest-animate-prompt`,
        { system_prompt: opts.system_prompt })
      return res?.prompt || ''
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      return ''
    }
  }

  const submitAnimate = async (payload: AnimateSubmit) => {
    const f = animate
    if (!f) return
    try {
      const res = await apiPost<{ track_id?: string }>(`${imgUrl(f)}/animate`, payload)
      toast(t('Video generation started'))
      waitForVideo(f, data, res?.track_id || '')
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }

  const submitRegen = async (payload: ImageGenSubmit) => {
    const target = regen
    if (!target) return
    const body: Record<string, unknown> = { custom_prompt: payload.prompt }
    if (payload.backend) body.backend = payload.backend
    if (payload.loras) body.loras = payload.loras
    if (payload.character_names) body.character_names = payload.character_names
    if (payload.improvement_request) body.improvement_request = payload.improvement_request
    if (payload.negative_prompt) body.negative_prompt = payload.negative_prompt
    if (payload.create_new) body.create_new = true
    if (payload.use_room === false) body.use_room = false
    if (payload.use_source_as_reference) body.use_source_as_reference = true
    if (typeof payload.pose_check === 'boolean') body.pose_check = payload.pose_check
    if (typeof payload.magic_prompt === 'boolean') body.magic_prompt = payload.magic_prompt
    try {
      await apiPost(`${imgUrl(target.file)}/regenerate`, body)
      toast(t('Regeneration started'))
      waitForRegen(target.file, data)
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }

  const setProfile = async (f: string) => {
    if (busy) return
    setBusy(true)
    try {
      const result = await apiPost<{ profile_image: string }>(
        `/characters/${encodeURIComponent(character)}/profile-image/${encodeURIComponent(f)}`, {},
      )
      setData((d) => d?.character === character ? { ...d, profile_image: result.profile_image } : d)
      toast(t('Saved'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const del = async (f: string) => {
    if (busy) return
    setBusy(true)
    try {
      await apiDelete(`/characters/${encodeURIComponent(character)}/images/${encodeURIComponent(f)}`)
      setData((d) => (d ? {
        ...d,
        images: d.images.filter((n) => n !== f),
        profile_image: d.profile_image === f ? null : d.profile_image,
      } : d))
    } catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') } finally { setBusy(false) }
  }

  if (!character) return <div className="ga-form"><div className="ga-placeholder">{t('No character selected')}</div></div>

  const files = data?.images || []

  return (
    <>
      {confirmDialog}
      <div style={{ marginBottom: 12 }}>
        <GalleryAccess character={character} viewers={viewers} onChange={onViewers} />
      </div>
      <div className="ga-form" style={{ padding: 0 }}>
        {files.length === 0 ? (
          <div className="ga-placeholder">{t('No images yet')}</div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(120px, 1fr))', gap: 10 }}>
            {files.map((f) => {
              const isProfile = f === data?.profile_image
              const hasVideo = !!videoOf(f)
              return (
                <div key={f} style={{
                  position: 'relative', aspectRatio: '3 / 4', borderRadius: 8, overflow: 'hidden',
                  background: 'var(--bg, #0d1117)',
                  border: isProfile ? '2px solid var(--accent, #6aa9ff)' : '1px solid var(--border, #30363d)',
                }}>
                  <img src={withRev(thumbUrl(imgUrl(f), TILE_W))} alt={f} loading="lazy" decoding="async" title={f} {...pressable(() => openOne(f))}
                    style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block', cursor: 'zoom-in' }} />

                  {isProfile && (
                    <span title={t('Profile image')} style={{
                      position: 'absolute', top: 4, left: 4, fontSize: '0.85em',
                      background: 'rgba(0,0,0,0.5)', borderRadius: 4, padding: '0 4px', color: '#fff',
                    }}>★</span>
                  )}
                  {!isProfile && (
                    <button type="button" title={t('Set as profile image')} aria-label={t('Set as profile image')}
                      disabled={busy} onClick={() => setProfile(f)}
                      style={{
                        position: 'absolute', top: 4, left: 4, width: 26, height: 26, borderRadius: 6,
                        border: '1px solid rgba(255,255,255,0.18)', background: 'rgba(20,22,28,0.7)',
                        color: '#fff', cursor: 'pointer', lineHeight: 1, fontSize: '0.9em',
                      }}>☆</button>
                  )}
                  {/* Regenerate needs the stored prompt; an animated image
                      stays as it is (same rule as the player gallery). */}
                  {!hasVideo && data?.image_prompts?.[f] && (
                    <button type="button" title={t('Regenerate image')} aria-label={t('Regenerate image')}
                      disabled={busy} onClick={() => { void openRegen(f) }}
                      style={{
                        position: 'absolute', bottom: 4, left: 4, width: 26, height: 26, borderRadius: 6,
                        border: '1px solid rgba(255,255,255,0.18)', background: 'rgba(20,22,28,0.7)',
                        color: '#fff', cursor: 'pointer', lineHeight: 1, fontSize: '0.9em',
                      }}>↻</button>
                  )}
                  <button type="button" title={hasVideo ? t('Re-animate') : t('Generate video')}
                    aria-label={hasVideo ? t('Re-animate') : t('Generate video')}
                    disabled={busy} onClick={() => setAnimate(f)}
                    style={{
                      position: 'absolute', bottom: 4,
                      left: !hasVideo && data?.image_prompts?.[f] ? 34 : 4,
                      width: 26, height: 26, borderRadius: 6,
                      border: '1px solid rgba(255,255,255,0.18)', background: 'rgba(20,22,28,0.7)',
                      color: '#fff', cursor: 'pointer', lineHeight: 1, fontSize: '0.9em',
                    }}>🎬</button>
                  {hasVideo && (
                    <span style={{
                      position: 'absolute', bottom: 4, right: 4, fontSize: '0.8em',
                      background: 'rgba(0,0,0,0.6)', borderRadius: 4, padding: '0 4px', color: '#fff',
                    }}>▶</span>
                  )}

                  <button type="button" title={t('Delete image')} aria-label={t('Delete image')}
                    disabled={busy}
                    onClick={() => ask({ title: t('Delete image'), run: () => del(f),
                      message: t('“{name}” is deleted for good.').replace('{name}', f) })}
                    style={{
                      position: 'absolute', top: 4, right: 4, width: 26, height: 26, borderRadius: 6,
                      border: '1px solid rgba(255,255,255,0.18)', background: 'rgba(20,22,28,0.7)',
                      color: '#fff', cursor: 'pointer', lineHeight: 1, fontSize: '0.9em',
                    }}>🗑</button>
                </div>
              )
            })}
          </div>
        )}
      </div>
      {regen && (
        <ImageGenDialog
          open
          title={`${t('Regenerate image')} — ${character}`}
          mode="regenerate"
          defaultPrompt={data?.image_prompts?.[regen.file] || ''}
          sourceImageUrl={withRev(imgUrl(regen.file))}
          showRoomReference
          characterOptions={{ detected: regen.detected, available: regen.available }}
          occasion="regenerate"
          occasionCharacter={character}
          offerMagicPrompt
          storedMagicPrompt={data?.image_metadata?.[regen.file]?.magic_prompt ?? null}
          onSubmit={submitRegen}
          onClose={() => setRegen(null)}
        />
      )}
      {animate && (
        <AnimateDialog
          open
          title={`${videoOf(animate) ? t('Re-animate') : t('Generate video')} — ${character}`}
          sourceImageUrl={withRev(imgUrl(animate))}
          defaultPrompt={data?.image_metadata?.[animate]?.animate_prompt || ''}
          onSuggest={(opts) => suggestAnimate(animate, opts)}
          onSubmit={submitAnimate}
          onClose={() => setAnimate(null)}
        />
      )}
    </>
  )
}
