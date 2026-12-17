/**
 * BelongingsPanel — inventory and outfit as a classic RPG paper doll (B tier 1).
 * Left: filterable items by category and outfit slot.
 * Right: the avatar with slots from head to feet; click worn icons to remove.
 * Equip, use and switch sets from the list.
 * Source: GET /play/belongings; setters: /play/{equip,unequip,use-item},
 * /play/self/outfit.
 *
 * A click on an item row opens the detail modal (GET /play/item/{id}) with the
 * targeted actions: Give, Drop and Cast. Their targets are ALWAYS the
 * characters present in the room (GET /play/others) — the server gate accepts
 * exactly those names.
 *
 * Below the list, "Lying here" shows what the SAME payload reports as
 * items_here — the visible items on the floor of the avatar's room — with the
 * counterpart of Drop: POST /play/pickup. The server derives location and room
 * from the avatar, so the row sends nothing but the item id.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from './I18nProvider'
import { apiGet, apiPost } from './api'
import { usePoll } from './usePolling'
import { SYNC_ENDPOINTS } from './syncEndpoints'
import { EmptyState } from './EmptyState'
import { useToast } from './Toast'
import { useEnlarge } from './ZoomButton'
import { thumbUrl, thumbWidth } from './thumbs'
import { ReadingModal } from './ReadingModal'

/** Item picture in the detail modal — 110 CSS px; the magnifier opens the
 *  ORIGINAL file. */
const DETAIL_W = thumbWidth(110)

// Anchors (x%, y%) in image coordinates: silhouette.svg is 896×1216.
// The figure is centred; worn item icons are projected onto it.
// Only the figure and icons are drawn, without coloured slot areas.
const SLOT_ANCHOR: Record<string, [number, number]> = {
  head: [50, 6], neck: [50, 19], outer: [33, 40], top: [50, 33],
  underwear_top: [66, 33], bottom: [50, 55], underwear_bottom: [66, 55],
  legs: [50, 73], feet: [50, 92], hands: [10, 54], face: [50, 11],
}

/** Centred item icon; missing or broken images fall back to the category emoji. */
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
  outfit_types: string[]; is_spell: boolean; cast_blocked?: string; incantation: string
  image: boolean; rarity: string
}

// Rarity → border colour: subtle common, blue rare, gold unique.
const RARITY_COLOR: Record<string, string> = {
  common: 'rgba(255,255,255,0.18)', rare: '#5b9cff', unique: '#e0a106',
}
interface Equipped { item_id: string; name: string; image: boolean }
/** An item lying in the avatar's room (server: /play/belongings -> items_here).
 *  Hidden placements appear only after the avatar has discovered them. */
interface RoomItem {
  item_id: string; name: string; description: string; quantity: number; image: boolean
  discovered?: boolean
  readable?: boolean
  portable?: boolean
}
interface Belongings {
  avatar: string; slot_order: string[]; slot_labels: Record<string, string>
  silhouette_url?: string
  slot_anchors?: Record<string, [number, number]>
  equipped: Record<string, Equipped>; items: Item[]
  /** Absent when the payload comes from the Game-Admin wardrobe tab, which
   *  shows a character and not a room. */
  items_here?: RoomItem[]
  outfit_sets: Array<{ id: string; name: string }>; max_slots: number
}

const EMPTY: Belongings = {
  avatar: '', slot_order: [], slot_labels: {}, equipped: {}, items: [],
  items_here: [], outfit_sets: [], max_slots: 0,
}

type Cat = 'all' | 'outfit' | 'consumable' | 'spell' | 'other'

function catOf(it: Item): Cat {
  if (it.is_spell) return 'spell'
  if (it.is_outfit) return 'outfit'
  if (it.consumable) return 'consumable'
  return 'other'
}
const CAT_EMOJI: Record<Cat, string> = { all: '🎒', outfit: '👕', consumable: '🧪', spell: '✨', other: '📦' }

interface ItemDetail {
  item_id: string; name: string; description: string; category: string
  rarity: string; quantity: number; equipped: boolean; consumable: boolean
  transferable: boolean; is_outfit: boolean; slots: string[]
  outfit_types: string[]; covers: string[]; is_spell: boolean; cast_blocked?: string; incantation: string
  effects: Record<string, unknown>; image_url: string
}

/**
 * Item detail + the targeted actions (Give / Drop / Cast).
 *
 * Portal-rendered to document.body: the panel lives inside a host panel that
 * may transform or clip, where a position:fixed modal would be clipped.
 */
function ItemDetailModal({ itemId, slotLabels, onClose, onChanged }: {
  itemId: string
  slotLabels: Record<string, string>
  onClose: () => void
  /** Reload the belongings; `closePanel` also closes the whole inventory
   *  (what the old self-cast button did — the spell plays out in the scene). */
  onChanged: (closePanel?: boolean) => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const enlarge = useEnlarge()
  const [item, setItem] = useState<ItemDetail | null>(null)
  const [present, setPresent] = useState<string[]>([])
  const [recipient, setRecipient] = useState('')
  // '' = the avatar itself, the default of every cast (the old button's only
  // option); any other value is a character present in the room.
  const [castTarget, setCastTarget] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let alive = true
    apiGet<ItemDetail>(`/play/item/${encodeURIComponent(itemId)}`)
      .then((d) => { if (alive) setItem(d) })
      .catch((e) => { if (alive) { toast((e as Error).message, 'error'); onClose() } })
    apiGet<{ characters?: Array<{ name: string }> }>('/play/others')
      .then((d) => {
        if (!alive) return
        const names = (d.characters || []).map((c) => c.name).filter(Boolean)
        setPresent(names)
        setRecipient(names[0] || '')
      })
      .catch(() => { if (alive) setPresent([]) })
    return () => { alive = false }
  }, [itemId]) // eslint-disable-line react-hooks/exhaustive-deps

  const run = async (url: string, body: Record<string, unknown>,
                     okMsg: string, closePanel = false) => {
    if (busy) return
    setBusy(true)
    try {
      const result = await apiPost<{ success?: boolean; hint?: string }>(url, body)
      const castFailed = url === '/play/cast' && result.success === false
      toast(castFailed ? result.hint || okMsg : okMsg, castFailed ? 'info' : 'success')
      onChanged(closePanel && !castFailed)
      onClose()
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally {
      setBusy(false)
    }
  }

  const effects = Object.entries(item?.effects || {})
  const canGive = !!item && item.transferable && !item.equipped && present.length > 0
  const giveHint = !item ? ''
    : !item.transferable ? t('This item cannot be handed over.')
      : item.equipped ? t('You are wearing this — take it off first.')
        : present.length === 0 ? t('Nobody else is here.') : ''

  return createPortal(
    <div className="ga-modal-backdrop" onMouseDown={onClose}>
      <div className="ga-modal" style={{ maxWidth: 520 }} onMouseDown={(e) => e.stopPropagation()}>
        <div className="ga-modal-header">
          <span>{item ? item.name : t('Loading…')}</span>
          <button className="ga-modal-close" onClick={onClose}>×</button>
        </div>
        {item && (
          <div className="ga-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', gap: 12 }}>
              {item.image_url && (
                <img src={thumbUrl(item.image_url, DETAIL_W)} alt="" {...enlarge({ src: item.image_url, alt: item.name }, {
                  width: 110, height: 110, objectFit: 'cover', borderRadius: 8,
                  flex: '0 0 auto', background: 'rgba(255,255,255,0.06)',
                })} />
              )}
              <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 3, fontSize: '0.86em' }}>
                <Fact label={t('Category')} value={item.category} />
                <Fact label={t('Rarity')} value={item.rarity} />
                <Fact label={t('Quantity')} value={String(item.quantity)} />
                <Fact label={t('Slots')}
                  value={(item.slots || []).map((s) => t(slotLabels[s] || s)).join(', ')} />
                <Fact label={t('Incantation')} value={item.incantation} />
              </div>
            </div>

            {item.description && (
              <div style={{ lineHeight: 1.4, fontSize: '0.9em' }}>{item.description}</div>
            )}

            {effects.length > 0 && (
              <div>
                <div style={{ fontSize: '0.74em', opacity: 0.55, letterSpacing: 0.4 }}>{t('Effects')}</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 3 }}>
                  {effects.map(([k, v]) => (
                    <span key={k} style={{
                      fontSize: '0.76em', border: '1px solid rgba(255,255,255,0.2)',
                      borderRadius: 9, padding: '1px 8px',
                    }}>{k.replace(/_/g, ' ')}: {String(v)}</span>
                  ))}
                </div>
              </div>
            )}

            {/* ── Actions ───────────────────────────────────────────── */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8,
                          borderTop: '1px solid rgba(255,255,255,0.12)', paddingTop: 10 }}>
              {item.is_spell && (
                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <span style={{ flex: '0 0 auto', fontSize: '0.8em', opacity: 0.7 }}>{t('Cast on')}</span>
                  <select className="ga-input" style={{ flex: 1, minWidth: 0 }} value={castTarget}
                    onChange={(e) => setCastTarget(e.target.value)}>
                    <option value="">{t('Yourself')}</option>
                    {present.map((n) => <option key={n} value={n}>{n}</option>)}
                  </select>
                  <button className="ga-btn" disabled={busy || !!item.cast_blocked}
                    title={item.cast_blocked || undefined}
                    style={item.cast_blocked ? { opacity: 0.4, cursor: 'not-allowed' } : undefined}
                    onClick={() => run('/play/cast', { item_id: item.item_id, target: castTarget },
                      t('Spell cast'), true)}>{t('Cast')}</button>
                </div>
              )}
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <span style={{ flex: '0 0 auto', fontSize: '0.8em', opacity: 0.7 }}>{t('Give to')}</span>
                <select className="ga-input" style={{ flex: 1, minWidth: 0 }} value={recipient}
                  disabled={!canGive} onChange={(e) => setRecipient(e.target.value)}>
                  {present.length === 0 && <option value="">{t('-- none --')}</option>}
                  {present.map((n) => <option key={n} value={n}>{n}</option>)}
                </select>
                <button className="ga-btn" disabled={busy || !canGive}
                  onClick={() => run('/play/give', { item_id: item.item_id, target: recipient },
                    t('Handed over'))}>{t('Give')}</button>
              </div>
              {giveHint && <div style={{ fontSize: '0.76em', opacity: 0.55 }}>{giveHint}</div>}
              <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                <button className="ga-btn" disabled={busy}
                  onClick={() => run('/play/drop', { item_id: item.item_id }, t('Put down'))}>
                  {t('Drop')}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>,
    document.body,
  )
}

/** One label/value line of the detail head — renders nothing without a value. */
function Fact({ label, value }: { label: string; value: string }) {
  if (!value) return null
  return (
    <div style={{ display: 'flex', gap: 8, minWidth: 0 }}>
      <span style={{ flex: '0 0 auto', opacity: 0.55 }}>{label}</span>
      <span style={{ flex: 1, minWidth: 0, textAlign: 'right', overflow: 'hidden',
                     textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{value}</span>
    </div>
  )
}

export function BelongingsPanel({ onClose }: { onClose?: () => void } = {}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [data, setData] = useState<Belongings>(EMPTY)
  // Item whose detail modal is open ('' = none).
  const [detailId, setDetailId] = useState('')
  const [readingId, setReadingId] = useState('')
  const [cat, setCat] = useState<Cat>('all')
  const [slotFilter, setSlotFilter] = useState('')
  // Outfit-type filter, next to the slot filter. The vocabulary comes from
  // the server so it cannot drift from the constant behind the coherence
  // rule; loaded once, it never changes at runtime.
  const [typeFilter, setTypeFilter] = useState('')
  const [outfitTypes, setOutfitTypes] = useState<string[]>([])
  useEffect(() => {
    apiGet<{ outfit_types?: string[] }>('/inventory/outfit-types')
      .then((d) => setOutfitTypes(d.outfit_types || []))
      .catch(() => setOutfitTypes([]))
  }, [])
  const [busy, setBusy] = useState(false)
  // Measure figure height so slot markers scale with it.
  const figRef = useRef<HTMLDivElement>(null)
  const [figH, setFigH] = useState(0)
  // Depend on avatar: the figure and figRef only exist after the avatar loads.
  // Otherwise the observer would attach before the element exists, leaving
  // figH at zero and the markers too small to scale.
  const avatarReady = data.avatar
  useEffect(() => {
    const el = figRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver((entries) => setFigH(entries[0].contentRect.height))
    ro.observe(el)
    setFigH(el.getBoundingClientRect().height)
    return () => ro.disconnect()
  }, [avatarReady])

  const { data: polled, refresh } = usePoll<Belongings>(
    'play-belongings', () => apiGet<Belongings>('/play/belongings'), SYNC_ENDPOINTS.belongings)
  useEffect(() => { if (polled) setData(polled) }, [polled])

  const act = useCallback(async (url: string, body: Record<string, unknown>, closeAfter = false) => {
    if (busy) return
    setBusy(true)
    try {
      const res = await apiPost<{ message?: string } | null>(url, body)
      if (typeof res?.message === 'string' && res.message.length > 0) {
        toast(res.message, 'success')
      }
      await refresh()
      if (closeAfter) onClose?.()  // e.g. close inventory after self-cast (like the old UI)
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally { setBusy(false) }
  }, [busy, refresh, onClose, toast])

  const filtered = useMemo(() => {
    let list = data.items
    if (cat !== 'all') list = list.filter((it) => catOf(it) === cat)
    if (cat === 'outfit' && slotFilter) list = list.filter((it) => it.slots.includes(slotFilter))
    // An UNTAGGED piece passes every type filter — the same wildcard rule the
    // coherence check uses, so a neutral belt does not disappear from all of
    // them at once.
    if (cat === 'outfit' && typeFilter) {
      list = list.filter((it) => !(it.outfit_types || []).length
        || it.outfit_types.includes(typeFilter))
    }
    return list
  }, [data.items, cat, slotFilter, typeFilter])

  // Derive slot filter options from the available outfit pieces
  const slotOptions = useMemo(() => {
    const s = new Set<string>()
    data.items.forEach((it) => { if (it.is_outfit) it.slots.forEach((x) => s.add(x)) })
    return data.slot_order.filter((x) => s.has(x))
  }, [data.items, data.slot_order])

  if (!data.avatar) {
    return <EmptyState icon="inventory" title={t('No active avatar')} />
  }

  const cats: Cat[] = ['all', 'outfit', 'consumable', 'spell', 'other']
  // Clamp marker size as it scales with figure height.
  const markerSize = Math.round(Math.max(22, Math.min(80, figH * 0.11)))
  // Draw all anchored slots in display order, empty or occupied.
  // Anchor positions: species package (slot_anchors) wins, core map is the default.
  const anchorOf = (s: string): [number, number] | undefined =>
    data.slot_anchors?.[s] || SLOT_ANCHOR[s]
  const figureSlots = data.slot_order.filter((s) => anchorOf(s))

  return (
    <div style={{ display: 'flex', gap: 10, height: '100%', minHeight: 0, fontSize: '0.88em' }}>
      {/* ── Left: filters and list ──────────────────────────────── */}
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
          {cats.map((c) => (
            <button key={c} onClick={() => {
              setCat(c)
              if (c !== 'outfit') { setSlotFilter(''); setTypeFilter('') }
            }}
              style={chip(cat === c)}>
              {CAT_EMOJI[c]} {t(c === 'all' ? 'All' : c === 'outfit' ? 'Outfit' : c === 'consumable' ? 'Consumable' : c === 'spell' ? 'Spell' : 'Other')}
            </button>
          ))}
        </div>
        {/* The saved outfits, one click each — they used to be a select at the
            very bottom under the item list, where nobody found them. */}
        {data.outfit_sets.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center' }}>
            <span style={{ opacity: 0.6, fontSize: '0.78em' }}>{t('Outfits')}:</span>
            {data.outfit_sets.map((o) => (
              <button key={o.id} disabled={busy} style={chip(false)} title={t('Wear this outfit')}
                onClick={() => act('/play/self/outfit', { outfit_id: o.id })}>
                👗 {o.name}
              </button>
            ))}
          </div>
        )}
        {cat === 'outfit' && slotOptions.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            <button onClick={() => setSlotFilter('')} style={chip(!slotFilter, true)}>{t('All slots')}</button>
            {slotOptions.map((s) => (
              <button key={s} onClick={() => setSlotFilter(s)} style={chip(slotFilter === s, true)}>
                {t(data.slot_labels[s] || s)}
              </button>
            ))}
          </div>
        )}
        {cat === 'outfit' && outfitTypes.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}
            title={t('Filter by outfit type. Pieces without a type are shown in every filter — they go with everything.')}>
            <button onClick={() => setTypeFilter('')} style={chip(!typeFilter, true)}>{t('All types')}</button>
            {outfitTypes.map((ot) => (
              <button key={ot} onClick={() => setTypeFilter(ot)} style={chip(typeFilter === ot, true)}>
                {t(ot)}
              </button>
            ))}
          </div>
        )}
        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 3 }}>
          {filtered.length === 0 && <EmptyState small icon="inventory" title={t('Nothing here')} />}
          {filtered.map((it) => {
            // Second row: prefer description, otherwise slot/spell/category.
            const fallback = it.is_spell
              ? (it.incantation ? `„${it.incantation}"` : t('Spell'))
              : it.is_outfit
                ? it.slots.map((s) => data.slot_labels[s] || s).join(', ')
                : it.consumable ? t('Consumable') : (it.category || t('Other'))
            const sub = it.description || fallback
            const rarityColor = RARITY_COLOR[it.rarity] || RARITY_COLOR.common
            return (
              <div key={it.item_id} title={t('Open item details')}
                onClick={() => setDetailId(it.item_id)} style={{
                display: 'flex', alignItems: 'center', gap: 10, padding: '6px 8px',
                borderRadius: 6, borderLeft: `3px solid ${rarityColor}`, cursor: 'pointer',
                background: it.equipped ? 'rgba(120,170,255,0.14)' : 'rgba(255,255,255,0.04)',
              }}>
                <ItemIcon itemId={it.item_id} hasImage={it.image} emoji={CAT_EMOJI[catOf(it)]} size={40} />
                <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {it.name}{it.quantity > 1 ? <span style={{ opacity: 0.6 }}> ×{it.quantity}</span> : null}
                  </span>
                  {sub && (
                    <span style={{ fontSize: '0.72em', opacity: 0.5, fontStyle: (!it.description && it.is_spell) ? 'italic' : 'normal',
                      overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{sub}</span>
                  )}
                </div>
                {it.is_outfit && (
                  it.equipped
                    ? <span style={{ fontSize: '0.72em', opacity: 0.6 }}>{t('worn')}</span>
                    : <button disabled={busy} style={btn()}
                        onClick={(e) => { e.stopPropagation(); act('/play/equip', { item_id: it.item_id }) }}>{t('Wear')}</button>
                )}
                {/* Casting lives in the detail modal — it needs the target
                    choice (yourself or someone present in the room). */}
                {!it.is_spell && it.consumable && (
                  <button disabled={busy} style={btn()}
                    onClick={(e) => { e.stopPropagation(); act('/play/use-item', { item_id: it.item_id }) }}>{t('Use')}</button>
                )}
              </div>
            )
          })}
        </div>
        {/* ── Lying here: the room's loose items, one click to pick up ──
            Only rendered when something is actually there; hidden (undiscovered)
            items never reach the payload. Same row shape as the inventory list
            above, with a muted edge so it reads as "not yours yet". */}
        {(data.items_here || []).length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 3,
                        borderTop: '1px solid rgba(255,255,255,0.12)', paddingTop: 6 }}>
            <div style={{ fontSize: '0.74em', opacity: 0.55, letterSpacing: 0.4 }}>
              {t('Lying here')}
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 3,
                          maxHeight: 132, overflow: 'auto' }}>
              {(data.items_here || []).map((it) => (
                <div key={it.item_id} style={{
                  display: 'flex', alignItems: 'center', gap: 10, padding: '6px 8px',
                  borderRadius: 6, borderLeft: '3px dashed rgba(255,255,255,0.22)',
                  background: 'rgba(255,255,255,0.03)',
                }}>
                  <ItemIcon itemId={it.item_id} hasImage={it.image} emoji="📦" size={32} />
                  <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {it.discovered && <span title={t('Only you noticed this')} aria-label={t('Only you noticed this')}>👁 </span>}
                      {it.name}{it.quantity > 1 ? <span style={{ opacity: 0.6 }}> ×{it.quantity}</span> : null}
                    </span>
                    {it.description && (
                      <span style={{ fontSize: '0.72em', opacity: 0.5, overflow: 'hidden',
                                     textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{it.description}</span>
                    )}
                  </div>
                  {it.readable && <button style={btn()}
                    onClick={() => setReadingId(it.item_id)}>{t('Read')}</button>}
                  {it.portable !== false && <button disabled={busy} style={btn()}
                    onClick={() => act('/play/pickup', { item_id: it.item_id })}>{t('Pick up')}</button>}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* ── Right: figure and outfit icons; column width follows image height,
              so the figure scales with window height ─ */}
      <div style={{ flex: '0 0 auto', maxWidth: '55%', minWidth: 0, display: 'flex', flexDirection: 'column', gap: 4, minHeight: 0, overflow: 'hidden' }}>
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
                // Occupied: square item icon with a strong solid border.
                return (
                  <button key={slot} title={`${eq.name} — ${t('take off')}`}
                    onClick={() => act('/play/unequip', { slot })}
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
              // Empty: subtle dashed square outline marking the slot.
              return (
                <div key={slot} title={`${t(data.slot_labels[slot] || slot)} (${t('empty')})`}
                  style={{
                    ...common, border: '2px dashed rgba(255,255,255,0.4)',
                    background: 'rgba(0,0,0,0.25)',
                  }} />
              )
            })}
          </div>
        </div>
        <div style={{ opacity: 0.5, fontSize: '0.72em', textAlign: 'center' }}>
          {data.items.length}/{data.max_slots || '∞'} {t('items')}
        </div>
      </div>

      {readingId && <ReadingModal key={readingId} itemId={readingId} onClose={() => setReadingId('')} />}
      {detailId && (
        <ItemDetailModal itemId={detailId} slotLabels={data.slot_labels}
          onClose={() => setDetailId('')}
          onChanged={(closePanel) => { void refresh(); if (closePanel) onClose?.() }} />
      )}
    </div>
  )
}

function chip(active: boolean, small = false): CSSProperties {
  return {
    padding: small ? '1px 7px' : '2px 9px', borderRadius: 11, cursor: 'pointer',
    fontSize: small ? '0.72em' : '0.78em',
    border: '1px solid ' + (active ? 'var(--accent,#6aa9ff)' : 'rgba(255,255,255,0.2)'),
    background: active ? 'rgba(120,170,255,0.25)' : 'transparent', color: 'inherit',
  }
}
function btn(): CSSProperties {
  return {
    fontSize: '0.72em', padding: '2px 8px', borderRadius: 6, cursor: 'pointer',
    border: '1px solid rgba(255,255,255,0.25)', background: 'rgba(255,255,255,0.06)', color: 'inherit',
  }
}
