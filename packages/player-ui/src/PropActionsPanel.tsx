import { useEffect, useState, type ReactNode } from 'react'
import { apiPost } from './api'
import { groupFit, groupMostOthers, groupPickRange, pieceText } from './actionsTreeModel'
import { HoverHint } from './HoverHint'
import { useI18n } from './I18nProvider'
import { propActionErrorText, propActionReason } from './propActionReasons'
import { usePropActions } from './usePropActions'
import { cancelPropAction, checkPropAction, holdPropActionMeter, notifyLocalPropActionChange, requestPropAction, respondPropAction, setPropActionAlt,
  type PropActionChoice, type PropActionConsent, type PropActionAlt, type PropActionExecution, type PropActionMeter, type PropActionOffer, type PropActionResult } from './propActions'

export interface OfferChoice { offer: PropActionOffer; partner?: string; enabled: boolean; reason: string; reason_text?: string }
export interface OfferGroup { key: string; label: string; partner?: string; entries: OfferChoice[]; usable: boolean }


/** One group per action (and partner); its pieces usable first, then nearest first. */
function offerGroups(offers: PropActionOffer[], partner?: string): OfferGroup[] {
  const groups = new Map<string, OfferGroup>()
  for (const offer of offers) {
    if (offer.participants > 2) continue
    if (partner && !offer.required_partner) continue
    const choices: PropActionChoice[] = !offer.required_partner
      ? [{ enabled: offer.enabled, reason: offer.reason, reason_text: offer.reason_text, partner: undefined }]
      : offer.available_targets.length ? offer.available_targets.filter(choice => !partner || choice.partner === partner)
        : partner ? [] : [{ enabled: false, reason: offer.reason, reason_text: offer.reason_text, partner: undefined }]
    for (const choice of choices) {
      const key = JSON.stringify([offer.label, choice.partner ?? ''])
      const group = groups.get(key) ?? { key, label: offer.label, partner: choice.partner, entries: [], usable: false }
      group.entries.push({ offer, partner: choice.partner, enabled: choice.enabled, reason: choice.reason,
        reason_text: choice.reason_text })
      group.usable ||= choice.enabled
      groups.set(key, group)
    }
  }
  for (const group of groups.values()) group.entries.sort((a, b) => Number(b.enabled) - Number(a.enabled)
    || (a.offer.distance_m ?? Infinity) - (b.offer.distance_m ?? Infinity))
  return [...groups.values()]
}

/** Group actions (more than two people), one per action name; never in a
 *  menu that already belongs to one partner. */
function groupActions(offers: PropActionOffer[], partner?: string): OfferGroup[] {
  if (partner) return []
  const groups = new Map<string, OfferGroup>()
  for (const offer of offers) {
    if (!(offer.participants > 2)) continue
    const key = JSON.stringify(['group', offer.label])
    const group = groups.get(key) ?? { key, label: offer.label, entries: [], usable: false }
    group.entries.push({ offer, enabled: offer.enabled, reason: offer.reason, reason_text: offer.reason_text })
    group.usable ||= offer.enabled
    groups.set(key, group)
  }
  for (const group of groups.values()) group.entries.sort((a, b) => Number(b.enabled) - Number(a.enabled)
    || (a.offer.distance_m ?? Infinity) - (b.offer.distance_m ?? Infinity))
  return [...groups.values()]
}

/** The open group action(s): pick the others (from `GROUP_MIN_OTHERS` up to
 *  the largest action's `participants` − 1 of the offers' `candidates` — a
 *  group runs with fewer people than its clip has roles), then ask them on
 *  one entry. An entry that takes fewer people than picked stays visible,
 *  greyed, saying how many it takes at most; every other entry's button waits
 *  for Core's preflight of that exact choice — its reason is the hover text;
 *  everyone picked must agree before it starts. The entries may be one action
 *  on several pieces (the canvas menus) or several actions of one piece (the
 *  chat's action tree, ActionsTree.tsx: one "Group" node per piece). */
export function GroupPicker({ group, busy, nameProps, onPick, onClose }: {
  group: OfferGroup
  busy: boolean
  nameProps: boolean
  onPick: (offer: PropActionOffer, members: string[]) => void
  onClose: () => void
}) {
  const { t } = useI18n()
  const [picked, setPicked] = useState<string[]>([])
  const [verdicts, setVerdicts] = useState<Record<string, PropActionChoice>>({})
  const { fewest, most, candidates } = groupPickRange(group.entries.map(entry => entry.offer))
  // Only who is still a candidate counts: a picked person who left the room drops out of the pick by itself
  // instead of greying every entry and holding a slot nobody can untoggle.
  const chosen = picked.filter(name => candidates.includes(name))
  const complete = chosen.length >= fewest
  const entryKey = (offer: PropActionOffer) => JSON.stringify([offer.target, offer.action_id])
  const checkKey = complete ? JSON.stringify([chosen, group.entries.map(entry => entryKey(entry.offer))]) : ''
  useEffect(() => {
    setVerdicts({})
    if (!checkKey) return
    let live = true
    for (const entry of group.entries) {
      const offer = entry.offer
      if (!offer.enabled || groupFit(offer, chosen.length) !== 'fits'
        || !chosen.every(name => offer.candidates?.includes(name))) continue
      checkPropAction(offer.action_id, offer.target, offer.definition_revision, chosen)
        .then(verdict => { if (live) setVerdicts(v => ({ ...v, [entryKey(offer)]: verdict })) })
        .catch((e: unknown) => {
          if (live) setVerdicts(v => ({ ...v, [entryKey(offer)]: { enabled: false, reason: e instanceof Error ? e.message : String(e) } }))
        })
    }
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [checkKey])
  const toggle = (name: string) => setPicked(all => {
    const list = all.filter(n => candidates.includes(n))
    return list.includes(name) ? list.filter(n => n !== name) : list.length < most ? [...list, name] : list
  })
  const choose = most > fewest
    ? t('choose {min}–{max}').replace('{min}', String(fewest)).replace('{max}', String(most))
    : t('choose {n}').replace('{n}', String(fewest))
  // The action is named where the entries are several actions (one piece's group node).
  const actions = new Set(group.entries.map(entry => entry.offer.label)).size > 1
  return <div className="player-prop-offers-row" style={{ display: 'flex', flexWrap: 'wrap', gap: 5, alignItems: 'center' }}>
    <span style={{ opacity: 0.7 }}>{group.label} · {choose}:</span>
    {candidates.map(name => {
      const on = chosen.includes(name)
      return <button key={`who:${name}`} type="button" className={`player-chip${on ? ' on' : ''}`} aria-pressed={on}
        disabled={busy || (!on && chosen.length >= most)} onClick={() => toggle(name)}>{name}</button>
    })}
    {complete && group.entries.map(entry => {
      const verdict = verdicts[entryKey(entry.offer)]
      const tooMany = groupFit(entry.offer, chosen.length) === 'too_many'
      const fits = chosen.every(name => entry.offer.candidates?.includes(name))
      const enabled = entry.enabled && !tooMany && fits && !!verdict?.enabled
      const reason = tooMany ? '' : !entry.enabled ? entry.reason : !fits ? 'participant_unavailable'
        : verdict && !verdict.enabled ? verdict.reason : ''
      const reasonText = tooMany ? '' : !entry.enabled ? entry.reason_text : !fits ? ''
        : verdict && !verdict.enabled ? verdict.reason_text : ''
      const hint = tooMany ? t('Takes at most {n} others').replace('{n}', String(groupMostOthers(entry.offer)))
        : reason ? propActionReason(reason, t, reasonText) : t('Ask {name} first').replace('{name}', chosen.join(', '))
      const action = actions ? `${entry.offer.label} · ` : ''
      const piece = (group.entries.length > 1 && !actions) || nameProps ? `${pieceText(entry.offer)} · ` : ''
      return <HoverHint key={`ask:${entryKey(entry.offer)}`} text={hint}>
        <button type="button" className="player-chip" disabled={busy || !enabled} aria-disabled={!enabled ? true : undefined}
          style={{ pointerEvents: !enabled ? 'none' : undefined }}
          onClick={() => onPick(entry.offer, chosen)}>
          {action}{piece}{verdict || reason || tooMany ? t('Ask') : '…'}
        </button>
      </HoverHint>
    })}
    <button type="button" className="player-chip" aria-label={t('Close')} onClick={onClose}>✕</button>
  </div>
}

/** Shared presentation for canvas menus and panels; verdicts are Core's, not UI rules.
 *  Compact: a chip per action carries only the action's name. An action one piece
 *  offers starts on click (the piece and its distance are the hover text); an action
 *  several pieces offer opens a row of those pieces, nearest first. Pair actions sit
 *  behind one "With <partner>" chip per partner, unless the menu already belongs to
 *  one partner. No native select: its width followed the longest option. A pair
 *  action always opens its row: every piece there offers "Ask" (the partner
 *  consents first) and "Just do it" (it starts, the partner reacts) — the
 *  requester chooses each time, no action is authored twice. */
export function PropActionOffers({ offers, partner, busy = false, nameProps = true, leading, onPick }: {
  offers: PropActionOffer[]
  partner?: string
  busy?: boolean
  /** Off where the menu already belongs to one piece (the canvas place menu). */
  nameProps?: boolean
  /** Standing actions and Stop share the first chip row on a character card. */
  leading?: ReactNode
  /** `members`: the people picked for a group action (then `partner` is unset). */
  onPick: (offer: PropActionOffer, partner?: string, consent?: PropActionConsent, members?: string[]) => void
}) {
  const { t } = useI18n()
  const [openPartner, setOpenPartner] = useState('')
  const [openAction, setOpenAction] = useState('')
  const groups = offerGroups(offers, partner)
  const crowds = groupActions(offers, partner)
  // Grouped by partner only where the menu is not one partner's already.
  const solo = [...groups.filter(group => partner || !group.partner), ...crowds]
  const partners = new Map<string, OfferGroup[]>()
  if (!partner) for (const group of groups) if (group.partner) partners.set(group.partner, [...partners.get(group.partner) ?? [], group])
  const shownPartner = partners.has(openPartner) ? openPartner : ''
  const visible = [...solo, ...partners.get(shownPartner) ?? []]
  const opens = (group: OfferGroup) => group.entries.length > 1 || !!group.partner || crowds.includes(group)
  const action = visible.find(group => group.key === openAction && opens(group))

  const chip = (group: OfferGroup) => {
    const first = group.entries[0]
    const several = opens(group)
    const disabled = busy || !group.usable
    // A blocked choice says why on mouse-over (HoverHint: drawn by the page, so
    // the native client shows it too); a single piece names itself there.
    const finale = group.entries.some(entry => entry.offer.finale)
    const plain = !group.usable ? propActionReason(first.reason, t, first.reason_text)
      : !several && nameProps ? pieceText(first.offer) : undefined
    const hint = finale ? [plain, t('With finale')].filter(Boolean).join(' · ') : plain
    return <HoverHint key={group.key} text={hint}>
      <button type="button" className={`player-chip${finale ? ' player-chip-finale' : ''}${action === group ? ' on' : ''}`} disabled={disabled}
        aria-disabled={disabled ? true : undefined} aria-expanded={several ? action === group : undefined}
        style={{ pointerEvents: !group.usable ? 'none' : undefined }}
        onClick={() => several ? setOpenAction(action === group ? '' : group.key) : onPick(first.offer, first.partner)}>
        {group.label}{several ? ' ▸' : ''}
      </button>
    </HoverHint>
  }
  const row = (children: ReactNode, onClose: () => void) =>
    <div className="player-prop-offers-row" style={{ display: 'flex', flexWrap: 'wrap', gap: 5, alignItems: 'center' }}>
      {children}
      <button type="button" className="player-chip" aria-label={t('Close')} onClick={onClose}>✕</button>
    </div>

  return <div className="player-prop-offers" style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
      {leading}
      {solo.map(chip)}
      {[...partners].map(([name, pairs]) => {
        const usable = pairs.some(group => group.usable)
        const hint = usable ? undefined : propActionReason(pairs[0].entries[0].reason, t, pairs[0].entries[0].reason_text)
        return <HoverHint key={`partner:${name}`} text={hint}>
          <button type="button" className={`player-chip${shownPartner === name ? ' on' : ''}`}
            disabled={busy || !usable} aria-expanded={shownPartner === name}
            style={{ pointerEvents: !usable ? 'none' : undefined }}
            onClick={() => { setOpenPartner(shownPartner === name ? '' : name); setOpenAction('') }}>
            {t('With')} {name} ▸ {pairs.length}
          </button>
        </HoverHint>
      })}
    </div>
    {shownPartner && row(<>
      <span style={{ opacity: 0.7 }}>{t('With')} {shownPartner}:</span>
      {partners.get(shownPartner)!.map(chip)}
    </>, () => { setOpenPartner(''); setOpenAction('') })}
    {action && crowds.includes(action) && <GroupPicker key={action.key} group={action} busy={busy} nameProps={nameProps}
      onPick={(offer, members) => { setOpenAction(''); onPick(offer, undefined, 'ask', members) }}
      onClose={() => setOpenAction('')} />}
    {action && !crowds.includes(action) && row(<>
      <span style={{ opacity: 0.7 }}>{action.label}{action.partner ? ` · ${action.partner}` : ''}:</span>
      {action.entries.map(entry => {
        const disabled = busy || !entry.enabled
        const key = JSON.stringify([entry.offer.target, entry.offer.action_id])
        const button = (label: string, hint: string | undefined, consent?: PropActionConsent) =>
          <HoverHint key={`${key}:${consent ?? ''}`} text={entry.enabled ? hint : propActionReason(entry.reason, t, entry.reason_text)}>
            <button type="button" className="player-chip" disabled={disabled}
              aria-disabled={disabled ? true : undefined}
              style={{ pointerEvents: !entry.enabled ? 'none' : undefined }}
              onClick={() => { setOpenAction(''); onPick(entry.offer, entry.partner, consent) }}>
              {label}
            </button>
          </HoverHint>
        if (!entry.partner) return button(pieceText(entry.offer), undefined)
        // The piece is named where there is a choice of pieces or the menu is not one piece's.
        const piece = action.entries.length > 1 || nameProps ? `${pieceText(entry.offer)} · ` : ''
        return <span key={key} style={{ display: 'inline-flex', gap: 5 }}>
          {button(`${piece}${t('Ask')}`, t('Ask {name} first').replace('{name}', entry.partner), 'ask')}
          {button(`${piece}${t('Just do it')}`,
            t('Start at once; {name} reacts and may push you away').replace('{name}', entry.partner), 'react')}
        </span>
      })}
    </>, () => setOpenAction(''))}
  </div>
}

/** How often a filling gauge is redrawn between two state reads. */
const METER_TICK_MS = 250

/**
 * A gauge's value NOW: the server's value carried forward with its `rate`
 * (points per real second) since that read arrived. The server beats only
 * every few seconds; without this the bar jumps a whole beat at once.
 */
function useMeterValues(meters: PropActionMeter[] | undefined) {
  const key = JSON.stringify((meters || []).map(m => [m.name, m.value, m.rate || 0]))
  // When this read arrived, and the clock that redraws it — both set anew
  // per read, so a pause in the redraw never turns into a jump.
  const [clock, setClock] = useState({ key: '', at: 0, now: 0 })
  const filling = (meters || []).some(m => (m.rate || 0) > 0 && m.value < 100)
  useEffect(() => {
    const at = Date.now()
    setClock({ key, at, now: at })
    if (!filling) return
    const id = setInterval(() => setClock(c => ({ ...c, now: Date.now() })), METER_TICK_MS)
    return () => clearInterval(id)
  }, [key, filling])
  const since = clock.key === key ? Math.max(0, clock.now - clock.at) / 1000 : 0
  return (meter: PropActionMeter) => Math.max(0, Math.min(100, meter.value + (meter.rate || 0) * since))
}

/**
 * The running scene's gauges (with the viewer's own Hold back switch) and the
 * viewer's alt halves — ONE row for a furniture run and a free pair
 * (`pose_scene` on the server). `onHold(held)` / `onAlt(id)` call the route
 * of the scene's kind.
 */
export function SceneMeters({ meters, viewer, alt, busy, onHold, onAlt }: {
  meters?: PropActionMeter[]
  /** whose gauge may be held back here: the viewer's own */
  viewer?: string
  alt?: PropActionAlt | null
  busy: boolean
  onHold: (held: boolean) => void
  onAlt: (id: string) => void
}) {
  const { t } = useI18n()
  const meterValue = useMeterValues(meters)
  return <>
    {meters?.map(meter => {
      const value = meterValue(meter)
      // Only the viewer's own gauge can be held back — the own side of the scene.
      const own = viewer === meter.name
      return <span key={`meter:${meter.name}`} style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
        <HoverHint text={`${meter.name} · ${meter.label || t('Finale')}: ${Math.round(value)} %`}>
          <span className="player-prop-meter-row" style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
            <span>{meter.name}</span>
            <span className={`player-prop-meter${meter.held ? ' held' : ''}`} role="meter" aria-valuemin={0} aria-valuemax={100}
              aria-valuenow={Math.round(value)} aria-label={`${meter.name} · ${meter.label || t('Finale')}`}>
              <span className="player-prop-meter-fill" style={{ width: `${value}%` }} />
            </span>
          </span>
        </HoverHint>
        {own && meter.holdable && <HoverHint text={t('Slows your own gauge while on')}>
          <button type="button" className={`player-chip${meter.held ? ' on' : ''}`} disabled={busy}
            aria-pressed={!!meter.held}
            onClick={() => onHold(!meter.held)}>
            {t('Hold back')}
          </button>
        </HoverHint>}
      </span>
    })}
    {alt && alt.options.length > 1 && <span role="group"
      aria-label={t('Your part')} style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}>
      <span>{t('Your part')}:</span>
      {alt.options.map(option => <button key={`alt:${option.id}`} type="button"
        className={`player-chip${alt.current === option.id ? ' on' : ''}`} disabled={busy}
        aria-pressed={alt.current === option.id}
        onClick={() => alt.current !== option.id && onAlt(option.id)}>
        {option.id ? option.label : t('Default')}
      </button>)}
    </span>}
  </>
}

export function PropActionExecutionRow({ run, kind, busy, perform }: {
  run: PropActionExecution
  kind: 'incoming' | 'outgoing' | 'current' | 'result'
  busy: boolean
  perform: (operation: () => Promise<unknown>) => void
}) {
  const { t } = useI18n()
  const state = run.phase === 'entry' && run.status === 'approaching' ? 'Entering'
    : run.status === 'approaching' && run.own_role === 'actor' && run.reaction === 'pending' ? 'Waiting for reaction'
    : ({ awaiting_consent: 'Awaiting consent', approaching: 'Approaching', active: 'Active', sleeping: 'Sleeping',
      completed: 'Completed', cancelled: 'Cancelled', failed: 'Failed' } as Record<string, string>)[run.status] || run.status
  // A row with others names them: "Kira: Hug" for one it is asked of or
  // done to, "Hug with Kira, Ben" for the one who started it.
  const title = !run.members.length ? run.label
    : run.own_role === 'partner' ? `${run.actor}: ${run.label}`
    : t('{pose} with {name}').replace('{pose}', run.label).replace('{name}', run.members.join(', '))
  return <div className="player-prop-execution" style={{ display: 'flex', flexWrap: 'wrap', gap: 5, alignItems: 'center', padding: '4px 0' }}>
    <span>{title} · {t(state)}{run.status === 'awaiting_consent' && run.members.length > 1 && run.consents
      ? ` (${Object.entries(run.consents).map(([name, answer]) => `${name} ${answer === 'yes' ? '✓' : '…'}`).join(', ')})` : ''}</span>
    {kind === 'incoming' && run.can_respond && <>
      <button type="button" className="player-chip" disabled={busy}
        onClick={() => perform(() => respondPropAction(run.execution_id, true))}>{t('Accept')}</button>
      <button type="button" className="player-chip" disabled={busy}
        onClick={() => perform(() => respondPropAction(run.execution_id, false))}>{t('Decline')}</button>
    </>}
    {run.can_cancel && <button type="button" className="player-chip" disabled={busy}
      onClick={() => perform(() => cancelPropAction(run.execution_id))}>{t(run.can_resist ? 'Push away' : kind === 'outgoing' ? 'Withdraw' : 'Stop')}</button>}
    {run.status === 'active' && <SceneMeters meters={run.meters} viewer={run.viewer} alt={run.alt} busy={busy}
      onHold={held => perform(() => holdPropActionMeter(run.execution_id, held))}
      onAlt={id => perform(() => setPropActionAlt(run.execution_id, id))} />}
    {run.status === 'sleeping' && <button type="button" className="player-chip" disabled={busy}
      onClick={() => perform(async () => {
        // Existing player wake path; Core clears sleep and semantic bed ownership.
        await apiPost('/play/self/activity', { activity: '' })
        notifyLocalPropActionChange()
      })}>{t('Wake up')}</button>}
  </div>
}

/** Mounted unchanged in web frontend, browser HUD iframe and native HUD iframe.
 *  The chat window mounts it with `showOffers={false}` — only the running
 *  rows; what can be started is the action tree's (ActionsTree.tsx). */
export function PropActionsPanel({ partner, showOffers = true, showState = true, leading }: {
  partner?: string
  showOffers?: boolean
  showState?: boolean
  leading?: ReactNode
}) {
  const { t } = useI18n()
  const { data, error, refresh } = usePropActions()
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const perform = async (operation: () => Promise<unknown>) => {
    if (busy) return
    setBusy(true)
    setNote('')
    try {
      // An answer that came too late for the run (it failed) is no HTTP error: the result says why.
      const result = await operation() as Partial<PropActionResult> | undefined
      if (result?.status === 'failed') setNote(propActionReason(result.reason || '', t, result.reason_text))
    } catch (e) { setNote(propActionErrorText(e, t)) }
    finally { await refresh(); setBusy(false) }
  }
  const ownRuns = (runs: PropActionExecution[]) => partner
    ? runs.filter(run => run.actor === partner || run.members.includes(partner)) : runs
  const hasOffers = showOffers && data?.offers.some(offer => !partner || (offer.required_partner && offer.available_targets.some(choice => choice.partner === partner)))
  const groups = data && showState ? [
    ['incoming', ownRuns(data.state.incoming)], ['outgoing', ownRuns(data.state.outgoing)],
    ['current', ownRuns(data.state.current)],
  ] as const : []
  // Finished runs are not listed: the room's storyteller line already told the player.
  if (!note && !error && !leading && !hasOffers && !groups.some(([, runs]) => runs.length)) return null
  const heading = leading ? t('Actions') : t('Furniture actions')
  return <section aria-label={heading} style={{ flex: '0 0 auto', maxHeight: 230, overflow: 'auto', padding: 6, fontSize: '0.85em', borderTop: '1px solid var(--border, #30363d)' }}>
    <strong>{heading}</strong>
    {error != null && <div role="alert">{error instanceof Error ? error.message : String(error)}</div>}
    {note && <div role="alert">{note}</div>}
    {groups.map(([kind, runs]) => runs.map(run => <PropActionExecutionRow key={`${kind}:${run.execution_id}`}
      run={run} kind={kind} busy={busy} perform={operation => { void perform(operation) }} />))}
    {showOffers && (data || leading) && <PropActionOffers offers={data?.offers ?? []} partner={partner} busy={busy || error != null} leading={leading}
      onPick={(offer, selectedPartner, consent, members) => { void perform(() => requestPropAction(offer.action_id, offer.target, offer.definition_revision,
        members ?? (selectedPartner ? [selectedPartner] : []), consent)) }} />}
  </section>
}
