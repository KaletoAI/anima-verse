import { useCallback, useEffect, useState } from 'react'
import { Field } from '@anima/player-ui'
import { ConfirmDialog } from '@anima/player-ui'
import { DetailToolbar } from '../../components/DetailToolbar'
import { useI18n } from '../../i18n/I18nProvider'
import { HiddenHere, VariantMark } from '../../components/VariantMark'
import { apiDelete, apiGet, apiPost, apiPut } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { useUnsavedGuard } from '../../lib/useDraft'
import { markOf, useVariantMarks } from '../../lib/variantMarks'

/**
 * Paket 3 lights in Game-Admin (contract § C3 "Lights v24", § A9c): the light object of a light WITHOUT a model —
 * a room light (`rooms[].layout.lights`) or a world light (`/world/world-lights`) — and the per-location lit
 * windows (`map3d.window_glow`). The server checks every value (`light_spec`, `window_glow`); the inputs keep to
 * the same limits.
 */
export interface FreeLight {
  color: string
  intensity: number
  range_m: number
  flicker?: 'none' | 'candle' | 'fire' | 'neon' | 'pulse' | 'buzz'
  when?: 'always' | 'night'
  glow_m?: number
  kind?: 'omni' | 'spot'
  dir_deg?: number
  pitch_deg?: number
  cone_deg?: number
}

export interface RoomLight extends FreeLight {
  id?: string
  at: [number, number]
  height_m: number
  label?: string
}

export interface WorldLight {
  id: string
  x: number
  z: number
  height_m: number
  label?: string
  light: FreeLight
}

export interface WindowGlow {
  fraction?: number
  palette?: string | string[]
  strength?: number
  seed?: number
}

const NEW_LIGHT: FreeLight = { color: '#ffd9a0', intensity: 6, range_m: 10, flicker: 'none', when: 'night', glow_m: 0 }

const NEW_WORLD_LIGHT: WorldLight = { id: '', x: 0, z: 0, height_m: 4, light: NEW_LIGHT }

const differs = (a: unknown, b: unknown) => JSON.stringify(a) !== JSON.stringify(b)

function NumberInput({ value, min, max, step, onChange, label }: {
  value: number; min: number; max: number; step: number; onChange: (v: number) => void; label: string
}) {
  return <input className="ga-input" type="number" aria-label={label} min={min} max={max} step={step} value={value}
    onChange={(e) => { if (e.target.value !== '' && Number.isFinite(e.target.valueAsNumber))
      onChange(Math.min(max, Math.max(min, e.target.valueAsNumber))) }} />
}

/** The fields of one light object; switching to omni drops the spot keys. */
export function LightFields({ light, onChange }: { light: FreeLight; onChange: (next: FreeLight) => void }) {
  const { t } = useI18n()
  const set = (patch: Partial<FreeLight>) => onChange({ ...light, ...patch })
  return <>
    <div className="ga-form-row">
      <Field label={t('Color')}><input type="color" value={light.color} onChange={(e) => set({ color: e.target.value })} /></Field>
      <Field label={t('Intensity')}><NumberInput label={t('Intensity')} value={light.intensity} min={0.05} max={100} step={0.05} onChange={(v) => set({ intensity: v })} /></Field>
      <Field label={t('Range (m)')}><NumberInput label={t('Range (m)')} value={light.range_m} min={0.5} max={40} step={0.1} onChange={(v) => set({ range_m: v })} /></Field>
      <Field label={t('Halo size (m)')}><NumberInput label={t('Halo size (m)')} value={light.glow_m ?? 0} min={0} max={2} step={0.01} onChange={(v) => set({ glow_m: v })} /></Field>
    </div>
    <div className="ga-form-row">
      <Field label={t('Flicker')}><select className="ga-input" value={light.flicker ?? 'none'}
        onChange={(e) => set({ flicker: e.target.value as FreeLight['flicker'] })}>
        <option value="none">{t('None')}</option><option value="candle">{t('Candle')}</option><option value="fire">{t('Fire')}</option>
        <option value="neon">{t('Neon')}</option><option value="pulse">{t('Pulse')}</option><option value="buzz">{t('Failing tube')}</option>
      </select></Field>
      <Field label={t('When')}><select className="ga-input" value={light.when ?? 'always'}
        onChange={(e) => set({ when: e.target.value as FreeLight['when'] })}>
        <option value="always">{t('Always')}</option><option value="night">{t('Night')}</option>
      </select></Field>
      <Field label={t('Kind')}><select className="ga-input" value={light.kind ?? 'omni'}
        onChange={(e) => {
          if (e.target.value === 'spot') set({ kind: 'spot', dir_deg: light.dir_deg ?? 0, pitch_deg: light.pitch_deg ?? -90, cone_deg: light.cone_deg ?? 60 })
          else onChange({ ...light, kind: 'omni', dir_deg: undefined, pitch_deg: undefined, cone_deg: undefined })
        }}>
        <option value="omni">{t('All around')}</option><option value="spot">{t('Spot')}</option>
      </select></Field>
    </div>
    {light.kind === 'spot' && <div className="ga-form-row">
      <Field label={t('Direction (°)')}><NumberInput label={t('Direction (°)')} value={light.dir_deg ?? 0} min={0} max={359} step={1} onChange={(v) => set({ dir_deg: v })} /></Field>
      <Field label={t('Pitch (°)')}><NumberInput label={t('Pitch (°)')} value={light.pitch_deg ?? -90} min={-90} max={90} step={1} onChange={(v) => set({ pitch_deg: v })} /></Field>
      <Field label={t('Cone (°)')}><NumberInput label={t('Cone (°)')} value={light.cone_deg ?? 60} min={10} max={120} step={1} onChange={(v) => set({ cone_deg: v })} /></Field>
    </div>}
  </>
}

/** `map3d.window_glow`: unset = the hull style's value (or dark windows); share 0 = a dark building. */
export function WindowGlowEditor({ value, onChange }: { value: WindowGlow | undefined; onChange: (next: WindowGlow | undefined) => void }) {
  const { t } = useI18n()
  const own = value !== undefined
  const palette = typeof value?.palette === 'string' ? value.palette : value?.palette ? 'custom' : 'warm'
  return <section>
    <div className="ga-form-section-label">{t('Lit windows at night')}</div>
    <label className="ga-form-check"><input type="checkbox" checked={own}
      onChange={(e) => onChange(e.target.checked ? { fraction: 0.4, palette: 'warm' } : undefined)} />
      <span>{t('Own value for this building (else the hull style decides)')}</span></label>
    {own && <div className="ga-form-row">
      <Field label={t('Share lit')}><input type="range" min={0} max={100} step={1} aria-label={t('Share lit')}
        value={Math.round((value?.fraction ?? 0) * 100)}
        onChange={(e) => onChange({ ...value, fraction: Number(e.target.value) / 100 })} />
        <span>{Math.round((value?.fraction ?? 0) * 100)} %</span></Field>
      <Field label={t('Colours')}><select className="ga-input" value={palette}
        onChange={(e) => onChange({ ...value, palette: e.target.value === 'custom' ? ['#ffd59e'] : e.target.value })}>
        <option value="warm">{t('Warm')}</option><option value="cold">{t('Cold')}</option><option value="colorful">{t('Colorful')}</option>
        {palette === 'custom' && <option value="custom">{t('Custom')}</option>}
      </select></Field>
      <Field label={t('Strength')}><NumberInput label={t('Strength')} value={value?.strength ?? 1.5} min={0} max={8} step={0.1}
        onChange={(v) => onChange({ ...value, strength: v })} /></Field>
      <Field label={t('Pattern')} hint={t('Another number lights other windows.')}>
        <input className="ga-input" type="number" min={0} step={1} aria-label={t('Pattern')} value={value?.seed ?? ''}
          placeholder={t('auto')}
          onChange={(e) => { const next = { ...value }
            if (e.target.value === '' || !Number.isInteger(e.target.valueAsNumber) || e.target.valueAsNumber < 0) delete next.seed
            else next.seed = e.target.valueAsNumber
            onChange(next) }} /></Field>
    </div>}
    <p className="ga-hint">{t('Windows glow only at night and only on hulls built since the lights update — rebuild an older hull once.')}</p>
  </section>
}

/** `rooms[].layout.lights`: lights without a model in one room (metres from the room's min corner; on the ground the location frame). */
export function RoomLightsEditor({ lights, onChange }: { lights: RoomLight[]; onChange: (next: RoomLight[]) => void }) {
  const { t } = useI18n()
  const edit = (i: number, next: RoomLight) => onChange(lights.map((l, j) => (j === i ? next : l)))
  return <section>
    <div className="ga-form-section-label">{t('Lights without a model')} ({lights.length})</div>
    <p className="ga-hint">{t('Position in metres from the room corner (on the ground: from the location centre), height above the floor. Saved with Save.')}</p>
    {lights.map((light, i) => <fieldset key={light.id || i} className="ga-atm-section">
      <legend>{light.label || light.id || t('New light')}{' '}
        <button type="button" className="ga-btn ga-btn-xs" onClick={() => onChange(lights.filter((_, j) => j !== i))}>{t('Remove')}</button></legend>
      <div className="ga-form-row">
        <Field label={t('Label')}><input className="ga-input" value={light.label || ''} maxLength={60}
          onChange={(e) => edit(i, { ...light, label: e.target.value })} /></Field>
        <Field label="x (m)"><NumberInput label="x" value={light.at[0]} min={-500} max={500} step={0.1} onChange={(v) => edit(i, { ...light, at: [v, light.at[1]] })} /></Field>
        <Field label="z (m)"><NumberInput label="z" value={light.at[1]} min={-500} max={500} step={0.1} onChange={(v) => edit(i, { ...light, at: [light.at[0], v] })} /></Field>
        <Field label={t('Height (m)')}><NumberInput label={t('Height (m)')} value={light.height_m} min={-5} max={60} step={0.1} onChange={(v) => edit(i, { ...light, height_m: v })} /></Field>
      </div>
      <LightFields light={light} onChange={(next) => edit(i, { ...light, ...next } as RoomLight)} />
    </fieldset>)}
    <button type="button" className="ga-btn ga-btn-sm" disabled={lights.length >= 40}
      onClick={() => onChange([...lights, { ...NEW_LIGHT, at: [0, 0], height_m: 2.5 }])}>+ {t('Add light')}</button>
  </section>
}

/** The world lights (§ A9c): each has its own Save. */
export function WorldLightsPanel() {
  const { t } = useI18n()
  const marks = useVariantMarks()
  const { toast } = useToast()
  const [rows, setRows] = useState<WorldLight[] | null>(null)
  const [drafts, setDrafts] = useState<Record<string, WorldLight>>({})
  const [creating, setCreating] = useState<WorldLight | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  /** The light being stored (`NEW` = the one being created). */
  const NEW = ''
  const [busy, setBusy] = useState<string | null>(null)
  const isEdited = (row: WorldLight) => drafts[row.id] !== undefined && differs(drafts[row.id], row)
  useUnsavedGuard((rows ?? []).some(isEdited) || (creating !== null && differs(creating, NEW_WORLD_LIGHT)))
  /** Drops one light's draft; the drafts of the others survive its save. */
  const dropDraft = (id: string) => setDrafts((cur) => { const next = { ...cur }; delete next[id]; return next })
  const load = useCallback(async () => {
    try {
      const data = await apiGet<{ world_lights: WorldLight[] }>('/world/world-lights')
      setRows(data.world_lights)
    } catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') }
  }, [t, toast])
  useEffect(() => { void load() }, [load])
  const body = (w: WorldLight) => ({ x: w.x, z: w.z, height_m: w.height_m, label: w.label || '', light: w.light })
  const saveRow = async (w: WorldLight) => {
    setBusy(w.id)
    try { await apiPut(`/world/world-lights/${encodeURIComponent(w.id)}`, body(w)); toast(t('Saved')); await load()
      setDrafts((cur) => { if (cur[w.id] !== w) return cur; const next = { ...cur }; delete next[w.id]; return next }) }
    catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') } finally { setBusy(null) }
  }
  const create = async (w: WorldLight) => {
    setBusy(NEW)
    try { await apiPost('/world/world-lights', body(w)); toast(t('Saved')); setCreating(null); await load() }
    catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') } finally { setBusy(null) }
  }
  const remove = async (id: string) => {
    setConfirmDelete(null)
    try { await apiDelete(`/world/world-lights/${encodeURIComponent(id)}`); toast(t('Removed')); dropDraft(id); await load() }
    catch (e) { toast(t('Error') + ': ' + (e as Error).message, 'error') }
  }
  const form = (w: WorldLight, onEdit: (next: WorldLight) => void) => <>
    <div className="ga-form-row">
      <Field label={t('Label')}><input className="ga-input" value={w.label || ''} maxLength={60} onChange={(e) => onEdit({ ...w, label: e.target.value })} /></Field>
      <Field label="x (m)"><NumberInput label="x" value={w.x} min={-100000} max={100000} step={0.5} onChange={(v) => onEdit({ ...w, x: v })} /></Field>
      <Field label="z (m)"><NumberInput label="z" value={w.z} min={-100000} max={100000} step={0.5} onChange={(v) => onEdit({ ...w, z: v })} /></Field>
      <Field label={t('Height (m)')}><NumberInput label={t('Height (m)')} value={w.height_m} min={-5} max={60} step={0.1} onChange={(v) => onEdit({ ...w, height_m: v })} /></Field>
    </div>
    <LightFields light={w.light} onChange={(light) => onEdit({ ...w, light })} />
  </>
  if (!rows) return <div>{t('Loading…')}</div>
  return <section>
    <div className="ga-form-section-label">{t('World lights')} ({rows.length})</div>
    <p className="ga-hint">{t('Lights on the world map without a model (world metres; height above the ground). Every light has its own Save.')}</p>
    <HiddenHere kinds={['world_light']} />
    <ConfirmDialog open={confirmDelete !== null} title={t('Remove this light?')} message={confirmDelete || ''}
      confirmLabel={t('Remove')} danger onConfirm={() => { if (confirmDelete) void remove(confirmDelete) }} onClose={() => setConfirmDelete(null)} />
    {rows.map((row) => {
      const d = drafts[row.id] ?? row
      const dirty = isEdited(row)
      return <fieldset key={row.id} className="ga-atm-section">
        <legend>{row.label || row.id} <VariantMark mark={markOf(marks, 'world_light', row.id)} /></legend>
        {form(d, (next) => setDrafts((cur) => ({ ...cur, [row.id]: next })))}
        <DetailToolbar inline dirty={dirty} saving={busy === row.id} onSave={() => { void saveRow(d) }} onDiscard={() => dropDraft(row.id)}
          deleteLabel={t('Remove')} onDelete={() => setConfirmDelete(row.id)} />
      </fieldset>
    })}
    {creating ? <fieldset className="ga-atm-section">
      <legend>{t('New light')}</legend>
      {form(creating, setCreating)}
      <DetailToolbar inline saveKind="create" dirty={differs(creating, NEW_WORLD_LIGHT) || undefined} saving={busy === NEW}
        onSave={() => { void create(creating) }} onCancel={() => setCreating(null)} />
    </fieldset> : <button type="button" className="ga-btn ga-btn-sm"
      onClick={() => setCreating(NEW_WORLD_LIGHT)}>+ {t('Add world light')}</button>}
  </section>
}
