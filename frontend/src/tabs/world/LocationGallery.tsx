import { memo, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { announceWrite, apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { ImageGenDialog, type ImageGenSubmit, type ImageView } from '../../components/ImageGenDialog'
import { snapResolution } from '../../lib/imageSize'
import { IMAGE_TYPES, isBuildingType, roomLabel, type GalleryResponse, type Location, type Room } from './worldTypes'
import { ImageSetDialog } from './ImageSetDialog'
import { openLightbox } from '../../components/Lightbox'
import { useEnlarge } from '../../components/ZoomButton'
import { thumbUrl, thumbWidth } from '@anima/player-ui'
import { useConfirm } from '../../lib/useConfirm'
import { useDropGoneFields, useRecordDraft } from '../../lib/useDraft'
import { DetailToolbar } from '../../components/DetailToolbar'

/** Card thumb: 100 CSS px (.ga-gallery-thumb). The card's click and the
 *  move dialog keep the ORIGINAL file. */
const TILE_W = thumbWidth(100)

type TagKey = `type:${string}` | `room:${string}`
/** Type and room of every picture of the place, each a field of ONE draft: tag many, save once. */
type GalleryTags = Record<TagKey, string>

// ── Gallery — list, type-change, night-variant, delete, enlarge. ───────────

interface GalleryCardProps {
  filename: string
  url: string
  /** The type as edited; `storedType` is what the picture still is to the server. */
  type: string
  storedType: string
  /** Room this image is assigned to ('' = the location itself), as edited. */
  room: string
  /** Rooms of this location, for the assignment picker. */
  roomOptions: Array<{ id: string; label: string }>
  onSetRoom: (image: string, room: string) => void
  meta: { backend?: string; model?: string; loras?: string[] }
  isBusy: boolean
  /** Multi-select mode: the thumb toggles selection instead of zooming. */
  selectMode?: boolean
  isSelected?: boolean
  onToggleSelect?: (image: string) => void
  onSetType: (image: string, type: string) => void
  onGenerateNight: (image: string) => void
  onRegen: (target: { filename: string; type: string }) => void
  onMove: (image: string) => void
  onRemove: (image: string) => void
}

const GalleryCard = memo(function GalleryCard({
  filename,
  url,
  type,
  storedType,
  room,
  roomOptions,
  onSetRoom,
  meta,
  isBusy,
  selectMode,
  isSelected,
  onToggleSelect,
  onSetType,
  onGenerateNight,
  onRegen,
  onMove,
  onRemove,
}: GalleryCardProps) {
  const { t } = useI18n()
  return (
    <div className="ga-gallery-card"
      style={selectMode && isSelected
        ? { outline: '2px solid #1f6feb', borderRadius: 6 } : undefined}>
      <button
        type="button"
        className="ga-gallery-thumb"
        onClick={() => (selectMode ? onToggleSelect?.(filename) : openLightbox({ src: url, alt: filename }))}
        title={selectMode ? t('Toggle selection') : t('Click to enlarge')}
        style={{ position: 'relative' }}
      >
        {selectMode ? (
          <span style={{
            position: 'absolute', top: 6, left: 6, zIndex: 2,
            width: 22, height: 22, borderRadius: 4, textAlign: 'center',
            lineHeight: '22px', fontSize: 14, fontWeight: 700,
            background: isSelected ? '#1f6feb' : 'rgba(0,0,0,0.55)',
            color: '#fff', border: '1px solid rgba(255,255,255,0.6)',
          }}>{isSelected ? '✓' : ''}</span>
        ) : null}
        <img src={thumbUrl(url, TILE_W)} alt={filename} loading="lazy" decoding="async" />
      </button>
      <div className="ga-gallery-card-body">
        <div className="ga-gallery-meta">
          {meta.model ? (
            <div>
              <strong>{t('Model')}</strong> {meta.model}
            </div>
          ) : null}
          {meta.loras && meta.loras.length > 0 ? (
            <div>
              <strong>{t('LoRAs')}</strong> {meta.loras.join(', ')}
            </div>
          ) : null}
          {meta.backend ? (
            <div>
              <strong>{t('Provider')}</strong> {meta.backend}
            </div>
          ) : null}
        </div>
        <div className="ga-gallery-actions">
          <select
            className="ga-input ga-gallery-type-select"
            value={type}
            disabled={isBusy}
            onChange={(e) => onSetType(filename, e.target.value)}
            title={t('Image type')}
          >
            <option value="">— {t('type')} —</option>
            {IMAGE_TYPES.filter((x) => x !== '').map((tp) => (
              <option key={tp} value={tp}>
                {tp}
              </option>
            ))}
          </select>
          <select
            className="ga-input ga-gallery-type-select"
            value={room}
            disabled={isBusy}
            onChange={(e) => onSetRoom(filename, e.target.value)}
            title={t('Which room this image belongs to. "No room" keeps it at the location itself.')}
          >
            <option value="">— {t('no room')} —</option>
            {roomOptions.map((r) => (
              <option key={r.id} value={r.id}>
                {r.label}
              </option>
            ))}
          </select>
          {!isBuildingType(storedType) ? (
            <button
              className="ga-btn ga-btn-sm"
              disabled={isBusy}
              onClick={() => onGenerateNight(filename)}
              title={t('Generate a night variant from this image')}
            >
              🌙
            </button>
          ) : null}
          <button
            className="ga-btn ga-btn-sm"
            disabled={isBusy}
            onClick={() => onRegen({ filename, type: storedType })}
            title={t('Adjust this image via a reference-capable backend + prompt (saved as a new image)')}
          >
            ♻
          </button>
          <button
            className="ga-btn ga-btn-sm"
            disabled={isBusy}
            onClick={() => onMove(filename)}
            title={t('Move this image to another location')}
          >
            ⇄
          </button>
          <button
            className="ga-btn ga-btn-sm ga-btn-danger"
            disabled={isBusy}
            onClick={() => onRemove(filename)}
            title={t('Delete image')}
          >
            ×
          </button>
        </div>
      </div>
    </div>
  )
})

export function LocationGallery({
  locationId,
  location,
  room,
  roomFilter,
  allLocations,
  mode,
  extraActions,
}: {
  locationId: string
  location: Location
  room: Room | null
  /** When set, only images assigned to this room are shown. */
  roomFilter?: string
  /** All places (for the "move image to another location" picker). */
  allLocations: Location[]
  /** Which world the gallery serves: '2d' shows everything except building
   *  images (day/night), '3d' shows only the building images that
   *  feed the 3D model. Follows the location editor's tab split. */
  mode: '2d' | '3d'
  /** Owner-supplied actions rendered in the generate row right after the
   *  mode's own generate button(s) — the location editor puts the building
   *  model panel's "Generate 3D model" there, next to the images it meshes. */
  extraActions?: ReactNode
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [data, setData] = useState<GalleryResponse | null>(null)
  const enlarge = useEnlarge()
  const [busy, setBusy] = useState<string | null>(null)
  // `dialogType` is the DIALOG KIND (which button was pressed); for the
  // building kind the VIEW picks the wire type `building-<view>`.
  const [dialogType, setDialogType] = useState<'day' | 'night' | 'building' | null>(null)
  const [buildingView, setBuildingView] = useState<ImageView>('front')
  const promptType = dialogType === 'building' ? `building-${buildingView}` : dialogType
  const [imageSetOpen, setImageSetOpen] = useState(false)
  // "Regenerate" target: recreate an existing gallery image using it as a reference.
  const [regenTarget, setRegenTarget] = useState<{ filename: string; type: string } | null>(null)
  // "Night variant" target: the gallery image the dialog turns into a night picture.
  const [nightTarget, setNightTarget] = useState<string | null>(null)
  // "Move image": the open image + the chosen target location.
  const [moveImage, setMoveImage] = useState<string | null>(null)
  const [moveTarget, setMoveTarget] = useState('')

  // An answer for a place that is no longer open must not become this one's pictures.
  const shownRef = useRef(locationId)
  shownRef.current = locationId
  const reload = useCallback(async () => {
    try {
      const d = await apiGet<GalleryResponse>(
        `/world/locations/${encodeURIComponent(locationId)}/gallery`,
      )
      if (shownRef.current !== locationId) return
      setData({
        images: d.images || [],
        image_rooms: d.image_rooms || {},
        image_types: d.image_types || {},
        image_metas: d.image_metas || {},
      })
    } catch (e) {
      if (shownRef.current !== locationId) return
      // What is on screen stays, and with it every tag that is not saved yet.
      setData((shown) => shown || { images: [] })
      toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
    }
  }, [locationId, t, toast])

  // The pictures of another place are not stale data, they are the wrong ones.
  useEffect(() => { setData(null) }, [locationId])
  useEffect(() => {
    reload()
  }, [reload])

  const stored = useMemo(() => {
    const tags: GalleryTags = {}
    for (const image of data?.images || []) {
      tags[`type:${image}`] = data?.image_types?.[image] || ''
      tags[`room:${image}`] = data?.image_rooms?.[image] || ''
    }
    return tags
  }, [data])
  const { draft: tags, set: setTags, dirty, saving, save, discard } = useRecordDraft<GalleryTags>({
    id: `${locationId}/${roomFilter || ''}/${mode}`, stored,
    save: async (changed) => {
      const failed: TagKey[] = []
      let error: Error | null = null
      const entries = Object.entries(changed) as [TagKey, string][]
      // One after the other: the server rewrites the gallery's one record for every picture.
      for (const [key, value] of entries) {
        const field = key.slice(0, 4)
        try {
          await apiPost(
            `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(key.slice(5))}/${field}`,
            { [field]: value },
          )
        } catch (e) {
          failed.push(key)
          error ??= e as Error
        }
      }
      if (error && failed.length === entries.length) throw error
      if (error) {
        return { failed, message:
          `${t('Not everything was saved — the rest is still marked as unsaved')}: ${error.message}` }
      }
      const moved = entries.some(([key, value]) => key.startsWith('room:')
        || isBuildingType(value) !== isBuildingType(stored[key]))
      return { message: moved ? t('Saved. A picture given to another room or view is shown there now.') : undefined }
    },
  })
  useDropGoneFields(tags, stored, setTags)
  const unsaved = (Object.keys(stored) as TagKey[]).filter((key) => tags[key] !== stored[key]).length
  const setType = useCallback((image: string, type: string) => setTags({ [`type:${image}`]: type }), [setTags])
  const setRoom = useCallback((image: string, roomId: string) => setTags({ [`room:${image}`]: roomId }), [setTags])

  // The 3D building model itself (status/viewer/placement and the mesh
  // generation) lives in BuildingModelPanel — this gallery only produces the
  // source images; the "Generate 3D model" button reaches the row through
  // `extraActions`.

  // Move an image to another location (file + prompt/type/meta).
  const submitMove = useCallback(async () => {
    if (!moveImage || !moveTarget) return
    try {
      await apiPost(
        `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(moveImage)}/move`,
        { target: moveTarget },
      )
      toast(t('Image moved'))
      setMoveImage(null)
      setMoveTarget('')
      await reload()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [moveImage, moveTarget, locationId, reload, t, toast])

  const types = data?.image_types || {}
  const metas = data?.image_metas || {}

  // The rooms an image can be assigned to. Every room of the place, labelled
  // by `roomLabel` — that helper is the one spot that knows the reserved
  // rooms (the ground, a storey corridor) and gives them a readable name, so
  // no id constant appears here. A place's yard can carry pictures like any
  // other room, hence nothing is filtered out.
  const roomOptions = useMemo(
    () => (location.rooms || [])
      .filter((r) => (r.id || '').trim())
      .map((r) => ({ id: r.id as string, label: roomLabel(r, t) || (r.id as string) })),
    [location.rooms, t],
  )

  // Filter to the selected room (if provided): keep images explicitly
  // assigned to it; images without a room assignment fall back to the
  // location level and stay visible at the location detail. On top of that
  // the mode splits the 2D world (everything except building images) from
  // the 3D world (only the building images that feed the model). It goes by
  // what is STORED: a picture being tagged stays in view until Save.
  const images = useMemo(() => {
    const all = data?.images || []
    const rms = data?.image_rooms || {}
    const tps = data?.image_types || {}
    const byRoom = roomFilter
      ? all.filter((f) => (rms[f] || '') === roomFilter)
      : all.filter((f) => !rms[f] || rms[f] === '')
    if (mode === '3d') return byRoom.filter((f) => isBuildingType(tps[f]))
    // A room view shows ALL its images incl. its building-type model sources;
    // the location-level 2D tab excludes building images — those belong to
    // the 3D tab.
    if (roomFilter) return byRoom
    return byRoom.filter((f) => !isBuildingType(tps[f]))
  }, [data, roomFilter, mode])

  // Front views of THIS scope (room or location level), newest first — the
  // appearance reference a back/side render may point at.
  const frontImages = useMemo(() => {
    const tps = data?.image_types || {}
    const rooms = data?.image_rooms || {}
    return (data?.images || []).filter((f) => tps[f] === 'building-front'
      && (roomFilter ? rooms[f] === roomFilter : !rooms[f]))
  }, [data, roomFilter])

  // Truly fire-and-forget like `submitGenerate`: the request answers only when the render is done.
  const submitNight = useCallback(
    async (payload: ImageGenSubmit) => {
      if (!nightTarget) return
      const body: Record<string, unknown> = { target_type: 'night', prompt: payload.prompt }
      if (payload.backend) body.backend = payload.backend
      if (payload.loras) body.loras = payload.loras
      toast(t('Night variant queued'))
      void apiPost(
        `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(nightTarget)}/time-variant`,
        body,
      )
        .then(() => reload())
        .catch((e) => toast(t('Error') + ': ' + (e as Error).message, 'error'))
    },
    [nightTarget, locationId, reload, t, toast],
  )

  // Image shape from the floor plan: the room-model source feeds img2mesh, so
  // a 2 × 5 m room rendered at 1024² comes back as a square box. User finding
  // 2026-07-26: the generator handles LANDSCAPE canvases better for this use
  // case — the LONG side always goes to the WIDTH, whatever the rectangle's
  // orientation on the plan (the mesh takes its true footprint from the image
  // content; the plan yaw orients it later). Only a prefill; the admin
  // overrides it in the dialog. Rooms without a rectangle keep the default.
  const roomResolution = useMemo(() => {
    const w = Number(room?.layout?.w) || 0
    const d = Number(room?.layout?.d) || 0
    if (!(w > 0) || !(d > 0)) return null
    const LONG = 1024
    const ratio = Math.min(w, d) / Math.max(w, d)
    return { width: LONG, height: snapResolution(LONG * ratio) }
  }, [room?.layout?.w, room?.layout?.d])

  // Submit handler the dialog calls on Generate. Truly fire-and-forget —
  // the function returns immediately so ImageGenDialog can close right
  // away. The POST + reload run on a detached promise. Errors land in
  // the toast bus, not on the dialog (which is already gone).
  const submitGenerate = useCallback(
    async (payload: ImageGenSubmit) => {
      if (!dialogType) return
      const body: Record<string, unknown> = {
        prompt_type: promptType,
        prompt: payload.prompt,
      }
      // Room context: assign the image to the room — including the building
      // views (the room's model-source images).
      if (roomFilter) body.room_id = roomFilter
      if (payload.backend) body.backend = payload.backend
      if (payload.loras) body.loras = payload.loras
      // The dialog already carries the settings suffix in the prompt → don't duplicate it server-side.
      if (payload.prompt_settings_applied) body.settings_applied = true
      // Negative from the dialog (room-model renders): carries the items the
      // composer's negation guard moved out of the subject — without it the
      // server would fall back to the bare use-case negative and lose them.
      if (payload.negative_prompt) body.negative_prompt = payload.negative_prompt
      // Provenance of the shown prompt — the server logs it with the render.
      if (payload.llm_composed) {
        body.llm_composed = true
        body.cache_hit = !!payload.cache_hit
      }
      // Output size (empty fields = the server's use-case default).
      if (payload.width) body.width = payload.width
      if (payload.height) body.height = payload.height
      // Back/side view rendered with the front image in reference slot 1.
      if (payload.front_reference) body.front_reference = payload.front_reference
      if (typeof payload.magic_prompt === 'boolean') body.magic_prompt = payload.magic_prompt

      // Detached: do NOT await. handleSubmit will see a resolved Promise
      // immediately and trigger onClose() in the next microtask.
      void apiPost(
        `/world/locations/${encodeURIComponent(locationId)}/gallery`,
        body,
      )
        // No auto-refresh: the periodic reloads are disruptive when editing
        // something else in parallel. The new image appears on the next gallery reload.
        .then(() => toast(t('Image queued')))
        .catch((e) => {
          toast(t('Error') + ': ' + (e as Error).message, 'error')
        })
    },
    [dialogType, promptType, locationId, roomFilter, t, toast],
  )

  // Regenerate an existing gallery image — using itself as the reference.
  // Always lands as a NEW gallery image (selectable per cell).
  const submitRegenRef = useCallback(
    async (payload: ImageGenSubmit, target: { filename: string; type: string }) => {
      const body: Record<string, unknown> = {
        prompt_type: target.type,
        prompt: payload.prompt,
        reference_image: target.filename,
      }
      if (payload.backend) body.backend = payload.backend
      if (payload.loras) body.loras = payload.loras
      if (payload.prompt_settings_applied) body.settings_applied = true
      // Regenerate with the existing image as its own reference.
      if (payload.use_source_as_reference) body.use_source_as_reference = true
      // Checkbox off: replace the existing image in place instead of creating a new one.
      if (payload.create_new === false) body.replace_source = true
      // Optional "what do you want to change" request → the server rewrites the prompt
      // via LLM (same enhance_prompt function as Character/Instagram).
      if (payload.improvement_request) body.improvement_request = payload.improvement_request
      if (typeof payload.magic_prompt === 'boolean') body.magic_prompt = payload.magic_prompt
      void apiPost(`/world/locations/${encodeURIComponent(locationId)}/gallery`, body)
        .then(() => toast(t('Image queued')))
        .catch((e) => { toast(t('Error') + ': ' + (e as Error).message, 'error') })
    },
    [locationId, t, toast],
  )

  // Multi-select delete: toggle mode, collect filenames, delete sequentially.
  const [selectMode, setSelectMode] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const { ask, dialog: confirmDialog } = useConfirm()
  const toggleSelect = useCallback((image: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(image)) next.delete(image); else next.add(image)
      return next
    })
  }, [])
  const exitSelect = useCallback(() => {
    setSelectMode(false); setSelected(new Set())
  }, [])
  const removeSelected = useCallback(async () => {
    const names = Array.from(selected)
    if (!names.length) return
    setBusy('__bulk__')
    let ok = 0
    for (const image of names) {
      try {
        await apiDelete(
          `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(image)}`,
        )
        ok++
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      }
    }
    toast(t('{n} images deleted').replace('{n}', String(ok)))
    setBusy(null)
    exitSelect()
    await reload()
  }, [selected, locationId, exitSelect, reload, t, toast])

  const removeImage = useCallback(
    async (image: string) => {
      setBusy(image)
      try {
        await apiDelete(
          `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(image)}`,
        )
        await reload()
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      } finally {
        setBusy(null)
      }
    },
    [locationId, reload, t, toast],
  )
  const remove = useCallback((image: string) => ask({ title: t('Delete image'), run: () => removeImage(image),
    message: t('“{name}” is deleted for good.').replace('{name}', image) }), [ask, removeImage, t])

  // Upload a background image for this location (optionally a room, when roomFilter
  // is set) instead of generating one.
  const uploadRef = useRef<HTMLInputElement>(null)
  const uploadBg = useCallback(async (file: File) => {
    if (!file) return
    setBusy('upload')
    try {
      const fd = new FormData()
      fd.append('file', file)
      if (roomFilter) fd.append('room_id', roomFilter)
      const res = await fetch(`/world/locations/${encodeURIComponent(locationId)}/background/upload`, {
        method: 'POST', body: fd, credentials: 'same-origin',
      })
      if (!res.ok) {
        const said = await res.json().catch(() => null)
        throw new Error(typeof said?.detail === 'string' ? said.detail : `HTTP ${res.status}`)
      }
      announceWrite(`/world/locations/${locationId}`)
      await reload()
      toast(t('Saved'))
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setBusy(null)
    }
  }, [locationId, roomFilter, reload, t, toast])

  // Stable handler for opening the "move image" flow (keeps GalleryCard memoized).
  const startMove = useCallback((image: string) => {
    setMoveImage(image)
    setMoveTarget('')
  }, [])

  const generatePanel = (
    <div className="ga-gallery-generate">
      {confirmDialog}
      {imageSetOpen ? (
        <ImageSetDialog location={location} onClose={() => setImageSetOpen(false)} />
      ) : null}
      {mode === '2d' ? (
        <>
          <button
            className="ga-btn ga-btn-sm"
            disabled={!!busy}
            onClick={() => setDialogType('day')}
            title={t('Open the image generation dialog with the day prompt.')}
          >
            ☀️ {t('Generate day')}
          </button>
          <button
            className="ga-btn ga-btn-sm"
            disabled={!!busy}
            onClick={() => setDialogType('night')}
            title={t('Open the image generation dialog with the night prompt.')}
          >
            🌙 {t('Generate night')}
          </button>
          {roomFilter ? (
            <button
              className="ga-btn ga-btn-sm"
              disabled={!!busy}
              onClick={() => { setBuildingView('front'); setDialogType('building') }}
              title={t('Generate the room’s model source image (open-top interior, front or an extra view — feeds the 3D room model).')}
            >
              🏛 {t('Generate model image')}
            </button>
          ) : null}
          {!roomFilter ? (
            <button
              className="ga-btn ga-btn-sm"
              disabled={!!busy}
              onClick={() => setImageSetOpen(true)}
              title={t('Generate a full image set (location and/or all rooms, day + night) with one chosen backend — runs as sequential background jobs.')}
            >
              🖼 {t('Image set…')}
            </button>
          ) : null}
        </>
      ) : (
        <button
          className="ga-btn ga-btn-sm"
          disabled={!!busy}
          onClick={() => { setBuildingView('front'); setDialogType('building') }}
          title={t('Open the image generation dialog for the building exterior (front, back, left or right view — the sources of the 3D building model).')}
        >
          🏛 {t('Generate building')}
        </button>
      )}
      {extraActions}
      {!selectMode ? (
        <button
          className="ga-btn ga-btn-sm"
          disabled={!!busy}
          onClick={() => setSelectMode(true)}
          title={t('Select multiple images to delete them at once.')}
        >
          ☑ {t('Select')}
        </button>
      ) : (
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <button className="ga-btn ga-btn-sm ga-btn-danger"
            disabled={!!busy || selected.size === 0}
            onClick={() => ask({ title: t('Delete images'), run: removeSelected,
              message: t('Delete {n} images? Irreversible.').replace('{n}', String(selected.size)) })}>
            🗑 {busy === '__bulk__' ? t('Deleting…') : t('Delete selected ({n})').replace('{n}', String(selected.size))}
          </button>
          <button className="ga-btn ga-btn-sm" disabled={busy === '__bulk__'} onClick={exitSelect}>
            {t('Cancel')}
          </button>
        </span>
      )}
      {mode === '2d' ? (
        <>
          <button
            className="ga-btn ga-btn-sm"
            disabled={!!busy}
            onClick={() => uploadRef.current?.click()}
            title={roomFilter ? t('Upload a background image for this room.') : t('Upload a background image for this place.')}
          >
            ⬆ {t('Upload')}
          </button>
          <input
            ref={uploadRef}
            type="file"
            accept="image/*"
            style={{ display: 'none' }}
            onChange={(e) => { const f = e.target.files?.[0]; if (f) void uploadBg(f); e.target.value = '' }}
          />
        </>
      ) : null}
      <button
        className="ga-btn ga-btn-sm"
        disabled={!!busy}
        onClick={() => { void reload() }}
        title={t('Reload the gallery (show newly generated images)')}
      >
        🔄 {t('Refresh')}
      </button>
    </div>
  )

  // EVERY render type composes on the SERVER — one composer for dialog and
  // batch, and it alone decides the use case (room vs. location, indoor vs.
  // outdoor). The client neither knows the style nor the
  // subject chain anymore; it shows the finished prompt and lets it be edited.
  const composeRequest = useMemo(
    () => (dialogType
      ? {
          location_id: locationId,
          room_id: roomFilter || '',
          prompt_type: promptType,
        }
      : undefined),
    [dialogType, promptType, locationId, roomFilter],
  )
  // Same for the regenerate dialog — but its prompt is a literal adjustment
  // order, so it asks for the bare SUBJECT (no style, no hint, no guard).
  const regenRequest = useMemo(
    () => (regenTarget
      ? {
          location_id: locationId,
          room_id: roomFilter || '',
          prompt_type: regenTarget.type,
          subject_only: true,
        }
      : undefined),
    [regenTarget, locationId, roomFilter],
  )

  const nightRequest = useMemo(
    () => (nightTarget
      // `subject_only`: the style is woven around the prompt when the server renders.
      ? { location_id: locationId, prompt_type: 'night', variant_of: nightTarget, subject_only: true }
      : undefined),
    [nightTarget, locationId],
  )

  const dialog = dialogType ? (
    <ImageGenDialog
      open
      title={
        dialogType === 'day'
          ? t('Generate day image — {name}').replace('{name}', room?.name || location.name)
          : dialogType === 'night'
            ? t('Generate night image — {name}').replace('{name}', room?.name || location.name)
            : t('Generate building image — {name}').replace('{name}', room?.name || location.name)
      }
      defaultPrompt=""
      composeRequest={composeRequest}
      // The composed negative is editable and goes back with the submit — it
      // carries what the negation guard moved out of the subject.
      //
      // Every render may pick its own size; only the room-model source
      // arrives prefilled from the floor plan.
      showResolution
      defaultResolution={dialogType === 'building' ? roomResolution : null}
      viewChoice={dialogType === 'building'
        ? { value: buildingView, onChange: setBuildingView } : undefined}
      frontReferences={dialogType === 'building' ? frontImages : undefined}
      occasion="location"
      offerMagicPrompt
      onSubmit={submitGenerate}
      onClose={() => setDialogType(null)}
    />
  ) : null

  const regenDialog = regenTarget ? (
    <ImageGenDialog
      open
      title={t('Adjust image — {name}').replace('{name}', room?.name || location.name)}
      mode="regenerate"
      defaultPrompt=""
      composeRequest={regenRequest}
      hideNegative
      sourceImageUrl={`/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(regenTarget.filename)}`}
      defaultUseSource
      requireSourceReference
      defaultCreateNew
      occasion="location"
      offerMagicPrompt
      onSubmit={(payload) => submitRegenRef(payload, regenTarget)}
      onClose={() => setRegenTarget(null)}
    />
  ) : null

  const nightDialog = nightTarget ? (
    <ImageGenDialog
      open
      title={t('Generate night image — {name}').replace('{name}', room?.name || location.name)}
      defaultPrompt=""
      composeRequest={nightRequest}
      hideNegative
      sourceImageUrl={`/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(nightTarget)}`}
      defaultUseSource
      requireSourceReference
      occasion="timevariant"
      onSubmit={submitNight}
      onClose={() => setNightTarget(null)}
    />
  ) : null

  if (!data) return <div className="ga-loading">{t('Loading…')}</div>
  if (!images.length) {
    return (
      <>
        {generatePanel}
        {dialog}
        {regenDialog}
        {nightDialog}
        <div className="ga-form-hint" style={{ padding: 8 }}>
          {mode === '3d'
            ? t('No building images yet.')
            : roomFilter
              ? t('No gallery images for this room yet.')
              : t('No gallery images yet.')}
        </div>
      </>
    )
  }

  return (
    <>
      {generatePanel}
      {dialog}
      {regenDialog}
      {nightDialog}
      <div className="ga-form-section-label">
        {t('Gallery')} ({images.length})
      </div>
      <div className="ga-gallery-list">
        {images.map((filename) => {
          const meta = metas[filename] || {}
          const storedType = types[filename] || ''
          const url = `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(filename)}`
          const isBusy = busy === filename || saving
          return (
            <GalleryCard
              key={filename}
              filename={filename}
              url={url}
              type={tags[`type:${filename}`] ?? storedType}
              storedType={storedType}
              room={tags[`room:${filename}`] ?? ''}
              roomOptions={roomOptions}
              onSetRoom={setRoom}
              meta={meta}
              isBusy={isBusy}
              selectMode={selectMode}
              isSelected={selected.has(filename)}
              onToggleSelect={toggleSelect}
              onSetType={setType}
              onGenerateNight={setNightTarget}
              onRegen={setRegenTarget}
              onMove={startMove}
              onRemove={remove}
            />
          )
        })}
      </div>
      <div className="ga-gallery-save">
        <DetailToolbar inline count={unsaved} dirty={dirty} saving={saving} onDiscard={discard}
          onSave={() => { void save().then(reload) }} />
      </div>

      {moveImage ? (
        <div className="ga-modal-backdrop" onMouseDown={() => setMoveImage(null)}>
          <div className="ga-modal" style={{ maxWidth: 460 }} onMouseDown={(e) => e.stopPropagation()}>
            <div className="ga-modal-header">
              <span>{t('Move image to…')}</span>
              <button className="ga-modal-close" onClick={() => setMoveImage(null)}>×</button>
            </div>
            <div className="ga-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <img
                src={`/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(moveImage)}`}
                alt=""
                {...enlarge(
                  { src: `/world/locations/${encodeURIComponent(locationId)}/gallery/${encodeURIComponent(moveImage)}`, alt: moveImage },
                  { display: 'block', width: '100%', maxHeight: 220, objectFit: 'contain', borderRadius: 6, background: 'var(--bg, #0d1117)' })}
              />
              <label style={{ fontSize: '0.85em' }}>
                {t('Target location')}
                <select
                  className="ga-input"
                  value={moveTarget}
                  onChange={(e) => setMoveTarget(e.target.value)}
                  style={{ width: '100%', marginTop: 4 }}
                >
                  <option value="">— {t('select')} —</option>
                  {allLocations.filter((l) => l.id !== locationId).map((l) => (
                    <option key={l.id} value={l.id}>{l.name}</option>
                  ))}
                </select>
              </label>
            </div>
            <div className="ga-modal-footer" style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <button className="ga-btn" onClick={() => setMoveImage(null)}>{t('Cancel')}</button>
              <button className="ga-btn ga-btn-primary" disabled={!moveTarget} onClick={submitMove}>
                {t('Move')}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  )
}
