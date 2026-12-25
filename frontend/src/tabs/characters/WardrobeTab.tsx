/**
 * WardrobeTab (Game-Admin) — inventory + outfit as a paper doll, identical to
 * the /play BelongingsPanel but for the SELECTED character (not the avatar).
 *
 * Source: GET /characters/{c}/belongings (same shape as /play/belongings).
 * Setters: POST /inventory/characters/{c}/{equip,unequip,apply-outfit-set},
 * GET/POST /characters/{c}/outfit-lock for the "keep this outfit" switch.
 * Modes (WardrobeGarment; plan 2026-11-12-unified-worn-pieces Task 9): GET
 * /characters/{c}/garments for the item settings of every outfit-piece row
 * (PieceItemSettings: mode, material, "Can be worn open" — one draft per row; a filter asks before it hides an edited
 * one), the own-mesh chips and the layer-order warning; after a mode
 * change the row's wearers line ("worn by K characters now" · "Build for them
 * (cost)"); one chain dialog per own-mesh piece ("Mesh steps") while it is only
 * held — a piece WORN on the figure pipeline has its one entry in the Figure
 * tab (plan Task 10; the row links there instead). No hair row (Ruling P3 of
 * Task 14): the hairstyles live in their own Hairstyles tab; a saved outfit
 * names the hairstyle it wears (OutfitHairstyleSelect, D5 — a draft with its own Save, POST
 * /inventory/characters/{c}/outfit-sets/{id}/hairstyle, stored only).
 * Boot hem (BootHemControl): GET/POST /characters/{c}/outfit-options, shown
 * under the worn boot when own-mesh trousers are worn with it.
 */
import { AccessoryPieceControls } from './WardrobeAccessory'
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost, apiDelete, setOutfitOptions, type BootHemMode, type BootHemState } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { FilterChipRow } from '../../components/FilterChipRow'
import { FieldModelRefs } from './FieldModelRefs'
import {
  GarmentPieceDialog, PieceItemSettings, PieceStateToggle, PieceStatusChip,
  TemplatePieceControls, WearersLine,
} from './WardrobeGarment'
import { closableDisabled, hairstyleLabel, isOwnMeshMode, meshModeOf } from './figureModel'
import { useWardrobeGarments } from './useGarment'
import { ConfirmDialog, PromptPreview } from '@anima/player-ui'
import { thumbUrl, thumbWidth } from '@anima/player-ui'
import { useConfirm } from '../../lib/useConfirm'
import { UnsavedScopeProvider } from '../../lib/UnsavedScopeProvider'
import { useRecordDraft, useUnsavedScope } from '../../lib/useDraft'
import { DetailToolbar } from '../../components/DetailToolbar'

// Anchor positions (x%, y%) in the image coordinate system (silhouette.svg).
const SLOT_ANCHOR: Record<string, [number, number]> = {
  head: [50, 6], neck: [50, 19], outer: [33, 40], top: [50, 33],
  underwear_top: [66, 33], bottom: [50, 55], underwear_bottom: [66, 55],
  legs: [50, 73], feet: [50, 92], hands: [10, 54], face: [50, 11],
}

function ItemIcon({ itemId, hasImage, emoji, size }: { itemId: string; hasImage: boolean; emoji: string; size: number }) {
  const [failed, setFailed] = useState(false)
  return (
    <span style={{
      width: size, height: size, flex: '0 0 auto', borderRadius: 4, overflow: 'hidden',
      background: 'rgba(255,255,255,0.08)', display: 'flex', alignItems: 'center',
      justifyContent: 'center', fontSize: Math.round(size * 0.6), lineHeight: 1,
    }}>
      {hasImage && !failed
        ? <img src={thumbUrl(`/inventory/items/${encodeURIComponent(itemId)}/image`, thumbWidth(size))} alt=""
            loading="lazy" decoding="async"
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
            onError={() => setFailed(true)} />
        : emoji}
    </span>
  )
}

interface Item {
  item_id: string; name: string; description: string; quantity: number; category: string
  consumable: boolean; equipped: boolean; is_outfit: boolean; slots: string[]
  outfit_types: string[]; is_spell: boolean; incantation: string
  image: boolean; rarity: string
}
const RARITY_COLOR: Record<string, string> = {
  common: 'rgba(255,255,255,0.18)', rare: '#5b9cff', unique: '#e0a106',
}
interface Equipped { item_id: string; name: string; image: boolean }
interface Belongings {
  avatar: string; slot_order: string[]; slot_labels: Record<string, string>
  equipped: Record<string, Equipped>; items: Item[]
  outfit_sets: Array<{ id: string; name: string }>; max_slots: number
  // Species package contributions (body-slot core): silhouette asset +
  // per-slot anchor positions; empty = core defaults below.
  silhouette_url?: string
  slot_anchors?: Record<string, [number, number]>
}
const EMPTY: Belongings = {
  avatar: '', slot_order: [], slot_labels: {}, equipped: {}, items: [],
  outfit_sets: [], max_slots: 0,
}

interface OutfitPreview {
  id: string
  name: string
  outfit: string
  pieces: Array<{ item_id: string; name: string; image: boolean; missing: boolean }>
  remove_slots: string[]
  /** The saved boot hem: "tucked" / "over" / null (= over). */
  boot_hem?: BootHemMode | null
  /** The hairstyle the set wears (D5): its item id, "" = the set leaves the hair as it is. */
  hairstyle?: string
}

/**
 * The saved outfit's hairstyle (plan 2026-11-12-unified-worn-pieces D5, Task 14): one select of the
 * character's hairstyles (GET /characters/{c}/hairstyles) plus "Hair stays as it is". The Save stores it and wears
 * nothing — Apply wears it.
 */
function OutfitHairstyleSelect({ character, value, dirty, saving, disabled, onChange, onSave, onDiscard }: {
  character: string
  value: string
  dirty: boolean
  saving: boolean
  disabled: boolean
  onChange: (hairstyle: string) => void
  onSave: () => void
  onDiscard: () => void
}) {
  const { t } = useI18n()
  const enc = encodeURIComponent(character)
  const [styles, setStyles] = useState<Array<{ id: string; name: string; mode: string }> | null>(null)
  useEffect(() => {
    let active = true
    apiGet<{ hairstyles?: Array<{ id: string; name: string; mode: string }> }>(`/characters/${enc}/hairstyles`)
      .then((d) => { if (active) setStyles(d.hairstyles || []) })
      .catch(() => { if (active) setStyles([]) })
    return () => { active = false }
  }, [enc])
  if (!styles || (!styles.length && !value)) return null
  const known = !value || styles.some((h) => h.id === value)
  return (
    <>
      <label className="ga-form-hint" style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {t('Hairstyle')}
        <select className="ga-input" value={value} disabled={disabled || saving} style={{ width: '100%' }}
          onChange={(e) => onChange(e.target.value)}>
          <option value="">{t('Hair stays as it is')}</option>
          {styles.map((h) => (
            <option key={h.id} value={h.id}>{hairstyleLabel(h, t)}</option>
          ))}
          {!known ? <option value={value}>{t('Missing hairstyle: {id}').replace('{id}', value)}</option> : null}
        </select>
      </label>
      <DetailToolbar inline dirty={dirty} saving={saving} saveDisabled={disabled} onSave={onSave} onDiscard={onDiscard} />
    </>
  )
}

/**
 * Boot hem — "Trousers: Over the boot (default) · Tucked in" (boots spec
 * § 8.3). Shown under the worn boot only when own-mesh trousers that are no
 * skirt are worn with it (`hem.applicable`); trousers in the body always stay
 * inside the boot. Saves on click; the served model re-assembles on the CPU.
 * A tucked pair whose leg is wider than the shaft is worn over it — the
 * warning chip says so.
 */
function BootHemControl({ character, hem, itemName, onSaved }: {
  character: string; hem: BootHemState; itemName: (id: string) => string; onSaved: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [mode, setMode] = useState<BootHemMode>(hem.mode)
  const [busy, setBusy] = useState(false)
  useEffect(() => { setMode(hem.mode) }, [hem.mode])
  const choose = async (next: BootHemMode) => {
    if (busy || next === mode) return
    setBusy(true)
    try {
      // "over" is the default: stored as null so the outfit follows the default.
      const d = await setOutfitOptions(character, next === 'over' ? null : next)
      setMode(d.applicable.mode)
      onSaved()
    } catch (error) {
      toast((error as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }
  const options: Array<[BootHemMode, string]> = [['over', t('Over the boot (default)')], ['tucked', t('Tucked in')]]
  return (
    <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, paddingLeft: 50 }}>
      <span style={{ fontSize: '0.75em', opacity: 0.7 }}>{t('Trousers:')}</span>
      <span role="group" aria-label={t('Trousers:')} style={{ display: 'inline-flex', gap: 4 }}>
        {options.map(([value, label]) => (
          <button key={value} type="button" aria-pressed={mode === value} disabled={busy}
            className={`ga-btn ga-btn-sm${mode === value ? ' ga-btn-primary' : ''}`}
            onClick={() => { void choose(value) }}>{label}</button>
        ))}
      </span>
      {(hem.fallback === 'too_wide' || hem.fallback === 'shaft_too_low') && mode === 'tucked' ? (
        <span role="status" style={{
          fontSize: '0.72em', padding: '1px 6px', borderRadius: 8,
          border: '1px solid var(--warning, #d29922)', color: 'var(--warning, #d29922)',
        }}>
          {(hem.fallback === 'shaft_too_low'
            ? t('{boot}: the shaft is too low to tuck {trousers} into — worn over it')
            : t('{trousers}: too wide to tuck into {boot} — worn over it'))
            .replace('{trousers}', itemName(hem.trousers_item || ''))
            .replace('{boot}', itemName(hem.boot_item || ''))}
        </span>
      ) : null}
    </div>
  )
}


/**
 * Outfit lock — "hands off this outfit".
 *
 * The server has honoured `outfit_intent.locked` all along (the decency
 * compliance skips with status "locked", the outfit-creation skill refuses),
 * but nothing in the React admin could set it. Backend:
 * GET/POST /characters/{name}/outfit-lock.
 */
function OutfitLockSwitch({ character }: { character: string }) {
  const { t } = useI18n()
  const [locked, setLocked] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!character) { setLocked(null); return }
    apiGet<{ locked?: boolean }>(`/characters/${encodeURIComponent(character)}/outfit-lock`)
      .then((d) => setLocked(!!d.locked))
      .catch(() => setLocked(false))
  }, [character])

  const toggle = useCallback(async () => {
    if (locked === null || busy || !character) return
    setBusy(true)
    try {
      const d = await apiPost<{ locked?: boolean }>(
        `/characters/${encodeURIComponent(character)}/outfit-lock`,
        { locked: !locked },
      )
      setLocked(!!d.locked)
    } catch {
      /* leave the state untouched on error */
    } finally {
      setBusy(false)
    }
  }, [character, locked, busy])

  if (locked === null) return null
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
        <input type="checkbox" checked={locked} disabled={busy}
          onChange={() => { void toggle() }} />
        <span>{t('Keep this outfit')}</span>
      </label>
      <span className="ga-form-hint" style={{ fontSize: '0.75em', opacity: 0.6 }}>
        {t('The character keeps this outfit: it does not change clothes on its own and the decency rule does not re-dress it.')}
      </span>
    </div>
  )
}

export function WardrobeTab({ character, onOpenFigure }: {
  character: string
  /** Opens the Figure tab — a worn own-mesh piece's chain details live there. */
  onOpenFigure?: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const enc = encodeURIComponent(character)
  const [data, setData] = useState<Belongings>(EMPTY)
  const [slotFilter, setSlotFilter] = useState('')
  // Outfit-type filter. The vocabulary comes from the server
  // (/inventory/outfit-types) — hardcoding it here would drift from the
  // constant the coherence rule and every save path use.
  const [typeFilter, setTypeFilter] = useState('')
  const [outfitTypes, setOutfitTypes] = useState<string[]>([])
  useEffect(() => {
    apiGet<{ outfit_types?: string[] }>('/inventory/outfit-types')
      .then((d) => setOutfitTypes(d.outfit_types || []))
      .catch(() => setOutfitTypes([]))
  }, [])
  const [busy, setBusy] = useState(false)
  const [selectedOutfitId, setSelectedOutfitId] = useState('')
  const [outfitPreview, setOutfitPreview] = useState<OutfitPreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState('')
  const [confirmOutfitDelete, setConfirmOutfitDelete] = useState(false)
  const { ask, dialog: confirmDialog } = useConfirm()
  const selectedOutfit = data.outfit_sets.find((o) => o.id === selectedOutfitId)
  /** What the saved outfit wears on the head, as edited; the outfit select asks before it is left. */
  const outfitHair = outfitPreview?.hairstyle || ''
  const hair = useRecordDraft({
    id: outfitPreview ? `${character}:${outfitPreview.id}` : '',
    stored: useMemo(() => ({ hairstyle: outfitHair }), [outfitHair]),
    save: async (changed) => {
      const id = outfitPreview?.id || ''
      await apiPost(`/inventory/characters/${enc}/outfit-sets/${encodeURIComponent(id)}/hairstyle`, changed)
      setOutfitPreview((p) => (p && p.id === id ? { ...p, ...changed } : p))
      return {}
    },
  })

  useEffect(() => {
    let active = true
    setOutfitPreview(null)
    setPreviewError('')
    setPreviewLoading(!!selectedOutfitId)
    if (selectedOutfitId) {
      apiGet<OutfitPreview>(`/inventory/characters/${enc}/outfit-sets/${encodeURIComponent(selectedOutfitId)}`)
        .then((preview) => { if (active) setOutfitPreview(preview) })
        .catch((error: Error) => { if (active) setPreviewError(error.message) })
        .finally(() => { if (active) setPreviewLoading(false) })
    }
    return () => { active = false }
  }, [enc, selectedOutfitId])
  // Granting items to the character: available item defs + the pick.
  const [allItems, setAllItems] = useState<Array<{ item_id: string; name: string; category?: string }>>([])
  const [pickId, setPickId] = useState('')
  const [pickQty, setPickQty] = useState(1)
  useEffect(() => {
    apiGet<{ items?: Array<{ item_id: string; name: string; category?: string; part?: boolean }> }>('/inventory/items')
      // design G: a part item (buckle / pendant / charm) is worn through its chain or belt, never carried
      .then((d) => setAllItems((d.items || []).filter((i) => !i.part)))
      .catch(() => setAllItems([]))
  }, [])
  const figRef = useRef<HTMLDivElement>(null)
  const [figH, setFigH] = useState(0)
  const avatarReady = data.avatar
  useEffect(() => {
    const el = figRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver((entries) => setFigH(entries[0].contentRect.height))
    ro.observe(el)
    setFigH(el.getBoundingClientRect().height)
    return () => ro.disconnect()
  }, [avatarReady])

  // Own-mesh pieces: row toggles + chips, one expanded chain panel.
  const { data: garments, reload: reloadGarments, setStatus: setGarmentStatus } = useWardrobeGarments(character)
  // The worn outfit as the render keys see it: equipped pieces + the pieces worn open
  // (`garments.piece_state` is the effective map — a piece whose "Can be worn open" was
  // unticked drops out of it, so that change re-keys the preview back to closed too).
  const outfitKey = JSON.stringify([data.equipped, garments?.piece_state || {}])
  const [openGarment, setOpenGarment] = useState('')
  /** The rows' edited item settings. */
  const rows = useUnsavedScope()
  const editedRows = useRef<Record<string, boolean>>({})
  const closeGarment = useCallback(() => setOpenGarment(''), [])
  // Rows whose mode was changed here: item id -> a counter the wearers line reloads on.
  const [modeChanged, setModeChanged] = useState<Record<string, number>>({})
  const load = useCallback(async () => {
    if (!character) { setData(EMPTY); return }
    try { setData(await apiGet<Belongings>(`/characters/${enc}/belongings`)) } catch { /* ignore */ }
    void reloadGarments()
  }, [character, enc, reloadGarments])
  useEffect(() => { load() }, [load])

  const act = useCallback(async (url: string, body: Record<string, unknown>) => {
    if (busy) return
    setBusy(true)
    try {
      await apiPost(url, { user_id: '', ...body })
      await load()
    } catch (error) {
      // A refusal says why instead of failing silently.
      toast((error as Error).message, 'error')
    } finally { setBusy(false) }
  }, [busy, load, toast])

  // Give an item to the character (POST /inventory/characters/{c}).
  const grant = useCallback(async () => {
    if (!pickId || busy) return
    await act(`/inventory/characters/${enc}`, { item_id: pickId, quantity: pickQty })
    setPickId('')
    setPickQty(1)
  }, [pickId, pickQty, busy, act, enc])

  // Remove the item from the inventory entirely.
  const removeItem = useCallback(async (itemId: string) => {
    if (busy) return
    setBusy(true)
    try {
      await apiDelete(`/inventory/characters/${enc}/${encodeURIComponent(itemId)}`)
      await load()
    } catch (error) {
      toast((error as Error).message, 'error')
    } finally { setBusy(false) }
  }, [busy, enc, load, toast])

  const applyOutfit = async () => {
    if (busy || !selectedOutfit || outfitPreview?.id !== selectedOutfit.id) return
    setBusy(true)
    try {
      await apiPost(`/inventory/characters/${enc}/apply-outfit-set`, { outfit_id: selectedOutfit.id })
      await load()
    } catch (error) {
      toast((error as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const deleteOutfit = async () => {
    if (busy || !selectedOutfit) return
    setConfirmOutfitDelete(false)
    setBusy(true)
    try {
      await apiDelete(`/inventory/characters/${enc}/outfit-sets/${encodeURIComponent(selectedOutfit.id)}`)
      setSelectedOutfitId('')
      setOutfitPreview(null)
      await load()
      toast(t('Saved outfit deleted'), 'success')
    } catch (error) {
      toast((error as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  // The wardrobe shows ONLY outfit pieces (no consumables, spells or other
  // items). Both filters combine with AND; an UNTAGGED piece passes every
  // type filter — the same wildcard rule the coherence check uses, so a
  // deliberately neutral belt or necklace stays visible in every style.
  const filtered = useMemo(() => {
    let list = data.items.filter((it) => it.is_outfit)
    if (slotFilter) list = list.filter((it) => it.slots.includes(slotFilter))
    if (typeFilter) {
      list = list.filter((it) => !(it.outfit_types || []).length
        || it.outfit_types.includes(typeFilter))
    }
    // Worn pieces first, in body-slot order (head to feet); the rest keeps
    // the server's order (Array.prototype.sort is stable).
    const rank = (it: Item) => {
      const idx = it.slots.map((s) => data.slot_order.indexOf(s)).filter((i) => i >= 0)
      return idx.length ? Math.min(...idx) : data.slot_order.length
    }
    return [...list].sort((a, b) => {
      if (a.equipped !== b.equipped) return a.equipped ? -1 : 1
      return a.equipped ? rank(a) - rank(b) : 0
    })
  }, [data.items, data.slot_order, slotFilter, typeFilter])

  const slotOptions = useMemo(() => {
    const s = new Set<string>()
    data.items.forEach((it) => { if (it.is_outfit) it.slots.forEach((x) => s.add(x)) })
    return data.slot_order.filter((x) => s.has(x))
  }, [data.items, data.slot_order])

  if (!character) {
    return <div className="ga-form"><div className="ga-placeholder">{t('No character selected')}</div></div>
  }

  const markerSize = Math.round(Math.max(22, Math.min(80, figH * 0.11)))
  // Anchor positions: species package (slot_anchors) wins, core map is the default.
  const anchorOf = (s: string): [number, number] | undefined =>
    data.slot_anchors?.[s] || SLOT_ANCHOR[s]
  const figureSlots = data.slot_order.filter((s) => anchorOf(s))
  const itemName = (id: string) => data.items.find((it) => it.item_id === id)?.name || id
  const anyOwnMesh = !!garments && Object.keys(garments.items).length > 0

  return (
    <div style={{ display: 'flex', gap: 12, height: '100%', minHeight: 0, fontSize: '0.9em' }}>
      {/* ── Left: grant items + slot filter + outfit list ── */}
      <div style={{ flex: '1.5 1 0', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
        <OutfitLockSwitch character={character} />
        {/* Give an item to the character */}
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          <select className="ga-input" style={{ flex: 1, minWidth: 0, padding: '3px 8px', fontSize: '0.85em' }}
            value={pickId} disabled={busy} onChange={(e) => setPickId(e.target.value)}>
            <option value="">{t('Add item to character…')}</option>
            {allItems.map((it) => (
              <option key={it.item_id} value={it.item_id}>{it.name}{it.category ? ` · ${it.category}` : ''}</option>
            ))}
          </select>
          <input className="ga-input" type="number" min={1} max={99} value={pickQty} disabled={busy}
            style={{ width: 56, padding: '3px 6px', fontSize: '0.85em' }}
            onChange={(e) => setPickQty(Math.max(1, Number(e.target.value) || 1))} />
          <button className="ga-btn ga-btn-sm" disabled={!pickId || busy} onClick={grant}>+ {t('Add')}</button>
        </div>
        <FilterChipRow
          allLabel={t('All slots')}
          value={slotFilter}
          onChange={(slot) => rows.guard(() => setSlotFilter(slot))}
          options={slotOptions.map((s) => ({ value: s, label: t(data.slot_labels[s] || s) }))}
        />
        <FilterChipRow
          allLabel={t('All types')}
          value={typeFilter}
          onChange={(type) => rows.guard(() => setTypeFilter(type))}
          options={outfitTypes.map((ot) => ({ value: ot, label: t(ot) }))}
          title={t('Filter by outfit type. Pieces without a type are shown in every filter — they go with everything.')}
        />
        {garments && !garments.pipeline && anyOwnMesh ? (
          <div className="ga-form-hint" style={{ fontSize: '0.8em' }}>
            {t('Own meshes are for humanoid characters')}
          </div>
        ) : null}
        {garments?.overlaps.map((o) => (
          <div key={o.items.join('|')} role="alert" style={{ fontSize: '0.8em', color: 'var(--warning, #d29922)' }}>
            {t('{items} cover each other on {slots} — layered in slot order, {inner} innermost.')
              .replace('{items}', o.items.map(itemName).join(', '))
              .replace('{slots}', o.slots.map((s) => t(data.slot_labels[s] || s)).join(', '))
              .replace('{inner}', itemName(o.items[0]))}
          </div>
        ))}
        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 3 }}>
          {filtered.length === 0 && <div className="ga-placeholder">{t('No outfit pieces')}</div>}
          <UnsavedScopeProvider scope={rows.scope}>
          {filtered.map((it) => {
            const sub = it.description || it.slots.map((s) => data.slot_labels[s] || s).join(', ')
            const rarityColor = RARITY_COLOR[it.rarity] || RARITY_COLOR.common
            const garmentStatus = garments?.items[it.item_id]
            const open = openGarment === it.item_id && !!garmentStatus
            return (
              <div key={it.item_id} style={{
                display: 'flex', flexDirection: 'column', gap: 4, padding: '6px 8px',
                borderRadius: 6, borderLeft: `3px solid ${rarityColor}`,
                background: it.equipped ? 'rgba(120,170,255,0.14)' : 'rgba(255,255,255,0.04)',
              }}>
              <div title={it.rarity || 'common'} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <ItemIcon itemId={it.item_id} hasImage={it.image} emoji="👕" size={40} />
                <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {it.name}{it.quantity > 1 ? <span style={{ opacity: 0.6 }}> ×{it.quantity}</span> : null}
                  </span>
                  {sub && (
                    <span style={{ fontSize: '0.72em', opacity: 0.5,
                      overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{sub}</span>
                  )}
                </div>
                {/* Why this piece is in the filter — muted badges, the first
                    two are enough when space is tight. */}
                {(it.outfit_types || []).length ? (
                  <span style={{ display: 'flex', gap: 3, flex: '0 0 auto' }}>
                    {it.outfit_types.slice(0, 2).map((ot) => (
                      <span key={ot} style={{
                        fontSize: '0.66em', opacity: 0.55, padding: '1px 5px',
                        borderRadius: 8, border: '1px solid rgba(255,255,255,0.18)',
                      }}>{t(ot)}</span>
                    ))}
                  </span>
                ) : null}
                {it.equipped
                  ? <span style={{ fontSize: '0.72em', opacity: 0.6 }}>{t('worn')}</span>
                  : <button disabled={busy} style={btn()} onClick={() => act(`/inventory/characters/${enc}/equip`, { item_id: it.item_id })}>{t('Wear')}</button>}
                <button disabled={busy} title={t('Remove from inventory')} style={{ ...btn(), borderColor: 'rgba(224,86,86,0.4)' }}
                  onClick={() => ask({ title: t('Remove from inventory'), confirmLabel: t('Remove'), run: () => removeItem(it.item_id),
                    message: t('“{name}” leaves the inventory of {character}. The item itself stays in the item library.')
                      .replace('{name}', it.name).replace('{character}', character)
                      + (editedRows.current[it.item_id] ? ` ${t('Its unsaved settings here are lost.')}` : '') })}>✕</button>
              </div>
              {garments ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, paddingLeft: 50, minWidth: 0,
                  flexWrap: 'wrap' }}>
                  <PieceItemSettings itemId={it.item_id} pipeline={garments.pipeline} disabled={busy} slots={it.slots}
                    mode={garments.modes?.[it.item_id] || meshModeOf('', it.slots)}
                    material={garments.pipeline && isOwnMeshMode(garments.modes?.[it.item_id])
                      ? garments.materials?.[it.item_id] : null}
                    closable={!!garments.closable?.[it.item_id]} namesState={!!garments.names_state?.[it.item_id]}
                    onDirty={(edited) => { editedRows.current[it.item_id] = edited }}
                    onSaved={(modeSaved) => {
                      if (modeSaved) setModeChanged((prev) => ({ ...prev, [it.item_id]: (prev[it.item_id] || 0) + 1 }))
                      void load()
                    }} />
                  {it.equipped && garments.closable?.[it.item_id] && !closableDisabled(it.slots) ? (
                    <PieceStateToggle character={character} itemId={it.item_id} disabled={busy}
                      state={garments.piece_state?.[it.item_id] === 'open' ? 'open' : 'closed'}
                      autoBuild={!!garments.auto_build}
                      onChanged={() => { void reloadGarments(); void load() }} />
                  ) : null}
                  {garmentStatus ? <PieceStatusChip status={garmentStatus} name={it.name} /> : null}
                  {garments.pipeline && garments.modes?.[it.item_id] === 'template' ? (
                    // A168: the template piece's drape state and its parameter dialog, here like in the Figure tab.
                    <TemplatePieceControls character={character} itemId={it.item_id}
                      version={modeChanged[it.item_id] || 0} />
                  ) : null}
                  {garments.pipeline && garments.modes?.[it.item_id] === 'accessory' ? (
                    // A216: the accessory's build state and its settings dialog (kind, drop, metal beside a 3D view).
                    <AccessoryPieceControls character={character} itemId={it.item_id}
                      version={modeChanged[it.item_id] || 0} />
                  ) : null}
                  {garmentStatus && !(it.equipped && garments.pipeline) ? (
                    <button style={{ ...btn(), marginLeft: 'auto' }} aria-haspopup="dialog"
                      onClick={() => setOpenGarment(it.item_id)}>
                      {t('Mesh steps')}
                    </button>
                  ) : garmentStatus && onOpenFigure ? (
                    // A WORN own-mesh piece's chain lives in the Figure tab (its one entry, Task 10).
                    <button style={{ ...btn(), marginLeft: 'auto' }} onClick={onOpenFigure}
                      title={t('A worn piece’s mesh steps are in the Figure tab')}>
                      ↗ {t('Figure')}
                    </button>
                  ) : null}
                </div>
              ) : null}
              {modeChanged[it.item_id] ? (
                <div style={{ paddingLeft: 50 }}>
                  <WearersLine itemId={it.item_id} version={modeChanged[it.item_id]} />
                </div>
              ) : null}
              {it.equipped && garments?.hem?.applicable && garments.hem.boot_item === it.item_id ? (
                <BootHemControl character={character} hem={garments.hem} itemName={itemName}
                  onSaved={() => { void reloadGarments() }} />
              ) : null}
              {open ? (
                <GarmentPieceDialog character={character} itemId={it.item_id} name={it.name}
                  onStatus={setGarmentStatus} onClose={closeGarment} />
              ) : null}
              </div>
            )
          })}
          </UnsavedScopeProvider>
        </div>
        {data.outfit_sets.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <label className="ga-form-hint" htmlFor="wardrobe-saved-outfit">{t('Saved outfits')}</label>
            <select id="wardrobe-saved-outfit" className="ga-input" value={selectedOutfitId}
              disabled={busy} style={{ width: '100%' }}
              onChange={(e) => {
                const next = e.target.value
                hair.guard(() => { setSelectedOutfitId(next); setConfirmOutfitDelete(false) })
              }}>
              <option value="">{t('Select an outfit…')}</option>
              {data.outfit_sets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            {selectedOutfit && (
              <>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button className="ga-btn ga-btn-sm ga-btn-primary"
                    disabled={busy || previewLoading || hair.dirty || outfitPreview?.id !== selectedOutfit.id}
                    title={hair.dirty ? t('Save or discard your edits first') : undefined}
                    onClick={() => { void applyOutfit() }}>{t('Apply')}</button>
                  <button className="ga-btn ga-btn-sm ga-btn-danger" disabled={busy}
                    onClick={() => setConfirmOutfitDelete(true)}>{t('Delete')}</button>
                </div>
                <span className="ga-form-hint">
                  {t('Preview only. Clothes change when you click Apply.')}
                </span>
                {previewLoading && <span className="ga-form-hint">{t('Loading…')}</span>}
                {previewError && <span role="alert">{previewError}</span>}
                {outfitPreview?.id === selectedOutfit.id && (
                  <div style={{ maxHeight: 160, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
                    {outfitPreview.pieces.map((piece) => (
                      <div key={piece.item_id} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <ItemIcon itemId={piece.item_id} hasImage={piece.image} emoji="👕" size={24} />
                        <span>{piece.missing
                          ? t('Missing piece: {id}').replace('{id}', piece.item_id)
                          : piece.name || piece.item_id}</span>
                      </div>
                    ))}
                    {outfitPreview.outfit && <span className="ga-form-hint">{outfitPreview.outfit}</span>}
                    <OutfitHairstyleSelect character={character} value={hair.draft.hairstyle} disabled={busy}
                      dirty={hair.dirty} saving={hair.saving} onChange={(hairstyle) => hair.set({ hairstyle })}
                      onSave={() => { void hair.save() }} onDiscard={hair.discard} />
                    {outfitPreview.boot_hem === 'tucked' && (
                      <span className="ga-form-hint">{t('Trousers tucked into the boots')}</span>
                    )}
                    {outfitPreview.remove_slots.length > 0 && (
                      <span className="ga-form-hint">
                        {t('Clears slots: {slots}').replace('{slots}', outfitPreview.remove_slots
                          .map((slot) => t(data.slot_labels[slot] || slot)).join(', '))}
                      </span>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {/* ── Middle: figure + outfit markers (paper doll) ── */}
      <div style={{ flex: '0 0 auto', maxWidth: '32%', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 4, minHeight: 0, overflow: 'hidden' }}>
        <div style={{ flex: 1, minHeight: 0, display: 'flex', justifyContent: 'center', alignItems: 'center', overflow: 'hidden' }}>
          <div ref={figRef} style={{ position: 'relative', height: '100%', display: 'inline-flex' }}>
            <img src={data.silhouette_url || '/static/game_admin/silhouette.svg'} alt={data.avatar}
              style={{ height: '100%', width: 'auto', display: 'block', opacity: 0.45 }} />
            {figureSlots.map((slot) => {
              const a = anchorOf(slot)!
              const eq = data.equipped[slot]
              const common = {
                position: 'absolute' as const, left: `${a[0]}%`, top: `${a[1]}%`,
                transform: 'translate(-50%,-50%)', width: markerSize, height: markerSize,
                borderRadius: 5, boxSizing: 'border-box' as const,
              }
              if (eq) {
                return (
                  <button key={slot} title={`${eq.name} — ${t('take off')}`}
                    onClick={() => act(`/inventory/characters/${enc}/unequip`, { slot })}
                    style={{
                      ...common, padding: 0, cursor: 'pointer', overflow: 'hidden',
                      border: '2px solid var(--accent,#6aa9ff)',
                      boxShadow: '0 0 0 2px rgba(0,0,0,0.5), 0 1px 4px rgba(0,0,0,0.6)',
                      background: 'rgba(20,25,35,0.85)',
                    }}>
                    <ItemIcon itemId={eq.item_id} hasImage={eq.image} emoji="👕" size={markerSize} />
                  </button>
                )
              }
              return (
                <div key={slot} title={`${t(data.slot_labels[slot] || slot)} (${t('empty')})`}
                  style={{ ...common, border: '2px dashed rgba(255,255,255,0.4)', background: 'rgba(0,0,0,0.25)' }} />
              )
            })}
          </div>
        </div>
        <div style={{ opacity: 0.5, fontSize: '0.72em', textAlign: 'center' }}>
          {data.items.filter((it) => it.is_outfit).length} {t('outfit pieces')}
        </div>
        {/* Appearance preview under the paper doll: the full-body render
            depends on the worn outfit, so it lives with the wardrobe. */}
      </div>

      {/* ── Right: default-pose preview of the current outfit on top (the
          T-pose input lives on the 3D tab), effective prompts below. The
          refreshKey follows the worn outfit — the equipped pieces AND the
          pieces worn open (an open piece has its own outfit signature and
          prompt text) — so the preview tracks the outfit as it is edited here. ── */}
      <div style={{ flex: '1 1 0', minWidth: 220, display: 'flex', flexDirection: 'column',
                    gap: 10, minHeight: 0, overflow: 'auto' }}>
        <FieldModelRefs character={character} kinds={['pose']} refreshKey={outfitKey} />
        <div style={{ borderTop: '1px solid rgba(255,255,255,0.12)', paddingTop: 8 }}>
          <PromptPreview character={character} refreshKey={outfitKey} />
        </div>
      </div>
      <ConfirmDialog
        open={!!selectedOutfit && confirmOutfitDelete}
        title={t('Delete saved outfit')}
        message={t('Delete saved outfit “{name}”? Its clothing pieces and currently worn clothes are kept.')
          .replace('{name}', selectedOutfit?.name || '')}
        confirmLabel={t('Delete')}
        danger
        onConfirm={() => { void deleteOutfit() }}
        onClose={() => setConfirmOutfitDelete(false)}
      />
      {confirmDialog}
      {hair.dialog}
      {rows.dialog}
    </div>
  )
}

function btn(): CSSProperties {
  return {
    fontSize: '0.72em', padding: '2px 8px', borderRadius: 6, cursor: 'pointer',
    border: '1px solid rgba(255,255,255,0.25)', background: 'rgba(255,255,255,0.06)', color: 'inherit',
  }
}
