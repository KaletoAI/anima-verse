import { useCallback, useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { ImportButton } from '../../components/ImportExport'
import { ListPane } from '../../components/ListPane'
import { HiddenHere, VariantMark } from '../../components/VariantMark'
import { apiDelete, apiGet, apiPost } from '../../lib/api'
import type { CharacterRef } from '../../lib/refs'
import { useToast } from '../../lib/Toast'
import { useConfirm } from '../../lib/useConfirm'
import { markOf, useVariantMarks } from '../../lib/variantMarks'
import { BuildAllOpenButton } from './BuildAllOpenButton'
import { HairstyleCleanupButton } from './HairstyleCleanup'
import { OpenStepsBadges } from './OpenStepsBadges'
import { useOpenSteps } from './useOpenSteps'
import { Loading } from '@anima/player-ui'

interface PooledNpc {
  name: string
  role?: string
  standing_task?: string
  reason?: string
  /** Profile-image URL, the same path the living roster uses. "" = none. */
  image_url?: string
  /** role · standing task · appearance, empty halves skipped. */
  description?: string
  /** An admin took this sheet's lifetime away (`npc_permanent`). No automatic
   *  spawn draws it and the pool cap never drops it — so it neither leaves the
   *  pool by itself nor counts towards `pool_size`. */
  permanent?: boolean
}
interface NpcLimits {
  alive?: number
  max_alive?: number
  wanderer_quota?: number
  pool_size?: number
  /** The MORTAL sheets in the pool — what `_enforce_pool_cap` measures against
   *  `pool_size`. The server computes it; the client never re-derives the
   *  cap's rule from the rows. */
  pool_used?: number
}

/**
 * One LIVING temporary NPC, as `npc_ops.npc_summary` builds it. Only the few
 * fields this list renders are declared.
 */
interface LivingNpc {
  name: string
  /** The home area in words — "within 60 m of Old Mill", or the painted area's
   *  label. "" for an NPC that lives in a room. */
  home?: string
  /** The painted area whose slot this NPC holds. "" for a location slot. */
  slot_area?: string
  /** How much GAME time is left on the TTL, worded by the SERVER — "2h 30m",
   *  "18m", "expired". "" for an NPC without a TTL. The client never does
   *  game-clock arithmetic; it has no game clock. */
  remaining_label?: string
  /** True once the game clock passed the stamp (the sweep runs on a tick, so
   *  such an NPC is still standing and still on this list). */
  expired?: boolean
  /** An admin took this NPC's lifetime away for good (profile `npc_permanent`).
   *  It has no stamp either, but that is a different state from an NPC that
   *  simply never got one — and the flag is what keeps a revive out of the
   *  pool from stamping it again. */
  permanent?: boolean
}

/**
 * Left-hand character list: header + New/Import actions + the selectable
 * character rows. `characters` is expected pre-sorted by the parent.
 *
 * Temporary NPCs ride in the same list payload and are split off into their
 * own group here — the split is by the `temporary` flag the backend derives
 * from the character's TEMPLATE, never by a name pattern. A second kind of
 * NPC is another template with the same flag and lands in this group too.
 *
 * The RECYCLING POOL is the exception: a pooled NPC is out of every roster
 * (that is what pooling means), so it does not ride in `characters` and is
 * fetched separately. It is the only surface that shows those profiles at
 * all — spawns re-use them, and this is where one can be dropped for good.
 */
export function CharacterListPanel({
  characters,
  loaded,
  selected,
  onSelect,
  onNew,
  onNewNpc,
  onImported,
}: {
  characters: CharacterRef[]
  /** The list has arrived; until then the reads that go with it wait. */
  loaded: boolean
  selected: string
  onSelect: (name: string) => void
  onNew: () => void
  onNewNpc: () => void
  onImported: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const { ask, dialog: confirmDialog } = useConfirm()
  const marks = useVariantMarks()
  const regular = useMemo(() => characters.filter((c) => !c.temporary), [characters])
  const npcs = useMemo(() => characters.filter((c) => c.temporary), [characters])
  const [pooled, setPooled] = useState<PooledNpc[]>([])
  const [limits, setLimits] = useState<NpcLimits>({})
  const [living, setLiving] = useState<Record<string, LivingNpc>>({})
  // Ruling A112: open Build steps of the base body / outfit per row, planned by the server.
  // "Build all open": the badges are re-read while it runs and once more when it ended.
  const [batchRunning, setBatchRunning] = useState(false)
  const [batchTick, setBatchTick] = useState(0)
  const onBatchRunning = useCallback((running: boolean) => {
    setBatchRunning(running)
    setBatchTick((n) => n + 1)
  }, [])
  const openSteps = useOpenSteps(loaded ? characters.length : null, batchRunning, batchTick)

  const loadPool = useCallback(() => {
    apiGet<{ npcs?: LivingNpc[]; pooled?: PooledNpc[]; limits?: NpcLimits }>('/npc/list')
      .then((r) => {
        setPooled(r.pooled || [])
        setLimits(r.limits || {})
        setLiving(Object.fromEntries((r.npcs || []).map((n) => [n.name, n])))
      })
      .catch(() => { setPooled([]); setLimits({}); setLiving({}) })
  }, [])
  // Re-read whenever the roster changed: a spawn takes an NPC out of the pool
  // and the TTL sweep puts one in, and both show up as a roster change.
  useEffect(() => { if (loaded) loadPool() }, [loadPool, loaded, characters.length])

  const failed = (e: unknown) => toast(t('Error') + ': ' + (e as Error).message, 'error')
  const retire = async (name: string) => {
    try { await apiPost(`/npc/${encodeURIComponent(name)}/pool`, {}) } catch (e) { failed(e) } finally {
      onImported()      // the parent's list reload
      loadPool()
    }
  }
  // The one-click way out of a lifetime. The same edit the character's config
  // form offers (Temporary NPC → Lifetime): the SERVER recomputes the game
  // stamp, the client only names the decision.
  const makePermanent = async (name: string) => {
    try {
      await apiPost(`/characters/${encodeURIComponent(name)}/profile`,
        { fields: { lifetime: 'permanent' } })
    } catch (e) {
      failed(e)
    } finally {
      loadPool()
    }
  }
  const drop = async (name: string) => {
    try { await apiDelete(`/characters/${encodeURIComponent(name)}`) } catch (e) { failed(e) } finally {
      loadPool()
    }
  }

  // Hover card of a pool row. A pooled NPC appears on no other surface, and
  // an LLM-invented name alone says nothing about who it is — so the portrait
  // and the one-line description are shown on mouse-over. Positioned from the
  // row's own rect and rendered into document.body: the pool list scrolls
  // (`overflow-y: auto`), so a card inside it would be clipped at the edge.
  const [preview, setPreview] = useState<{ npc: PooledNpc; top: number; left: number } | null>(null)
  const openPreview = (npc: PooledNpc, el: HTMLElement) => {
    if (!npc.image_url && !npc.description) return
    const r = el.getBoundingClientRect()
    setPreview({
      npc,
      top: Math.max(8, Math.min(r.top, window.innerHeight - 160)),
      left: Math.min(r.right + 8, window.innerWidth - 340),
    })
  }

  /** "roams the Hunting Ground" / "roams within 60 m of Old Mill", or "". */
  const roams = (name: string) => {
    const n = living[name]
    const home = (n?.home || '').trim()
    if (!home) return ''
    return n?.slot_area
      ? t('roams the {area}').replace('{area}', home)
      : t('roams {where}').replace('{where}', home)
  }

  /** "⌛ expires in 2h 30m", "⌛ expired" in red, or "∞ permanent". Nothing at
   *  all for an NPC that simply carries no TTL. */
  const ttl = (name: string) => {
    const n = living[name]
    if (n?.permanent) {
      return <span className="ga-muted">{' · ∞ '}{t('permanent')}</span>
    }
    const label = (n?.remaining_label || '').trim()
    if (!label) return null
    if (n?.expired) {
      return <span className="ga-danger"> · ⌛ {t('expired')}</span>
    }
    return (
      <span className="ga-muted">
        {' · ⌛ '}{t('expires in {span}').replace('{span}', label)}
      </span>
    )
  }

  const row = (c: CharacterRef, marker?: string) => {
    const isActive = c.name === selected
    return (
      <li key={c.name}>
        <button
          type="button"
          className={`ga-list-row${isActive ? ' is-active' : ''}`}
          onClick={() => onSelect(c.name)}
        >
          <span className="ga-list-row-main">
            <strong>{marker ? `${marker} ` : ''}{c.display_name || c.name}</strong>
            {c.status === 'dormant' ? (
              <span className="ga-chip" style={{ marginLeft: 6 }}
                title={t('Stands nowhere right now: another body of the same mind is in the world.')}>
                {t('dormant')}
              </span>
            ) : null}
            {c.status === 'retired' ? (
              <span className="ga-chip" style={{ marginLeft: 6 }}
                title={t('Not active in this world until the age is one plain number of 18 or more. Chats, memories and inventory stay.')}>
                {t('retired')}{c.reason ? `: ${t(c.reason)}` : ''}
              </span>
            ) : null}
            <VariantMark mark={markOf(marks, 'character', c.name)} />
            <OpenStepsBadges info={openSteps[c.name]} />
          </span>
        </button>
      </li>
    )
  }

  return (
    <ListPane id="characters" label={t('Characters')}>
      <div className="ga-twocol-header">
        <h3>{t('Characters')}</h3>
        <div className="ga-twocol-header-actions">
          <button type="button" className="ga-btn ga-btn-primary" onClick={onNew}>
            {t('New character')}
          </button>
          <ImportButton
            onImported={onImported}
          />
        </div>
      </div>
      <BuildAllOpenButton onRunning={onBatchRunning} />
      <HairstyleCleanupButton />
      <HiddenHere kinds={['character']} />
      <ul className="ga-list">
        {regular.length === 0 ? (
          <li className="ga-list-empty">{loaded ? t('No characters') : <Loading inline />}</li>
        ) : (
          regular.map((c) => row(c))
        )}
      </ul>
      <div className="ga-twocol-header" style={{ marginTop: 12 }}>
        <h3>
          {t('Temporary NPCs')}
          {limits.max_alive !== undefined && (
            <span className="ga-muted"> {npcs.length}/{limits.max_alive}</span>
          )}
        </h3>
        <div className="ga-twocol-header-actions">
          <button type="button" className="ga-btn" onClick={onNewNpc}>
            {t('New NPC')}
          </button>
        </div>
      </div>
      <ul className="ga-list">
        {npcs.length === 0 ? (
          <li className="ga-list-empty">{t('No temporary NPCs')}</li>
        ) : (
          npcs.map((c) => (
            <li key={c.name} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <button
                type="button"
                className={`ga-list-row${c.name === selected ? ' is-active' : ''}`}
                style={{ flex: 1 }}
                onClick={() => onSelect(c.name)}
              >
                <span className="ga-list-row-main">
                  <strong>✦ {c.display_name || c.name}</strong>
                  {/* WHERE this NPC lives, and the only place it is visible:
                      an NPC with a home area stands out in the open, so it
                      has no location, no room and no place on any room list
                      (spec § E3). The server words the area itself; a painted
                      area is named, a circle is a distance from a place. */}
                  {roams(c.name)
                    ? <span className="ga-muted"> · {roams(c.name)}</span>
                    : null}
                  {/* HOW LONG this NPC still lives. The raw stamp sat in the
                      config form and answered a question nobody asks — the
                      list needs the span, and the server words it (game
                      clock, see `npc_ops.remaining_span`). */}
                  {ttl(c.name)}
                  <VariantMark mark={markOf(marks, 'character', c.name)} />
                  <OpenStepsBadges info={openSteps[c.name]} />
                </span>
              </button>
              {!living[c.name]?.permanent && (
                <button
                  type="button"
                  className="ga-btn ga-btn-sm"
                  style={{ minWidth: 28 }}
                  aria-label={t('Make permanent')}
                  title={`${t('Make permanent')} — ${t('Take this NPC\'s lifetime away — it stays until an admin deletes it')}`}
                  onClick={() => makePermanent(c.name)}
                >
                  ∞
                </button>
              )}
              <button
                type="button"
                className="ga-btn ga-btn-sm"
                style={{ minWidth: 28 }}
                aria-label={t('Pool')}
                title={`${t('Pool')} — ${t('Take out of the world, keep the profile for a later spawn')}`}
                onClick={() => retire(c.name)}
              >
                ♺
              </button>
            </li>
          ))
        )}
      </ul>
      <div className="ga-twocol-header" style={{ marginTop: 12 }}>
        <h3>
          {t('NPC pool')}
          {/* The counter is the CAP's own arithmetic: `pool_used` counts the
              mortal sheets only, because those are the ones an overflow drops.
              Counting the rows would show a pool of kept NPCs as permanently
              over its size. */}
          {limits.pool_size !== undefined && (
            <span className="ga-muted"> {limits.pool_used ?? pooled.length}/{limits.pool_size}</span>
          )}
        </h3>
      </div>
      <ul className="ga-list">
        {pooled.length === 0 ? (
          <li className="ga-list-empty">{t('Pool is empty')}</li>
        ) : (
          pooled.map((p) => (
            <li
              key={p.name}
              style={{ display: 'flex', alignItems: 'center', gap: 4 }}
              onMouseEnter={(e) => openPreview(p, e.currentTarget)}
              onMouseLeave={() => setPreview(null)}
            >
              <span className="ga-list-row" style={{ flex: 1 }}>
                <span className="ga-list-row-main">
                  <strong>♺ {p.name}</strong>
                  {p.role ? <span className="ga-muted"> · {p.role}</span> : null}
                  {/* A KEPT sheet. No automatic spawn draws it and the pool cap
                      never drops it, so it sits here until a slot is bound to
                      it by hand — without the marker it looks like every other
                      row and silently never comes back. */}
                  {p.permanent ? (
                    <span
                      className="ga-muted"
                      title={t('No automatic spawn takes this NPC and the pool size does not count it — bind a slot to its name to bring it back')}
                    >
                      {' · ∞ '}{t('permanent')}
                    </span>
                  ) : null}
                  {/* Why this one is in the pool. For an automatic spawn held
                      back by the finish gate ("waiting for profile_image,
                      model3d") this is the only place the state is visible at
                      all — the reason text comes from the server. */}
                  {p.reason ? <span className="ga-muted"> · {p.reason}</span> : null}
                </span>
              </span>
              <button
                type="button"
                className="ga-btn ga-btn-sm ga-btn-danger"
                title={t('Delete this profile for good')}
                onClick={() => ask({ title: t('Delete character'), run: () => drop(p.name),
                  message: t('{name} is deleted for good, with everything stored for this character.').replace('{name}', p.name) })}
              >
                {t('Delete')}
              </button>
            </li>
          ))
        )}
      </ul>
      {preview && createPortal(
        <div className="ga-pool-preview" style={{ top: preview.top, left: preview.left }}>
          {preview.npc.image_url ? (
            <img src={preview.npc.image_url} alt="" />
          ) : null}
          <div>
            <strong>{preview.npc.name}</strong>
            <p className="ga-muted">
              {preview.npc.description || t('No description yet.')}
            </p>
          </div>
        </div>,
        document.body,
      )}
      {confirmDialog}
    </ListPane>
  )
}
