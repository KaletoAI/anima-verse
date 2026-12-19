/**
 * ScenePanel — the chat/scene surface of the player client (perceived room
 * scene, composer, attachments, scene-photo flow, party invites). Extracted
 * from the former 2D player (plan-3d-game stage 2, task 3).
 *
 * Contract of the cut: the host (today the 3D HUD, `hud/src/hud/Hud.tsx`)
 * keeps the ONE `/play/scene` poll, the capability derivation and the outer
 * panel chrome. This component owns the inner body: data and
 * refresh come in via props, actions (say, photo, gift, follow, party
 * respond) live here. No poll of its own — `useQueue` below joins the shared
 * 'queue-status' feed that TaskPanel & co. already share via the poll hub.
 *
 * Moved into @anima/player-ui in stage 2 task 4 so the 3D client's HUD mounts
 * the same panel. Everything it needs came along, except the large
 * image-generation dialog of the 📷 flow, which belongs to the game-admin UI —
 * the host slots it in via the `photoDialog` prop.
 */
import { othersIn, type InteractionMembers } from './interactionMembers'
import { holdPairMeter, respondPair, setPairAlt } from './pairInteractions'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore,
  type ClipboardEvent as ReactClipboardEvent, type DragEvent as ReactDragEvent,
  type ReactNode } from 'react'
import { useI18n } from './I18nProvider'
import { ApiError, apiPost, apiUpload } from './api'
import { useToast } from './Toast'
import { ChatGalleryPicker } from './ChatGalleryPicker'
import { GiftPicker, type GiftResult } from './GiftPicker'
import { SceneView, type SceneLine } from './SceneView'
import { ScenesRecap } from './ScenesRecap'
import { useQueue } from './useQueue'
import { useLightbox } from './Lightbox'
import { useEnlarge } from './ZoomButton'
import { PropActionsPanel, SceneMeters } from './PropActionsPanel'
import { propActionErrorText } from './propActionReasons'
import { onPropActionChanged, type PropActionAlt, type PropActionMeter } from './propActions'

export type { SceneLine }

/** One room of the current location as `/play/scene` lists it. `is_ground`
 *  marks the location's ground — a room like any other, entered by its id;
 *  the flag only exists so a client can label it without knowing the
 *  reserved id. `is_floor` does the same for the CORRIDOR of a storey
 *  (§ A13b), and `level` is the storey the room is on — `0` for the ground,
 *  `null` for a room without a layout, so a client never has to derive the
 *  storey of a room that has no geometry.
 *
 *  `enterable` + `reason` are the server's verdict for THIS avatar, from the
 *  same `check_access` `/play/enter-room` refuses with (task C1): a client may
 *  not offer a room the route would turn away. `reason` is the rule's own
 *  sentence, already localized — it is shown as it is, never translated again,
 *  and it is empty exactly when the room is enterable. */
export interface RoomInfo {
  id: string; name: string; is_entry: boolean; is_ground: boolean
  is_floor: boolean; level: number | null
  enterable: boolean; reason: string
}
/** A neighbour location of the avatar's cell. `may_leave` is the server's own
 *  departure decision FOR THIS DIRECTION (`boundary_entry.may_leave`): an
 *  authored pass-through opens exactly its own edge, so the answer differs
 *  from arrow to arrow and no client recomputes it.
 *
 *  `enterable` is the verdict on the whole STEP (entry edge, leave rules,
 *  `accessible_when`, the rule on the arrival room) with `reason` as its
 *  localized sentence — `may_leave` stays pure geometry beside it, so an arrow
 *  at a wall and a locked way are two different pictures. */
export interface Neighbor {
  id: string; name: string; may_leave: boolean
  enterable: boolean; reason: string
}
export type Dir = 'north' | 'south' | 'east' | 'west'

/** The avatar's running journey (E3): where it is headed, when it gets there
 *  and how far it still has to walk. The arrival comes on the WORLD CALENDAR:
 *  `eta_game` is the canonical stamp `Y0002-D109T14:00:00` (never parsed by a
 *  client), `eta_hhmm` the clock time and `eta_label` the full calendar label
 *  — both rendered by the server. Null/absent = standing still. */
export interface TravelInfo {
  target_id: string
  target_name: string
  eta_game: string
  eta_hhmm: string
  eta_label: string
  progress_m: number
  total_m: number
  arrived: boolean
}

export interface SceneData {
  avatar: string
  location_id: string
  location_name: string
  room_id: string
  room_name: string
  present: string[]
  present_detail: Array<{ name: string; avatar_url: string; expr_version?: string }>
  /** Icons behind each present name (plan-intim-privatsphaere.md, part E),
   *  contributed by packages on the server; `title` is already localised.
   *  A name without any is absent. */
  present_badges?: Record<string, Array<{ icon: string; title: string }>>
  scene: Array<{ id?: number; ts: string; content: string; kind: string; meta?: Record<string, unknown> }>
  /** Expression cache-buster per renderable SPEAKER of `scene[]` — including
   *  speakers who have left the room since (they stay in the history). The
   *  present and the avatar keep their own fields above/below. */
  speaker_expr_versions?: Record<string, string>
  follow_suggestions?: Array<{ character: string; room_id: string; room_name: string }>
  party?: { role: 'leader' | 'follower'; leader: string; members: string[] } | null
  party_invites?: Array<{ invite_id: string; inviter: string; intent_id?: string; destination_label?: string; after_arrival_label?: string; participants?: string[] }>
  /** The avatar's own party invitations nobody answered yet (the action
   *  drawer's "Waiting for {name}…" + "Take back"). */
  party_invites_sent?: Array<{ invite_id: string; invitee: string; created_at: string }>
  /** Pair interactions (app/core/interaction_engine.py). A shared action is
   *  ASKED, never imposed, so the banner shows questions waiting
   *  for the avatar, its pending or answered question, and the pair it is
   *  currently in. */
  interaction_invites?: Array<{ invite_id: string; inviter: string; pose_key: string; pose_label?: string }>
  interaction_pending?: { invite_id: string; invitee: string; pose_key: string; pose_label?: string } | null
  interaction_answered?: {
    invite_id: string; invitee: string; pose_key: string; pose_label?: string
    status: 'declined' | 'failed'; reason: string
  } | null
  /** Agreed but not started: whoever said yes is still walking over.
   *  `walking` is true when that is the avatar itself. */
  interaction_approaching?: {
    invite_id: string; partner: string; pose_key: string; pose_label?: string; walking: boolean
  } | null
  /** The running interaction; `members` includes the avatar. A FREE pair is
   *  its own scene: `scene_id` ("" for a pair a furniture run owns — its run
   *  row shows those), its gauges and the avatar's alt halves. */
  interaction?: { members: InteractionMembers; pose_key: string; pose_label?: string
    scene_id?: string; meters?: PropActionMeter[]; alt?: PropActionAlt | null } | null
  /** Who of `present` is in a pair without the avatar (the action drawer
   *  greys their free pair poses). */
  present_busy?: string[]
  rooms: RoomInfo[]
  travel?: TravelInfo | null
  /** GONE since E3 Task 5 — the grid compass they described does not exist
   *  any more and the server stopped sending both fields. Optional, not
   *  deleted, only because the 3D client still reads them; that reader dies
   *  with E4 and the two fields (and `Neighbor`/`Dir`) go with it. */
  neighbors?: Partial<Record<Dir, Neighbor | null>>
  entry_room_name?: string
  avatar_expr_version?: string
  bg_version?: string
  bg_id?: string
  capabilities?: string[]
  capability_blocks?: Record<string, string>
  capability_costs?: Record<string, Record<string, number>>
  capability_actions?: Record<string, string>
}

/** Camera framing shared by the browser screenshot and native HUD wire. */
export interface PhotoView {
  visible: Array<{ name: string; screen_x: number; screen_y: number; depth_m: number }>
  camera: { pitch_deg: number; height_m: number; fov_deg: number }
}

export interface ScreenshotPhoto {
  imageId: string
  imageUrl: string
  view: PhotoView
}

/** The fields of the host dialog's submit payload the scene-photo request uses.
 * Structurally a supertype of the game-admin dialog's own payload type, so the
 * host can hand `onSubmit` straight to it. */
export interface ScenePhotoSubmit {
  prompt: string
  secret?: boolean
  reference_image_id?: string
  backend?: string
  loras?: unknown[] | null
  negative_prompt?: string
  character_names?: string[]
  use_room?: boolean
  /** Pose-check override; absent = the occasion's routing switch decides. */
  pose_check?: boolean
  /** Magic Prompt choice; absent = the switch of the routing entry the photo lands on. */
  magic_prompt?: boolean
}

/** What the host needs to render its image-generation dialog for the 📷 flow:
 * the prepared prompt plus the two callbacks that continue/abort the flow. */
export interface PhotoDialogControl {
  /** Stable for one shot, including while its prompt is being prepared. */
  dialogId?: number
  preparing?: boolean
  promptEdited?: boolean
  onPromptChange?: (prompt: string) => void
  /** The dialog's Magic Prompt choice changed: the host prepares the prompt again in the matching form
   *  (simple with Magic Prompt), unless the user already edited it. */
  onMagicChange?: (magic: boolean) => void
  /** Up-front validation failures stay visible for retry. */
  error?: string
  referenceImageUrl?: string
  referenceImageId?: string
  /** Prompt distilled by `/play/scene-photo/prepare` (editable in the dialog). */
  prompt: string
  /** Characters the distiller recognised in the scene — pre-selected. */
  subjects: string[]
  /** Selectable subjects: visible people for a screenshot, otherwise present people plus the avatar. */
  available: string[]
  /** The active avatar — the character the "photo" routing resolves for. */
  avatar: string
  /** Generate: posts `/play/scene-photo` and closes the dialog. */
  onSubmit: (payload: ScenePhotoSubmit) => void | Promise<void>
  /** Dismiss without generating. */
  onClose: () => void
}

export interface ScenePanelProps {
  /** The `/play/scene` payload — the host owns the single poll. */
  data: SceneData | null
  /** Force a poll refresh after own actions (say, photo, gift, party). */
  refreshScene: () => Promise<void>
  /** Active avatar name (sender for the gift/photo flows). */
  avatar: string
  /** Capability gate (the host keeps the derivation from the scene payload). */
  hasCapability: (skillId: string) => boolean
  /** A room/step change is in flight (shared with the move pad). */
  moving: boolean
  /** Enter a room by id (shared with the move pad; used by "Follow"). */
  onEnterRoom: (roomId: string) => void
  /**
   * Renders the image-generation dialog of the 📷 scene-photo flow. The dialog
   * itself lives in the game-admin UI (four admin tabs share it), so it is not
   * part of this package — the host slots it in. Left unset, the 📷 button is
   * not rendered at all and the flow is unreachable: that is the 3D HUD's
   * documented v1 state, not a defect. The button is skill-gated anyway
   * (`image_generation`), so a missing button is an existing UI state.
   */
  photoDialog?: (ctl: PhotoDialogControl) => ReactNode
  /** A host screenshot waits here until the panel is mounted and prepared. */
  screenshotPhoto?: ScreenshotPhoto | null
  onScreenshotPhotoHandled?: (shot: ScreenshotPhoto) => void
  /**
   * Handed straight to `SceneView` — the panel decides nothing about them.
   * Both stay OPTIONAL, and both are inert when left out: no row is ever
   * marked and no pointer handler is attached, which is exactly the markup
   * `/play` has always rendered. The 3D HUD sets them (it measures the
   * transcript and marks the row its portrait column follows); see
   * `SCENE_ROW_ACTIVE_CLASS` / `SCENE_ROW_ID_ATTR` in `SceneView`.
   */
  highlightedId?: number | null
  onRowHover?: (id: number | null) => void
  /** Optional TTS replay handler for spoken lines in `SceneView`. */
  onSpeakLine?: (line: SceneLine) => void
  speakingLineKey?: string | null
  speakingLineState?: 'loading' | 'playing' | null
  /**
   * Something to stand BESIDE THE TRANSCRIPT, and beside nothing else: the
   * blocks under it (follow suggestions, party invites) and the composer keep
   * the panel's full width, because address chips, input and buttons are a row
   * that must not be squeezed into a column.
   *
   * OPTIONAL and inert when left out — no wrapper element is rendered at all
   * then, so `/play` produces the markup it always has. Sizing belongs to the
   * host: the row is a plain flex line (`.player-scene-row`), the two children
   * divide it. The 3D HUD puts its portrait column here.
   */
  transcriptAside?: ReactNode
}

/** Chat image attachment (#5 upload / #6 gallery). Exactly one source is set:
 * `image_id` for an upload, `image_url` for a library pick. `preview` is the
 * URL shown in the composer thumbnail. `uploading` gates send during upload. */
type AttachInfo = { image_id?: string; image_url?: string; preview: string; uploading?: boolean }
/** Scene-photo dialog snapshot, including in-flight preparation. */
type PhotoDlgInfo = { dialogId: number; preparing: boolean; promptEdited?: boolean; error?: string;
  prompt: string; subjects: string[]; present: string[]; screenshot?: ScreenshotPhoto }

// Module-level draft cache (same pattern as the Lightbox singleton): the host
// unmounts this component whenever its panel closes (the HUD's chat panel
// withdraws by itself in auto mode). The cache keeps the transient composer
// state across those remounts, so the panel stays self-contained.
// Keyed by avatar: a full host remount (avatar gate, page load) mounts the
// panel with avatar '' first, which discards the cache. Never persisted anywhere.
// Photo preparation uses a subscribed snapshot: its result reaches a successor
// mount too, and a shot's stable id invalidates late answers after replace/close.
// Upload completions still write directly to the cache while unmounted; an
// in-flight upload is dropped (and its blob URL revoked) on the next mount.
// CONSTRAINT: one mounted ScenePanel per document. A second instance would
// cross-wire composers through this shared object (unlike the Lightbox, whose
// singleton is deliberately global one-host state). If Task 5 ever mounts two,
// the cache must become per-instance (keyed or lifted).
const draft = {
  avatar: '',
  text: '',
  volume: 'normal',
  addressees: [] as string[],
  attach: null as AttachInfo | null,
  pickerOpen: false,
  giftOpen: false,
  photoDlg: null as PhotoDlgInfo | null,
}

let photoGeneration = 0
const photoListeners = new Set<() => void>()
const subscribePhoto = (listener: () => void) => {
  photoListeners.add(listener)
  return () => { photoListeners.delete(listener) }
}
const getPhotoDraft = () => draft.photoDlg
function setPhotoDlg(value: PhotoDlgInfo | null) {
  draft.photoDlg = value
  photoListeners.forEach((listener) => listener())
}

function resetDraft(avatar: string) {
  ++photoGeneration
  draft.avatar = avatar
  draft.text = ''
  draft.volume = 'normal'
  draft.addressees = []
  draft.attach = null
  draft.pickerOpen = false
  draft.giftOpen = false
  draft.photoDlg = null
}

export function ScenePanel({ data, refreshScene, avatar, hasCapability, moving, onEnterRoom,
  photoDialog, screenshotPhoto, onScreenshotPhotoHandled, highlightedId, onRowHover,
  onSpeakLine, speakingLineKey, speakingLineState, transcriptAside }: ScenePanelProps) {
  const { t } = useI18n()
  useEffect(() => onPropActionChanged(() => { void refreshScene() }), [refreshScene])
  // Different avatar than the cached draft (incl. the '' of a fresh host
  // mount) → drop the cache BEFORE the initializers below read it.
  if (draft.avatar !== avatar) resetDraft(avatar)
  const [text, setText] = useState(draft.text)
  const [volume, setVolume] = useState(draft.volume)
  const [addressees, setAddressees] = useState<string[]>(draft.addressees)
  const [sending, setSending] = useState(false)
  // An `uploading: true` attach in the cache is dropped at mount: the upload's
  // completion callback belongs to the previous instance and can never resolve
  // into this one — keeping it would leave the send button dead forever. Its
  // preview blob URL is revoked here (same as the × button does), otherwise
  // every interrupted upload would leak one object URL.
  const [attach, setAttach] = useState<AttachInfo | null>(() => {
    if (draft.attach?.uploading) {
      URL.revokeObjectURL(draft.attach.preview)
      draft.attach = null
    }
    return draft.attach
  })
  const [pickerOpen, setPickerOpen] = useState(draft.pickerOpen)
  const [giftOpen, setGiftOpen] = useState(draft.giftOpen)
  // Write-through on every render (same pattern as PlayerApp's state→ref sync):
  // the cache always holds the last rendered values, so an unmount loses nothing.
  draft.text = text
  draft.volume = volume
  draft.addressees = addressees
  draft.attach = attach
  draft.pickerOpen = pickerOpen
  draft.giftOpen = giftOpen
  const fileInputRef = useRef<HTMLInputElement>(null)
  const lightbox = useLightbox()
  const enlarge = useEnlarge()
  const { toast } = useToast()

  const toggleAddressee = useCallback((name: string) => {
    setAddressees((prev) =>
      prev.includes(name) ? prev.filter((n) => n !== name) : [...prev, name])
  }, [])

  const send = useCallback(async () => {
    // An attached image alone is a valid message; an upload still in flight is not.
    const hasImage = !!(attach && (attach.image_id || attach.image_url))
    if ((!text.trim() && !hasImage) || sending || attach?.uploading) return
    setSending(true)
    // Optimistically clear the LOCAL composer state before the request. The
    // discrete event handler flushes a render of the still-mounted instance
    // whose write-through puts the cleared values into the draft cache — so a
    // grid remount at ANY later point mounts with an empty composer and the
    // already-sent text/attachment cannot be resurrected (no duplicate send).
    // A cache-only clear cannot give this guarantee: the mounted instance
    // rewrites the cache from its own state on every render. The request
    // below uses the closed-over values; a failure restores them.
    setText('')
    setAttach(null)
    try {
      const addr = volume === 'whisper' ? addressees.slice(0, 1) : addressees
      const said = await apiPost<{ spell_routing_missing?: boolean }>('/play/say', {
        content: text, volume, addressees: addr,
        ...(attach?.image_id ? { image_id: attach.image_id } : {}),
        ...(attach?.image_url ? { image_url: attach.image_url } : {}),
      })
      // Spell detection has no model assigned — the words were said, but no
      // spell could be cast. Saying nothing here is what made this look like a
      // broken spell instead of a missing setting (A3).
      if (said?.spell_routing_missing) {
        toast(t('You carry spell items, but no model is assigned to spell detection — '
          + 'the words were spoken, no spell was cast.'), 'error')
      }
      await refreshScene()
    } catch {
      // Failed send keeps the draft (pre-cut behaviour): restore the local
      // state (still-mounted case) AND the cache (this instance may already
      // be unmounted with no successor yet — without the direct mutation the
      // next mount would lose the draft). Only the ordering "failure while a
      // NEW instance is already mounted" still loses the draft: that
      // instance's write-through overwrites the restore (parity table).
      // The api client handles the auth redirect.
      setText(text)
      setAttach(attach)
      draft.text = text
      draft.attach = attach
    } finally {
      setSending(false)
    }
  }, [text, volume, addressees, sending, attach, refreshScene, toast, t])

  // 📷 scene photo: open the editable dialog immediately, then distill the
  // prompt from the recent room conversation (+ person descriptions) in the
  // background; step 2 generates into the avatar's
  // gallery; public photos announce it, secret photos can be discovered.
  const photoSkill = data?.capability_actions?.scene_photo || ''
  const photoBlock = data?.capability_blocks?.[photoSkill] || ''
  const photoCost = Object.entries(data?.capability_costs?.[photoSkill] || {})
    .map(([stat, amount]) => `${amount} ${stat}`).join(', ')
  const [photoBusy, setPhotoBusy] = useState(false)
  const [photoError, setPhotoError] = useState('')
  const photoDlg = useSyncExternalStore(subscribePhoto, getPhotoDraft, getPhotoDraft)
  const takePhoto = useCallback(async (screenshot?: ScreenshotPhoto) => {
    if (photoBusy) return
    // The host may remount with the same screenshot prop before acknowledging it.
    if (screenshot && draft.photoDlg?.screenshot?.imageId === screenshot.imageId) return
    const dialogId = ++photoGeneration
    setPhotoError('')
    setPhotoDlg({ dialogId, preparing: true, prompt: '', subjects: [], present: [], screenshot })
    try {
      const d = await apiPost<{ ok?: boolean; prompt?: string; subjects?: string[]; present?: string[]; error?: string }>(
        '/play/scene-photo/prepare', screenshot ? { view: screenshot.view } : {})
      if (dialogId !== photoGeneration || !draft.photoDlg) return
      if (!d?.ok) throw new Error(d?.error || t('Photo failed.'))
      setPhotoDlg({ ...draft.photoDlg, preparing: false,
        prompt: draft.photoDlg.promptEdited ? draft.photoDlg.prompt : d.prompt || '',
        subjects: d.subjects || [], present: d.present || [] })
    } catch (e) {
      if (dialogId !== photoGeneration || !draft.photoDlg) return
      setPhotoDlg({ ...draft.photoDlg, preparing: false,
        error: (e as Error).message || t('Photo failed.') })
    }
  }, [photoBusy, t])
  // Magic Prompt toggled in the dialog: prepare again in the matching form (simple with Magic Prompt) — never
  // over a prompt the user edited. A newer toggle wins over an older answer.
  const magicPrepare = useRef(0)
  const reprepareForMagic = useCallback(async (magic: boolean) => {
    const dlg = draft.photoDlg
    if (!dlg || dlg.promptEdited) return
    const { dialogId, screenshot } = dlg
    const ticket = ++magicPrepare.current
    setPhotoDlg({ ...dlg, preparing: true })
    try {
      const d = await apiPost<{ ok?: boolean; prompt?: string; subjects?: string[]; present?: string[]; error?: string }>(
        '/play/scene-photo/prepare', { ...(screenshot ? { view: screenshot.view } : {}), magic_prompt: magic })
      if (ticket !== magicPrepare.current || draft.photoDlg?.dialogId !== dialogId) return
      if (!d?.ok) throw new Error(d?.error || t('Photo failed.'))
      setPhotoDlg({ ...draft.photoDlg, preparing: false,
        prompt: draft.photoDlg.promptEdited ? draft.photoDlg.prompt : d.prompt || '' })
    } catch (e) {
      if (ticket !== magicPrepare.current || draft.photoDlg?.dialogId !== dialogId) return
      setPhotoDlg({ ...draft.photoDlg, preparing: false,
        error: (e as Error).message || t('Photo failed.') })
    }
  }, [t])
  const preparingScreenshot = useRef<ScreenshotPhoto | null>(null)
  useEffect(() => {
    if (!screenshotPhoto || photoBusy || preparingScreenshot.current === screenshotPhoto) return
    preparingScreenshot.current = screenshotPhoto
    void takePhoto(screenshotPhoto)
    // Acknowledge consumption now: a remount must not prepare this shot again.
    onScreenshotPhotoHandled?.(screenshotPhoto)
  }, [screenshotPhoto, photoBusy, takePhoto, onScreenshotPhotoHandled])

  const submitPhoto = useCallback(async (payload: ScenePhotoSubmit) => {
    if (photoBusy) return
    ++photoGeneration  // A manually supplied prompt no longer needs the pending answer.
    if (draft.photoDlg) setPhotoDlg({ ...draft.photoDlg, preparing: false })
    setPhotoBusy(true)
    setPhotoError('')
    try {
      const d = await apiPost<{ status: string; photo_id: string; discovered_by?: string[] }>('/play/scene-photo', {
        prompt: payload.prompt,
        secret: payload.secret === true,
        ...(payload.reference_image_id ? { reference_image_id: payload.reference_image_id } : {}),
        backend: payload.backend || '',
        loras: payload.loras || null,
        negative_prompt: payload.negative_prompt || '',
        character_names: payload.character_names || null,
        use_room: payload.use_room !== false,
        ...(typeof payload.pose_check === 'boolean' ? { pose_check: payload.pose_check } : {}),
        ...(typeof payload.magic_prompt === 'boolean' ? { magic_prompt: payload.magic_prompt } : {}),
      })
      if (d?.status === 'accepted') {
        setPhotoDlg(null)
        const noticed = d.discovered_by?.length
          ? t('{names} noticed!').replace('{names}', d.discovered_by.join(', ')) : ''
        toast([t('Rendering photo…'), noticed].filter(Boolean).join(' '), 'info')
        await refreshScene()
      } else {
        setPhotoError(t('Photo failed.'))
      }
    } catch (e) {
      setPhotoError(t((e as Error).message || 'Photo failed.'))
    } finally {
      setPhotoBusy(false)
    }
  }, [photoBusy, toast, t, refreshScene])

  // Upload a picked/pasted/dropped file → attach by image_id. A local object URL
  // is shown immediately as the preview while the upload resolves.
  const uploadImage = useCallback(async (file: File) => {
    if (!file.type.startsWith('image/')) return
    const localPreview = URL.createObjectURL(file)
    setAttach({ preview: localPreview, uploading: true })
    try {
      const r = await apiUpload<{ image_id: string }>('/chat/me/upload-image', file)
      const done = { image_id: r.image_id, preview: localPreview, uploading: false }
      setAttach(done)
      // Direct cache writes on both completion paths: they cover the ordering
      // "completion lands while the panel is unmounted and no successor has
      // mounted yet" (the finished attachment then appears on the next
      // mount). If a new instance mounted mid-upload, its attach initializer
      // has already dropped this upload and its write-through overwrites
      // these values — the upload result is discarded, never stuck.
      draft.attach = done
    } catch {
      setAttach(null)
      draft.attach = null
      URL.revokeObjectURL(localPreview)
    }
  }, [])

  const onComposerPaste = useCallback((e: ReactClipboardEvent) => {
    const item = Array.from(e.clipboardData.items).find((it) => it.type.startsWith('image/'))
    if (item) {
      const f = item.getAsFile()
      if (f) { e.preventDefault(); uploadImage(f) }
    }
  }, [uploadImage])

  const onComposerDrop = useCallback((e: ReactDragEvent) => {
    const f = Array.from(e.dataTransfer.files).find((x) => x.type.startsWith('image/'))
    if (f) { e.preventDefault(); uploadImage(f) }
  }, [uploadImage])

  // Party (travel together): answer an invitation in the chat window. Leaving
  // sits in the host's party surface (the 3D HUD's party badge in the top bar).
  const handlePartyRespond = useCallback(async (inviteId: string, accept: boolean) => {
    try {
      const res = await apiPost<{ status?: string; inviter?: string }>(
        '/play/party/respond', { invite_id: inviteId, accept })
      // A party is formed face to face: if the inviter has moved on in the
      // meantime, joining fails — say so instead of letting the row vanish.
      if (res?.status === 'not_present') {
        toast(t('{name} is no longer here — you cannot travel together.')
          .replace('{name}', res.inviter || ''), 'error')
      }
      await refreshScene()
    }
    catch { /* ignore */ }
  }, [refreshScene, toast, t])

  /** Answer a shared action the avatar was offered. A "no" is an ordinary
   *  answer; a "yes" the world refuses (the other one walked off while the
   *  question stood) comes back as 409 and is shown as the reason it is.
   *
   *  The in-flight guard is not cosmetic: two answers to the same question
   *  would both reach the engine, and the second would be told the pair the
   *  first just started is "already busy with someone". */
  const [answering, setAnswering] = useState('')
  const handleInteractRespond = useCallback(async (inviteId: string, accept: boolean) => {
    if (answering) return
    setAnswering(inviteId)
    try {
      await respondPair(inviteId, accept, data?.interaction_invites?.find(inv => inv.invite_id === inviteId)?.inviter)
    }
    catch (e) {
      const detail = e instanceof ApiError ? String(e.detail || '') : ''
      if (detail) toast(detail, 'error')
    }
    await refreshScene()
    setAnswering('')
  }, [answering, data?.interaction_invites, refreshScene, toast])

  /** Take back the avatar's own open proposal. */
  const handleInteractCancel = useCallback(async (inviteId: string) => {
    try { await apiPost('/play/interact/cancel', { invite_id: inviteId }) }
    catch { /* ignore */ }
    await refreshScene()
  }, [refreshScene])

  /** Step out of the running pair (both partners are released). */
  const handleInteractEnd = useCallback(async () => {
    try { await apiPost('/play/interact/end', {}) }
    catch { /* ignore */ }
    await refreshScene()
  }, [refreshScene])

  /** Hold back / an alt half in the free pair scene — the same row the
   *  furniture run shows (`SceneMeters`); a refusal is shown as its reason. */
  const [sceneBusy, setSceneBusy] = useState(false)
  const handleSceneChange = useCallback(async (operation: () => Promise<void>) => {
    if (sceneBusy) return
    setSceneBusy(true)
    try { await operation() }
    catch (e) { toast(propActionErrorText(e, t), 'error') }
    await refreshScene()
    setSceneBusy(false)
  }, [sceneBusy, refreshScene, toast, t])

  // `id` is carried through: it is the stable key of a row and what a host
  // addresses a row by (`data-scene-id`). `volume` stays dropped on purpose —
  // handing it over would switch on SceneView's whisper/shout formatting,
  // which is a change of its own and not asked for here.
  const lines: SceneLine[] = (data?.scene || []).map((p) => ({
    id: p.id, ts: p.ts, content: p.content, kind: p.kind, meta: p.meta,
  }))
  const present = data?.present || []
  // Scene indicator: ONLY replies ("X is responding …"), no background
  // thoughts. The task panel shows all LLM calls (thoughts too) independently.
  const { agentActivity } = useQueue(2000)
  const thinkingHere = present
    .filter((p) => agentActivity[p]?.responding)
    .map((p) => ({ name: p, responding: true }))

  // Auto-scroll the scene to the end (newest perception at the bottom). "Stick
  // to bottom": only follow along when the user already is at the bottom — do
  // not yank them away while they scrolled up to read.
  const sceneScrollRef = useRef<HTMLDivElement>(null)
  const sceneStickRef = useRef(true)
  const onSceneScroll = useCallback(() => {
    const el = sceneScrollRef.current
    if (!el) return
    sceneStickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48
  }, [])
  useEffect(() => {
    const el = sceneScrollRef.current
    if (el && sceneStickRef.current) el.scrollTop = el.scrollHeight
  }, [lines.length, thinkingHere.length])

  // Prune the addressee selection as soon as the present set changes (e.g.
  // after a room/location change) — otherwise someone from the old room stays
  // addressed who is not even here. The backend filters too; this is the UI side.
  // Beware: the join separator is a U+0001 control character, carried over
  // verbatim from PlayerApp so adjacent names cannot collide.
  const presentKey = present.join('\u0001')
  useEffect(() => {
    setAddressees((prev) => {
      const next = prev.filter((n) => present.includes(n))
      return next.length === prev.length ? prev : next
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [presentKey])

  // The transcript, and only the transcript, is what an aside stands next to.
  // Without one it is rendered exactly where it always was — no row element in
  // between — so a host that asks for nothing gets the markup of before.
  const transcript = (
    <div className="player-scene-scroll" ref={sceneScrollRef} onScroll={onSceneScroll}>
      <SceneView lines={lines} emptyHint={t('Nothing here yet.')} thinking={thinkingHere}
        onOpenImage={(u) => lightbox.open({ src: u })}
        highlightedId={highlightedId} onRowHover={onRowHover}
        onSpeakLine={onSpeakLine} speakingLineKey={speakingLineKey} speakingLineState={speakingLineState} />
    </div>
  )

  return (
    <>
      <div className="player-scene-body">
        <ScenesRecap />
        {transcriptAside
          ? (
            <div className="player-scene-row">
              {transcriptAside}
              {transcript}
            </div>
          )
          : transcript}

        {/* Only what RUNS stays here (incoming / outgoing / current, with
            Accept / Decline / Stop / meters): it needs an answer now. What
            can be STARTED — poses, furniture, pair actions — lives in the
            host's action tree (`ActionsTree`; the 3D HUD's drawer beside the
            chat). */}
        {data?.avatar ? <PropActionsPanel showOffers={false} /> : null}

        {(data?.follow_suggestions?.length ?? 0) > 0 && (
          <div style={{
            flex: '0 0 auto', padding: '6px 12px', display: 'flex', flexWrap: 'wrap',
            gap: 10, alignItems: 'center', borderTop: '1px solid var(--border, #30363d)',
            background: 'rgba(214,176,106,0.08)',
          }}>
            {data!.follow_suggestions!.map((f) => (
              <span key={f.character} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#d6b06a' }}>
                  {f.character} {t('went to')} {f.room_name}.
                </span>
                <button onClick={() => onEnterRoom(f.room_id)} disabled={moving}
                  className="player-chip player-chip-follow">
                  {t('Follow')}
                </button>
              </span>
            ))}
          </div>
        )}

        {((data?.interaction_invites?.length ?? 0) > 0 || data?.interaction_pending
          || data?.interaction_answered || data?.interaction_approaching || data?.interaction) && (
          <div style={{
            flex: '0 0 auto', padding: '6px 12px', display: 'flex', flexWrap: 'wrap',
            gap: 10, alignItems: 'center', borderTop: '1px solid var(--border, #30363d)',
            background: 'rgba(214,176,106,0.10)',
          }}>
            {(data?.interaction_invites ?? []).map((inv) => (
              <span key={inv.invite_id} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#d6b06a' }}>
                  🤝 {t('{name} suggests {pose} to you.')
                    .replace('{name}', inv.inviter).replace('{pose}', inv.pose_label || inv.pose_key)}
                </span>
                <button onClick={() => handleInteractRespond(inv.invite_id, true)}
                  disabled={!!answering} className="player-chip player-chip-follow">
                  {t('Yes')}
                </button>
                <button onClick={() => handleInteractRespond(inv.invite_id, false)}
                  disabled={!!answering} className="player-chip">
                  {t('No')}
                </button>
              </span>
            ))}
            {data?.interaction_pending && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#d6b06a' }}>
                  🤝 {t('Waiting for {name} to answer about {pose}.')
                    .replace('{name}', data.interaction_pending.invitee)
                    .replace('{pose}', data.interaction_pending.pose_label || data.interaction_pending.pose_key)}
                </span>
                <button onClick={() => handleInteractCancel(data!.interaction_pending!.invite_id)}
                  className="player-chip">
                  {t('Take back')}
                </button>
              </span>
            )}
            {data?.interaction_answered && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#d6b06a' }}>
                  🤝 {(data.interaction_answered.status === 'declined'
                    ? t('{name} does not feel like {pose} right now.')
                    : t('{pose} with {name} is not possible: {reason}'))
                    .replace('{name}', data.interaction_answered.invitee)
                    .replace('{pose}', data.interaction_answered.pose_label || data.interaction_answered.pose_key)
                    .replace('{reason}', data.interaction_answered.reason)}
                </span>
                <button onClick={() => handleInteractCancel(data!.interaction_answered!.invite_id)}
                  className="player-chip">
                  {t('Dismiss')}
                </button>
              </span>
            )}
            {data?.interaction_approaching && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#d6b06a' }}>
                  🤝 {(data.interaction_approaching.walking
                    ? t('On your way to {name} for {pose}.')
                    : t('{name} is on their way to you for {pose}.'))
                    .replace('{name}', data.interaction_approaching.partner)
                    .replace('{pose}', data.interaction_approaching.pose_label || data.interaction_approaching.pose_key)}
                </span>
                <button onClick={() => handleInteractCancel(data!.interaction_approaching!.invite_id)}
                  className="player-chip">
                  {t('Call it off')}
                </button>
              </span>
            )}
            {data?.interaction && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#d6b06a' }}>
                  🤝 {t('{pose} with {name}.')
                    .replace('{pose}', data.interaction.pose_label || data.interaction.pose_key)
                    .replace('{name}', othersIn(data.interaction.members, data.avatar).join(', '))}
                </span>
                <button onClick={handleInteractEnd} className="player-chip">
                  {t('Stop')}
                </button>
                {data.interaction.scene_id ? (
                  <SceneMeters meters={data.interaction.meters} viewer={data.avatar}
                    alt={data.interaction.alt} busy={sceneBusy}
                    onHold={(held) => handleSceneChange(() => holdPairMeter(data!.interaction!.scene_id!, held))}
                    onAlt={(id) => handleSceneChange(() => setPairAlt(data!.interaction!.scene_id!, id))} />
                ) : null}
              </span>
            )}
          </div>
        )}

        {(data?.party_invites?.length ?? 0) > 0 && (
          <div style={{
            flex: '0 0 auto', padding: '6px 12px', display: 'flex', flexWrap: 'wrap',
            gap: 10, alignItems: 'center', borderTop: '1px solid var(--border, #30363d)',
            background: 'rgba(120,170,255,0.10)',
          }}>
            {data!.party_invites!.map((inv) => (
              <span key={inv.invite_id} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82em' }}>
                <span style={{ fontStyle: 'italic', color: '#78aaff' }}>
                  👥 {inv.inviter} {t('invites you to travel together.')}
                  {inv.destination_label ? <span> {t('Destination')}: {inv.destination_label}.</span> : null}
                  {inv.intent_id || inv.after_arrival_label ? <span> {t('After arrival')}: {inv.after_arrival_label || t('Travel only')}.</span> : null}
                  {inv.participants?.length ? <span> {t('Participants')}: {inv.participants.join(', ')}.</span> : null}
                </span>
                <button onClick={() => handlePartyRespond(inv.invite_id, true)}
                  className="player-chip player-chip-follow">
                  {t('Join')}
                </button>
                <button onClick={() => handlePartyRespond(inv.invite_id, false)}
                  className="player-chip">
                  {t('Decline')}
                </button>
              </span>
            ))}
          </div>
        )}

        <div className="player-composer"
          onDragOver={(e) => { if (Array.from(e.dataTransfer.types).includes('Files')) e.preventDefault() }}
          onDrop={onComposerDrop}>
          {present.length > 0 && (
            <div className="player-address-row">
              <span className="player-address-label">{t('Address')}:</span>
              {present.map((name) => {
                const on = addressees.includes(name)
                return (
                  <button key={name} onClick={() => toggleAddressee(name)}
                    className={`player-chip${on ? ' on' : ''}`}>
                    {name}
                    {(data?.present_badges?.[name] || []).map((b, i) => (
                      <span key={i} title={b.title} style={{ marginLeft: 3 }}>{b.icon}</span>
                    ))}
                  </button>
                )
              })}
            </div>
          )}
          {attach && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
              <div style={{ position: 'relative', flex: '0 0 auto' }}>
                <img src={attach.preview} alt={t('Attached image')}
                  {...enlarge({ src: attach.preview, alt: t('Attached image') }, {
                    width: 56, height: 56, objectFit: 'cover', borderRadius: 6,
                    border: '1px solid var(--border, #30363d)',
                    opacity: attach.uploading ? 0.5 : 1,
                  })} />
                <button type="button" onClick={() => setAttach(null)} title={t('Remove')}
                  style={{
                    position: 'absolute', top: -6, right: -6, width: 18, height: 18,
                    borderRadius: '50%', border: 'none', cursor: 'pointer',
                    background: 'var(--danger, #da3633)', color: '#fff', fontSize: 11,
                    lineHeight: '18px', padding: 0,
                  }}>×</button>
              </div>
              <span style={{ fontSize: '0.8em', opacity: 0.7 }}>
                {attach.uploading ? t('Uploading…') : t('Image attached')}
              </span>
            </div>
          )}
          <textarea className="player-composer-input" rows={3} value={text} disabled={sending}
            onChange={(e) => setText(e.target.value)}
            onPaste={onComposerPaste}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
            placeholder={sending ? t('Waiting for a reply…') : t('Say something…')} />
          <input ref={fileInputRef} type="file" accept="image/*" style={{ display: 'none' }}
            onChange={(e) => { const f = e.target.files?.[0]; if (f) uploadImage(f); e.target.value = '' }} />
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8 }}>
            <select className="ga-input" value={volume} onChange={(e) => setVolume(e.target.value)}
              style={{ flex: '0 0 auto', width: 'auto' }}>
              <option value="whisper">{t('whisper')}</option>
              <option value="normal">{t('normal')}</option>
              <option value="shout">{t('shout')}</option>
            </select>
            <button type="button" className="player-chip" title={t('Upload image')}
              onClick={() => fileInputRef.current?.click()} disabled={sending}>📎</button>
            <button type="button" className="player-chip" title={t('Pick from gallery')}
              onClick={() => setPickerOpen(true)} disabled={sending}>🖼</button>
            <button type="button" className="player-chip" title={t('Give a gift')}
              onClick={() => setGiftOpen(true)} disabled={sending || present.length === 0}>🎁</button>
            {photoDialog && hasCapability(photoSkill) && (
              <button type="button" className="player-chip"
                title={[photoBlock || t('Take a photo of the current moment (saved to your gallery)'),
                  photoCost ? `${t('Cost')}: ${photoCost}` : ''].filter(Boolean).join(' — ')}
                style={{ marginLeft: 12, ...(photoBlock ? { opacity: 0.45, cursor: 'default',
                  textDecoration: 'line-through', border: '1px solid var(--danger, #da3633)' } : {}) }}
                onClick={() => void takePhoto()} disabled={photoBusy || !!photoBlock}>
                {photoBusy ? '⌛' : '📷'}
              </button>
            )}
            <span style={{ flex: 1 }} />
            <button className="player-btn-primary" onClick={send}
              disabled={sending || attach?.uploading || (!text.trim() && !attach)}>
              {sending ? t('Sending…') : t('Send')}
            </button>
          </div>
          {volume === 'whisper' && addressees.length !== 1 && (
            <div style={{ opacity: 0.6, fontSize: '0.8em', marginTop: 4 }}>
              {t('Whispering needs exactly one addressee.')}
            </div>
          )}
        </div>
      </div>
      {pickerOpen && (
        <ChatGalleryPicker
          onClose={() => setPickerOpen(false)}
          onPick={(url) => { setAttach({ image_url: url, preview: url }); setPickerOpen(false) }}
        />
      )}
      {photoDlg && photoDialog?.({
        dialogId: photoDlg.dialogId,
        preparing: photoDlg.preparing,
        promptEdited: photoDlg.promptEdited,
        onPromptChange: (prompt) => {
          if (draft.photoDlg?.dialogId === photoDlg.dialogId) {
            setPhotoDlg({ ...draft.photoDlg, prompt, promptEdited: true })
          }
        },
        onMagicChange: (magic) => { void reprepareForMagic(magic) },
        prompt: photoDlg.prompt,
        subjects: photoDlg.subjects,
        available: photoDlg.screenshot || photoDlg.preparing || photoDlg.error ? photoDlg.present
          : Array.from(new Set([...photoDlg.present, ...(avatar ? [avatar] : [])])),
        referenceImageId: photoDlg.screenshot?.imageId,
        referenceImageUrl: photoDlg.screenshot?.imageUrl,
        avatar,
        error: photoError || photoDlg.error,
        onSubmit: submitPhoto,
        onClose: () => { ++photoGeneration; setPhotoDlg(null); setPhotoError('') },
      })}
      {giftOpen && (
        <GiftPicker
          avatar={avatar}
          recipients={present}
          defaultRecipient={addressees.length === 1 ? addressees[0] : undefined}
          onClose={() => setGiftOpen(false)}
          onGifted={(r: GiftResult) => {
            setGiftOpen(false)
            toast(
              `${t('Gift sent')}: ${r.item_name} → ${r.to_character}` +
                (r.boost ? ` (+${r.boost} ${t('relationship')})` : ''),
              'success',
            )
            refreshScene()
          }}
        />
      )}
    </>
  )
}
