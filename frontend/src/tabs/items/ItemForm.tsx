import { useEffect, useMemo, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { ApiError, apiGet, apiPost } from '../../lib/api'
import { Field } from '@anima/player-ui'
import { EffectsEditor } from '../../components/EffectsEditor'
import { MESH_MODE_LABELS, meshModeOf } from '../characters/figureModel'
import {
  CATEGORIES,
  RARITIES,
  VALID_PIECE_SLOTS,
  type Category,
  type ConditionOption,
  type DraftItem,
  type Item,
  type Rarity,
} from './itemsModel'
import { PartFields } from './PartFields'
import { PartLinkFields } from './PartLinkFields'

function MotionDampingInput({ value, onCommit }: { value: number; onCommit: (value: number) => void }) {
  const [text, setText] = useState(String(value))
  useEffect(() => setText(String(value)), [value])
  return <input className="ga-input" type="number" min={0} max={1} step="any"
    value={text} onChange={e => setText(e.target.value)} onBlur={() => {
      const parsed = Number(text)
      if (text.trim() && Number.isFinite(parsed) && parsed >= 0 && parsed <= 1) {
        onCommit(parsed)
        setText(String(parsed))
      } else {
        setText(String(value))
      }
    }} />
}

// Which clothing slots the "Body shape under this piece" controls apply to —
// read from the loaded packages on the server, never hardcoded here.
interface BodyUnderPiece {
  exposed_detail_slots: string[]
  lift_defaults: Record<string, number>
  motion_damping_slots: string[]
  /** Slots a package's part or channel needs free for a contact clip → `outfit_piece.open_below`. */
  contact_free_slots: string[]
}
const NO_BODY_UNDER_PIECE: BodyUnderPiece = { exposed_detail_slots: [], lift_defaults: {}, motion_damping_slots: [], contact_free_slots: [] }
let bodyUnderPiece: Promise<BodyUnderPiece> | null = null
function loadBodyUnderPiece(): Promise<BodyUnderPiece> {
  bodyUnderPiece ??= apiGet<Partial<BodyUnderPiece>>('/inventory/body-under-piece')
    .then(r => ({
      exposed_detail_slots: r.exposed_detail_slots ?? [],
      lift_defaults: r.lift_defaults ?? {},
      motion_damping_slots: r.motion_damping_slots ?? [],
      contact_free_slots: r.contact_free_slots ?? [],
    }))
    .catch(() => { bodyUnderPiece = null; return NO_BODY_UNDER_PIECE })
  return bodyUnderPiece
}

/** The lift a piece gets without a value of its own: the largest slot
 *  default among the slots it fully covers, else half of the largest among
 *  the slots it partially covers (same rule as the server). */
function defaultLift(draft: Pick<DraftItem, 'slots' | 'covers' | 'partially_covers'>, defaults: Record<string, number>): number | null {
  const pick = (slots: string[]) => slots.filter(s => s in defaults).map(s => defaults[s])
  const full = pick([...draft.slots, ...draft.covers])
  if (full.length) return Math.max(...full)
  const partial = pick(draft.partially_covers)
  return partial.length ? Math.max(...partial) / 2 : null
}

function LiftInput({ value, fallback, onCommit }: { value: number | null; fallback: number; onCommit: (value: number | null) => void }) {
  const { t } = useI18n()
  const [text, setText] = useState(value == null ? '' : String(value))
  useEffect(() => setText(value == null ? '' : String(value)), [value])
  return (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      <input type="range" min={0} max={1} step={0.05} style={{ flex: 1 }}
        value={value ?? fallback} onChange={e => onCommit(Number(e.target.value))} />
      <input className="ga-input" type="number" min={0} max={1} step="any" style={{ width: 90 }}
        placeholder={String(fallback)} value={text} onChange={e => setText(e.target.value)} onBlur={() => {
          const parsed = Number(text)
          if (!text.trim()) onCommit(null)
          else if (Number.isFinite(parsed) && parsed >= 0 && parsed <= 1) { onCommit(parsed); setText(String(parsed)) }
          else setText(value == null ? '' : String(value))
        }} />
      <button type="button" className="ga-btn ga-btn-sm" disabled={value == null}
        onClick={() => onCommit(null)}>{t('Slot default')}</button>
    </div>
  )
}

/** "Body shape under this piece": how the body under a worn piece behaves
 *  in 3D — detail shown through, motion damping and lift. Each control
 *  appears only for pieces in the clothing slots it applies to. */
function BodyUnderPieceFields({ draft, onUpdate }: {
  draft: DraftItem
  onUpdate: <K extends keyof DraftItem>(key: K, value: DraftItem[K]) => void
}) {
  const { t } = useI18n()
  const [info, setInfo] = useState<BodyUnderPiece>(NO_BODY_UNDER_PIECE)
  useEffect(() => { let live = true; loadBodyUnderPiece().then(r => { if (live) setInfo(r) }); return () => { live = false } }, [])
  const covering = new Set([...draft.slots, ...draft.covers, ...draft.partially_covers])
  const showsDetail = info.exposed_detail_slots.some(slot => covering.has(slot))
  const showsDamping = info.motion_damping_slots.some(slot => covering.has(slot))
  // Open below: only a piece that sits on or covers a slot a contact clip needs free.
  const showsOpenBelow = info.contact_free_slots.some(slot => draft.slots.includes(slot) || draft.covers.includes(slot))
  const liftDefault = defaultLift(draft, info.lift_defaults)
  if (!showsDetail && !showsDamping && !showsOpenBelow && liftDefault == null) return null
  return (
    <div className="ga-fieldset">
      <div className="ga-fieldset-title">{t('Body shape under this piece')}</div>
      {showsDetail && <Field label={t('Body detail')}
        hint={t("Base-body characters only. By default a body detail under this piece is left out of the 3D model; tick it for sheer pieces the detail shows through. Changing it rebuilds the wearers' outfit models; 2D images stay unchanged.")}>
        <label className="ga-form-check" style={{ marginTop: 6 }}>
          <input type="checkbox" checked={draft.exposed_detail}
            onChange={(e) => onUpdate('exposed_detail', e.target.checked)} />
          {t('Shows detail through (sheer)')}
        </label>
      </Field>}
      {showsOpenBelow && <Field label={t('Open below')}
        hint={t('A skirt, a dress or a kilt: the piece leaves the body free below, so it does not block a two-person contact action. A closed piece (trousers, shorts, underwear) blocks it until it is taken off. No model rebuild.')}>
        <label className="ga-form-check" style={{ marginTop: 6 }}>
          <input type="checkbox" checked={draft.open_below}
            onChange={(e) => onUpdate('open_below', e.target.checked)} />
          {t('Open below (skirt, dress)')}
        </label>
      </Field>}
      {showsDamping && <Field label={t('Motion damping')}
        hint={t('How much this piece holds the body under it in 3D motion: 0 stops the motion, 1 leaves it unchanged. Scales bounce, swing limit, follow-through and spill; several pieces multiply. A garment-template piece of leather (no jacket or cape) always holds it completely.')}>
        <MotionDampingInput value={draft.motion_damping}
          onCommit={value => onUpdate('motion_damping', value)} />
      </Field>}
      {liftDefault != null && <Field label={t('Lift')}
        hint={t('How much this piece lifts the body under it in 3D: 0 none, 1 fully (no sag, rest angle raised to its limit). Empty uses the slot default shown; a partial cover counts half; the strongest worn piece wins. Takes effect without a model rebuild. A garment-template top without cups or a dress with a lift above 0 instead shapes the chest under it like a push-up or corset (lifted and gathered, sag reduced, no raised rest angle); every template piece over the chest in the worn set drapes over the shaped chest, and a changed lift re-drapes them with the next Build (the previous drape stays shown until then). A top with cups lifts with the push-up of its cups instead and shapes nothing. A male character never gets the chest shaping.')}>
        <LiftInput value={draft.lift} fallback={liftDefault} onCommit={value => onUpdate('lift', value)} />
      </Field>}
    </div>
  )
}

/** "Description (back)" of an outfit piece: optional, quoted by the back and side renders of its 3D figure
 *  instead of the front text. "Suggest" asks the LLM for a proposal from the front text as it stands in the form
 *  and puts it into the field WITHOUT saving — the user edits it and saves the item. */
function BackTextField({ draft, onUpdate }: {
  draft: DraftItem
  onUpdate: <K extends keyof DraftItem>(key: K, value: DraftItem[K]) => void
}) {
  const { t } = useI18n()
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const front = draft.prompt_fragment.trim()
  useEffect(() => setNote(''), [draft.id])
  const runSuggest = () => {
    setBusy(true)
    setNote('')
    apiPost<{ text: string; changed: boolean }>('/inventory/items/suggest-back-text',
      { prompt_fragment: front, name: draft.name })
      .then(r => {
        if (r.changed && r.text) {
          onUpdate('prompt_fragment_back', r.text)
          setNote(t('Suggestion filled in — check it and save the item.'))
        } else {
          setNote(t('The front text needs no change for the back — the field can stay empty.'))
        }
      })
      .catch(e => setNote(e instanceof ApiError && e.status === 400
        ? t('Fill in the description (front) first.')
        : t('No suggestion: the LLM failed or is not routed.')))
      .finally(() => setBusy(false))
  }
  return (
    <Field label={t('Description (back)')}
      hint={t('Optional. Used instead of the front text when the 3D figure is rendered from behind or from the side. Leave out what only the front shows (neckline, front buttons) and scene words. Empty: the front text is used.')}>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <input
          className="ga-input"
          style={{ flex: 1 }}
          value={draft.prompt_fragment_back}
          placeholder={front || t("e.g. 'black leather jacket, slim fit'")}
          onChange={(e) => onUpdate('prompt_fragment_back', e.target.value)}
        />
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy || !front} onClick={runSuggest}
          title={t('Ask the LLM for a back description of the front text. Nothing is saved.')}>
          {busy ? t('Suggesting…') : t('Suggest')}
        </button>
      </div>
      {note && <span className="ga-form-hint" style={{ display: 'block', marginTop: 4 }}>{note}</span>}
    </Field>
  )
}

interface TagPickerProps {
  options: string[]
  values: string[]
  onToggle: (value: string) => void
  allowFreeform?: boolean
}

function TagPicker({ options, values, onToggle, allowFreeform }: TagPickerProps) {
  const { t } = useI18n()
  const [draft, setDraft] = useState('')
  const remaining = options.filter((o) => !values.includes(o))
  return (
    <div className="ga-tags-row">
      {values.map((v) => (
        <button key={v} type="button" className="ga-tag-pill" onClick={() => onToggle(v)} title={t('Remove')}>
          {v} ×
        </button>
      ))}
      <select
        className="ga-input"
        style={{ width: 'auto', fontSize: 11, padding: '2px 6px' }}
        value=""
        onChange={(e) => {
          if (e.target.value) onToggle(e.target.value)
        }}
      >
        <option value="">+ {t('add')}</option>
        {remaining.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
      {allowFreeform ? (
        <input
          className="ga-input"
          style={{ width: 130, fontSize: 11, padding: '2px 6px' }}
          value={draft}
          placeholder={t('+ new')}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && draft.trim()) {
              onToggle(draft.trim().toLowerCase())
              setDraft('')
            }
          }}
        />
      ) : null}
    </div>
  )
}

interface OutfitPieceFieldsProps {
  outfitTypes: string[]
  slots: string[]
  covers: string[]
  partiallyCovers: string[]
  outfitTypeOptions: string[]
  onToggleListItem: (key: 'outfit_types' | 'slots' | 'covers' | 'partially_covers', value: string) => void
}

function OutfitPieceFields({
  outfitTypes,
  slots,
  covers,
  partiallyCovers,
  outfitTypeOptions,
  onToggleListItem,
}: OutfitPieceFieldsProps) {
  const { t } = useI18n()
  return (
    <div className="ga-section">
      <div className="ga-form-section-label">{t('Outfit piece')}</div>
      <Field label={t('Outfit types')}>
        <TagPicker
          options={outfitTypeOptions}
          values={outfitTypes}
          onToggle={(v) => onToggleListItem('outfit_types', v)}
          allowFreeform
        />
      </Field>
      <Field label={t('Slots')} hint={t('Single-slot items wear one slot. Multi-slot items (dress, jumpsuit, thigh-highs) wear several.')}>
        <TagPicker
          options={VALID_PIECE_SLOTS}
          values={slots}
          onToggle={(v) => onToggleListItem('slots', v)}
        />
      </Field>
      <Field label={t('Fully covers')}>
        <TagPicker
          options={VALID_PIECE_SLOTS}
          values={covers}
          onToggle={(v) => onToggleListItem('covers', v)}
        />
      </Field>
      <Field label={t('Partially covers')}>
        <TagPicker
          options={VALID_PIECE_SLOTS}
          values={partiallyCovers}
          onToggle={(v) => onToggleListItem('partially_covers', v)}
        />
      </Field>
    </div>
  )
}

function SpellCostEditor({ value, onChange }: {
  value: Record<string, number>
  onChange: (cost: Record<string, number>) => void
}) {
  const { t } = useI18n()
  const [keys, setKeys] = useState<string[]>([])
  const [failed, setFailed] = useState(false)
  const [rows, setRows] = useState(() => Object.entries(value))
  useEffect(() => {
    let active = true
    apiGet<{ keys: string[] }>('/world/stat-keys')
      .then(data => { if (active) setKeys(data.keys) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])
  function update(next: [string, number][]) {
    setRows(next)
    onChange(Object.fromEntries(next.filter(([key]) => key)))
  }
  return <Field label={t('Spell cost')} hint={t('Deducted from the caster on every attempt, including failed casts.')}>
    {failed && <p role="alert">{t('Could not load stat keys.')}</p>}
    {rows.map(([stat, amount], index) => <div className="ga-form-row" key={index}>
      <select className="ga-input" aria-label={t('Stat')} value={stat}
        onChange={e => update(rows.map((row, i) => i === index ? [e.target.value, amount] : row))}>
        <option value="">{t('Select stat')}</option>
        {stat && !keys.includes(stat) && <option value={stat}>{stat}</option>}
        {keys.filter(key => key === stat || !rows.some(([used]) => used === key))
          .map(key => <option key={key} value={key}>{key}</option>)}
      </select>
      <input className="ga-input" type="number" min={1} max={100} step={1}
        aria-label={t('Cost amount')} value={amount}
        onChange={e => update(rows.map((row, i) => i === index
          ? [stat, Math.max(1, Math.min(100, Math.trunc(Number(e.target.value) || 1)))] : row))} />
      <button type="button" className="ga-btn ga-btn-sm"
        onClick={() => update(rows.filter((_, i) => i !== index))}>{t('Remove')}</button>
    </div>)}
    <button type="button" className="ga-btn ga-btn-sm"
      onClick={() => update([...rows, ['', 1]])}>{t('Add cost')}</button>
  </Field>
}

function PassiveBonusesEditor({ rows, when, onRows, onWhen }: {
  rows: DraftItem['bonus_rows']
  when: DraftItem['bonus_when']
  onRows: (rows: DraftItem['bonus_rows']) => void
  onWhen: (when: DraftItem['bonus_when']) => void
}) {
  const { t } = useI18n()
  const [keys, setKeys] = useState<string[]>([])
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let active = true
    apiGet<{ keys: string[] }>('/world/stat-keys')
      .then(data => { if (active) setKeys(data.keys) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])
  return <div className="ga-section">
    <div className="ga-form-section-label">{t('Passive bonuses')}</div>
    <Field label={t('Bonus applies')}>
      <select className="ga-input" value={when}
        onChange={e => onWhen(e.target.value as DraftItem['bonus_when'])}>
        <option value="equipped">{t('While equipped')}</option>
        <option value="carried">{t('While carried')}</option>
      </select>
    </Field>
    {failed && <p role="alert">{t('Could not load stat keys.')}</p>}
    {rows.map((row, index) => <div className="ga-form-row" key={index}>
      <select className="ga-input" aria-label={t('Stat')} value={row.stat}
        onChange={e => onRows(rows.map((value, i) => i === index ? { ...row, stat: e.target.value } : value))}>
        <option value="">{t('Select stat')}</option>
        {row.stat && !keys.includes(row.stat) && <option value={row.stat}>{row.stat}</option>}
        {keys.filter(key => key === row.stat || !rows.some(value => value.stat === key))
          .map(key => <option key={key} value={key}>{key}</option>)}
      </select>
      <input className="ga-input" type="number" min={-100} max={100} step={1}
        aria-label={t('Bonus amount')} value={row.amount}
        onChange={e => onRows(rows.map((value, i) => i === index
          ? { ...row, amount: Math.max(-100, Math.min(100, Math.trunc(Number(e.target.value) || 0))) } : value))} />
      <button type="button" className="ga-btn ga-btn-sm"
        onClick={() => onRows(rows.filter((_, i) => i !== index))}>{t('Remove')}</button>
    </div>)}
    <button type="button" className="ga-btn ga-btn-sm"
      onClick={() => onRows([...rows, { stat: keys.find(key => !rows.some(row => row.stat === key)) || '', amount: 0 }])}>
      {t('Add bonus')}
    </button>
  </div>
}

interface SpellFieldsProps {
  extras: Record<string, unknown>
  items: Item[]
  draftId: string
  onUpdateExtra: (key: string, value: unknown) => void
}

function SpellFields({ extras, items, draftId, onUpdateExtra }: SpellFieldsProps) {
  const { t } = useI18n()
  // Other items sorted by name, used by both the effect-item and anchor-item
  // selects. Computed once so the render doesn't sort twice.
  const sortedOtherItems = useMemo(
    () => items.filter((it) => it.id !== draftId).sort((a, b) => (a.name || '').localeCompare(b.name || '')),
    [items, draftId],
  )
  return (
    <div className="ga-section">
      <div className="ga-form-section-label">{t('Spell')}</div>
      <SpellCostEditor key={draftId} value={(extras.cost as Record<string, number>) || {}}
        onChange={cost => onUpdateExtra('cost', cost)} />
      <Field
        label={t('Incantation')}
        hint={t('Trigger phrase the avatar must say in chat. Detected case-insensitively.')}
      >
        <input
          className="ga-input"
          value={(extras.incantation as string) || ''}
          placeholder={t("e.g. 'Heimfaden, zieh mich heim'")}
          onChange={(e) => onUpdateExtra('incantation', e.target.value)}
        />
      </Field>
      <div className="ga-form-row">
        <Field label={t('Mode')} hint={t('force = spell on target. gift = scroll/potion handed over.')}>
          <select
            className="ga-input"
            value={(extras.spell_mode as string) || 'force'}
            onChange={(e) => onUpdateExtra('spell_mode', e.target.value)}
          >
            <option value="force">force</option>
            <option value="gift">gift</option>
          </select>
        </Field>
        <Field label={t('Success chance')} hint={t('0–100. Roll above = fail.')}>
          <input
            type="number"
            className="ga-input"
            style={{ width: 90 }}
            min={0}
            max={100}
            value={(extras.success_chance as number) ?? 100}
            onChange={(e) => onUpdateExtra('success_chance', parseInt(e.target.value, 10) || 0)}
          />
        </Field>
        <Field label={t('Caster keeps spell')} hint={t('On = learned spell (reusable). Off = scroll/potion (consumed).')}>
          <label className="ga-form-check" style={{ marginTop: 6 }}>
            <input
              type="checkbox"
              checked={!!extras.copy_on_give}
              onChange={(e) => onUpdateExtra('copy_on_give', e.target.checked)}
            />
            {t('copy_on_give')}
          </label>
        </Field>
      </div>
      <div className="ga-form-row">
        <Field label={t('Success text')} hint={t('Hint injected into the target NPC prompt on success.')}>
          <textarea
            className="ga-textarea"
            rows={2}
            value={(extras.success_text as string) || ''}
            onChange={(e) => onUpdateExtra('success_text', e.target.value)}
          />
        </Field>
        <Field label={t('Fail text')} hint={t('Hint injected on failure.')}>
          <textarea
            className="ga-textarea"
            rows={2}
            value={(extras.fail_text as string) || ''}
            onChange={(e) => onUpdateExtra('fail_text', e.target.value)}
          />
        </Field>
      </div>
      <div className="ga-form-row">
        <Field label={t('Cast activity')} hint={t('Optional library activity set on the caster after the cast (cooldown).')}>
          <input
            className="ga-input"
            value={(extras.cast_activity as string) || ''}
            placeholder={t("e.g. 'channeling'")}
            onChange={(e) => onUpdateExtra('cast_activity', e.target.value)}
          />
        </Field>
        <Field label={t('Effect item (clone_item_id)')} hint={t('Item handed to the target on success. Defaults to the spell item itself.')}>
          <select
            className="ga-input"
            value={(extras.clone_item_id as string) || ''}
            onChange={(e) => onUpdateExtra('clone_item_id', e.target.value)}
          >
            <option value="">{t('-- spell item itself --')}</option>
            {sortedOtherItems.map((it) => (
              <option key={it.id} value={it.id}>
                {it.name || it.id}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="ga-form-section-label" style={{ marginTop: 12 }}>{t('Anchor teleport')}</div>
      <div className="ga-form-row">
        <Field
          label={t('Anchor item')}
          hint={t('When set, casting teleports to wherever this item currently is (a character carrying it, or a room it lies in). Leave empty for non-teleport spells.')}
        >
          <select
            className="ga-input"
            value={(extras.anchor_item_id as string) || ''}
            onChange={(e) => onUpdateExtra('anchor_item_id', e.target.value)}
          >
            <option value="">{t('-- no anchor (not a teleport) --')}</option>
            {sortedOtherItems.map((it) => (
              <option key={it.id} value={it.id}>
                {it.name || it.id} <span>— {it.category || 'tool'}</span>
              </option>
            ))}
          </select>
        </Field>
        <Field
          label={t('Direction')}
          hint={t('caster: caster jumps to the anchor. anchor_holder: anchor carrier is pulled to the caster (only works if a character carries the anchor).')}
        >
          <select
            className="ga-input"
            value={(extras.teleport_subject as string) || 'caster'}
            onChange={(e) => onUpdateExtra('teleport_subject', e.target.value)}
            disabled={!extras.anchor_item_id}
          >
            <option value="caster">{t('caster → anchor')}</option>
            <option value="anchor_holder">{t('anchor holder → caster')}</option>
          </select>
        </Field>
      </div>
    </div>
  )
}

interface ItemFormProps {
  draft: DraftItem
  items: Item[]
  outfitTypeOptions: string[]
  conditionOptions: ConditionOption[]
  onUpdate: <K extends keyof DraftItem>(key: K, value: DraftItem[K]) => void
  onUpdateExtra: (key: string, value: unknown) => void
  onToggleListItem: (key: 'outfit_types' | 'slots' | 'covers' | 'partially_covers', value: string) => void
  /** Unsaved changes: a part link is made / meshed only after a save (the server writes the host). */
  dirty?: boolean
  /** Re-read the item after the server changed it (a part made for this host). */
  onReload?: () => void
}

export function ItemForm({ draft, items, outfitTypeOptions, conditionOptions, onUpdate, onUpdateExtra, onToggleListItem,
  dirty = false, onReload }: ItemFormProps) {
  const { t } = useI18n()
  const isOutfit = draft.category === 'outfit_piece'
  const isPart = isOutfit && draft.is_part
  const isHost = isOutfit && !draft.is_part && ['necklace', 'choker', 'belt'].includes(draft.jewellery?.kind || '')
  const setPart = (on: boolean) => {
    onUpdate('is_part', on)
    if (on) {
      onUpdate('jewellery', { kind: 'charm', charm: { size_mm: 30, mount: 'flat', flip: false } })
      onUpdate('slots', [])
    } else {
      onUpdate('jewellery', null)
    }
  }
  const isSpell = draft.category === 'spell'
  return (
    <div className="ga-form">
      {!draft.isNew ? (
        <Field label={t('Item ID (read-only)')} hint={t('Permanent identifier — set when the item was created. Used in rules as has_item:{id}.').replace('{id}', draft.id)}>
          <input
            className="ga-input"
            value={draft.id}
            readOnly
            disabled
            style={{ fontFamily: 'monospace', opacity: 0.7 }}
          />
        </Field>
      ) : (
        <Field
          label={t('Item ID')}
          hint={t('Used in rule conditions (e.g. has_item:item_holoprojector). Lowercase letters, digits, underscore. Leave empty to derive it from the name.')}
        >
          <input
            className="ga-input"
            value={draft.id}
            placeholder="item_holoprojector"
            onChange={(e) => onUpdate('id', e.target.value)}
            style={{ fontFamily: 'monospace' }}
          />
        </Field>
      )}
      <div className="ga-form-row">
        <Field label={t('Name')} hint={t('English. Also used as display name.')}>
          <input
            className="ga-input"
            value={draft.name}
            onChange={(e) => onUpdate('name', e.target.value)}
          />
        </Field>
        <Field label={t('Description')}>
          <input
            className="ga-input"
            value={draft.description}
            onChange={(e) => onUpdate('description', e.target.value)}
          />
        </Field>
      </div>

      <div className="ga-form-row">
        <Field label={t('Category')}>
          <select
            className="ga-input"
            value={draft.category}
            onChange={(e) => onUpdate('category', e.target.value as Category)}
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c === 'document' ? t('Document') : c}
              </option>
            ))}
          </select>
        </Field>
        <Field label={t('Rarity')}>
          <select
            className="ga-input"
            value={draft.rarity}
            onChange={(e) => onUpdate('rarity', e.target.value as Rarity)}
          >
            {RARITIES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </Field>
      </div>

      <div className="ga-form-row">
        <Field label={t('Owner')}>
          <input className="ga-input" value={draft.owner} onChange={(e) => onUpdate('owner', e.target.value)} />
        </Field>
        <Field label={t('Pages source')}>
          <input className="ga-input" value={draft.pages_source} onChange={(e) => onUpdate('pages_source', e.target.value)} />
        </Field>
      </div>
      <Field label={t('Flags')}>
        <div className="ga-form-row" style={{ gap: 14 }}>
          <label className="ga-form-check">
            <input type="checkbox" checked={draft.portable} onChange={(e) => onUpdate('portable', e.target.checked)} />
            {t('Portable')}
          </label>
          <label className="ga-form-check">
            <input type="checkbox" checked={draft.stackable} onChange={(e) => onUpdate('stackable', e.target.checked)} />
            {t('Stackable')}
          </label>
          <label className="ga-form-check">
            <input
              type="checkbox"
              checked={draft.transferable}
              onChange={(e) => onUpdate('transferable', e.target.checked)}
            />
            {t('Transferable')}
          </label>
          <label className="ga-form-check">
            <input
              type="checkbox"
              checked={draft.consumable}
              onChange={(e) => onUpdate('consumable', e.target.checked)}
            />
            {t('Consumable')}
          </label>
        </div>
      </Field>

      {isPart ? null : <Field label={t('Image prompt')} help="image_prompt" hint={t('Used to generate the item image.')}>
        <input
          className="ga-input"
          value={draft.image_prompt}
          placeholder={t("e.g. 'silver house key on wooden table, realistic'")}
          onChange={(e) => onUpdate('image_prompt', e.target.value)}
        />
      </Field>}
      <Field label={isOutfit ? t('Description (front)') : t('Prompt fragment')} help="image_prompt" hint={t('Used in the character image when this item is held or worn.')}>
        <input
          className="ga-input"
          value={draft.prompt_fragment}
          placeholder={t("e.g. 'holding a hammer' or 'black leather jacket, slim fit'")}
          onChange={(e) => onUpdate('prompt_fragment', e.target.value)}
        />
      </Field>
      {isOutfit && <BackTextField draft={draft} onUpdate={onUpdate} />}

      {isOutfit && <Field label={t('3D figure')}
        hint={t('How the piece reaches the 3D figure of every humanoid wearer: Own mesh, Shell, Template, Accessory or In the body (the default). 2D images stay unchanged.')}>
        <span className="ga-form-hint" style={{ display: 'block', marginTop: 6 }}>
          {t("Mode: {mode} — set in a wearer's Wardrobe")
            .replace('{mode}', t(MESH_MODE_LABELS[meshModeOf(draft.mesh_mode, draft.slots)]))}
        </span>
        <span className="ga-form-hint" style={{ display: 'block', marginTop: 2 }}>
          {draft.closable ? t("Open / closed: yes — set in a wearer's Wardrobe") : t("Open / closed: no — set in a wearer's Wardrobe")}
        </span>
      </Field>}
      {isOutfit ? (
        <label className="ga-form-check" style={{ marginTop: 4 }}>
          <input type="checkbox" checked={draft.is_part} onChange={(e) => setPart(e.target.checked)} />
          {t('Part (buckle, pendant, charm) — worn through a chain or belt, no slot')}
        </label>
      ) : null}
      {isPart ? <PartFields draft={draft} onUpdate={onUpdate} /> : null}
      {isHost && draft.jewellery ? (
        draft.isNew ? <span className="ga-hint">{t('Save the item first to link parts to it.')}</span> : (
          <PartLinkFields hostId={draft.id} jewellery={draft.jewellery} dirty={dirty}
            onChange={(next) => { onUpdate('jewellery', next); onUpdate('jewellery_dirty', true) }}
            onChanged={() => onReload?.()} />
        )
      ) : null}
      {isOutfit && !isPart ? (
        <OutfitPieceFields
          outfitTypes={draft.outfit_types}
          slots={draft.slots}
          covers={draft.covers}
          partiallyCovers={draft.partially_covers}
          outfitTypeOptions={outfitTypeOptions}
          onToggleListItem={onToggleListItem}
        />
      ) : null}
      {isOutfit && !isPart && <BodyUnderPieceFields draft={draft} onUpdate={onUpdate} />}

      <PassiveBonusesEditor rows={draft.bonus_rows} when={draft.bonus_when}
        onRows={rows => onUpdate('bonus_rows', rows)} onWhen={when => onUpdate('bonus_when', when)} />

      {isSpell ? (
        <SpellFields
          extras={draft.extras}
          items={items}
          draftId={draft.id}
          onUpdateExtra={onUpdateExtra}
        />
      ) : null}

      {draft.consumable || draft.category === 'spell' ? (
        <div className="ga-section">
          <div className="ga-form-section-label">
            {draft.category === 'spell' ? t('Effect on cast') : t('Effect on consume')}
          </div>
          <Field
            label={t('Effects')}
            help="effects_syntax"
            hint={t('Format: "stat_change: +/-value" per line. Click a stat or mood to insert it.')}
          >
            <EffectsEditor value={draft.effects} onChange={(v) => onUpdate('effects', v)} />
          </Field>
          <div className="ga-form-row">
            <Field label={t('Apply condition')} hint={t('Optional. Activates a state tag in the character profile.')}>
              <select
                className="ga-input"
                value={draft.apply_condition}
                onChange={(e) => onUpdate('apply_condition', e.target.value)}
              >
                <option value="">{t('-- none --')}</option>
                {conditionOptions.map((c) => {
                  const icon = c.icon ? `${c.icon} ` : ''
                  const label = c.label ? ` — ${c.label}` : ''
                  return (
                    <option key={c.name} value={c.name}>
                      {icon}
                      {c.name}
                      {label}
                    </option>
                  )
                })}
                {draft.apply_condition &&
                !conditionOptions.some((c) => c.name === draft.apply_condition) ? (
                  <option value={draft.apply_condition}>
                    {draft.apply_condition} {t('(not in conditions)')}
                  </option>
                ) : null}
              </select>
            </Field>
            <Field label={t('Duration in hours')}>
              <input
                type="number"
                className="ga-input"
                style={{ width: 90 }}
                min={1}
                value={draft.condition_duration}
                onChange={(e) => onUpdate('condition_duration', parseInt(e.target.value, 10) || 0)}
              />
            </Field>
          </div>
        </div>
      ) : null}
    </div>
  )
}
