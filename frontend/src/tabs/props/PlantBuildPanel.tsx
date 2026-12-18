import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { exportGlb, seedFromDescription, stampVariants, uploadGlb, variantIndexOf } from './generatorUpload'
import {
  PLANT_MARKER, PLANT_PRESETS, PLANT_SEASONS, buildPlant, inferPlantPreset, plantPresetDef,
  type PlantParams, type PlantPreset, type PlantSeason,
} from './plantGenerator'

const SEASON_TAGS: { tag: string; season: PlantSeason }[] = [
  { tag: 'Spring', season: 'spring' },
  { tag: 'Summer', season: 'summer' },
  { tag: 'Autumn', season: 'autumn' },
  { tag: 'Winter', season: 'winter' },
]

export function PlantBuildPanel({ propId, propHint, propSway, variantDescription, prepareBase, onBuilt }: {
  propId: string
  propHint: string
  /** The prop's saved sway factor: a new prop is created with 0 (furniture
   *  stands still), so a plant build opts it in to its ground's wind. */
  propSway: number
  variantDescription?: string
  prepareBase: (label: string) => Promise<string | null>
  onBuilt: () => Promise<void>
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const initial = plantPresetDef(inferPlantPreset(`${propHint} ${variantDescription || ''}`))
  const [preset, setPreset] = useState<PlantPreset>(initial.id)
  const [seed, setSeed] = useState(() => seedFromDescription(variantDescription) ?? 17)
  const [size, setSize] = useState(initial.defaultSize)
  const [density, setDensity] = useState(0.6)
  const [season, setSeason] = useState<PlantSeason>('default')
  const [leaf, setLeaf] = useState(initial.leaf)
  const [leaf2, setLeaf2] = useState(initial.leaf2)
  const [flower, setFlower] = useState(initial.flower)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [last, setLast] = useState<{ full: number; low: number; note?: string } | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const def = plantPresetDef(preset)
  // A preset brings its own size and colours; the seed stays.
  const onPresetChange = (next: PlantPreset) => {
    const d = plantPresetDef(next)
    setPreset(next)
    setSize(d.defaultSize)
    setLeaf(d.leaf)
    setLeaf2(d.leaf2)
    setFlower(d.flower)
  }

  const params = (seasonOverride: PlantSeason, seedOverride: number): PlantParams => ({
    preset,
    seed: Math.max(0, Math.floor(seedOverride)),
    size_m: Math.max(0.1, Math.min(8, size)),
    density: Math.max(0, Math.min(1, density)),
    leaf_color: leaf,
    leaf_color2: leaf2,
    flower_color: flower,
    season: seasonOverride,
  })

  // Foliage sways: a prop still at 0 (the creation default) is opted in with
  // the default factor 1; an authored factor between 0 and 1 is kept.
  const swayPatch = propSway === 0 ? { sway_factor: 1 } : undefined

  const describe = (p: PlantParams) => {
    const seasonLabel = p.season === 'default' ? '' : `, ${p.season}`
    return `${def.label}${seasonLabel} · seed ${p.seed} ${PLANT_MARKER}`
  }

  /** Build and upload one variant: low BEFORE full, so the server's auto-LOD
   *  job never starts on the full mesh and overwrites the procedural low. */
  const buildInto = async (targetBase: string, p: PlantParams, includeLow: boolean) => {
    const THREE = await import('three')
    const slug = `plant-${p.preset}-s${p.seed}`
    let low = 0
    if (includeLow) {
      setStatus(t('Generating low LOD…'))
      const lowBuilt = buildPlant(THREE, { ...p, low: true })
      try {
        low = lowBuilt.triangles
        const buf = await exportGlb(lowBuilt.group)
        if (!alive.current) return null
        setStatus(t('Uploading low…'))
        await uploadGlb(targetBase, 'low', `${slug}-low.glb`, buf)
      } finally {
        lowBuilt.dispose()
      }
    }
    setStatus(t('Exporting full GLB…'))
    const fullBuilt = buildPlant(THREE, p)
    try {
      const buf = await exportGlb(fullBuilt.group)
      if (!alive.current) return null
      setStatus(t('Uploading full…'))
      await uploadGlb(targetBase, 'full', `${slug}-full.glb`, buf)
      return { full: fullBuilt.triangles, low, dims: fullBuilt.dims }
    } finally {
      fullBuilt.dispose()
    }
  }

  const buildAndUpload = async (includeLow: boolean) => {
    if (busy) return
    setBusy(true)
    setStatus(t('Building…'))
    try {
      const targetBase = await prepareBase(t('Generate procedural plant'))
      if (!targetBase || !alive.current) return
      const p = params(season, seed)
      const res = await buildInto(targetBase, p, includeLow)
      if (!res || !alive.current) return
      await stampVariants(propId, [{ index: variantIndexOf(targetBase), stamp: {
        generator: 'plant', dims: res.dims, description: describe(p), marker: PLANT_MARKER,
      } }], swayPatch)
      setLast({ full: res.full, low: res.low })
      setStatus('')
      await onBuilt()
      toast(t('Saved'))
    } catch (e) {
      if (alive.current) {
        setStatus('')
        toast(`${t('Error')}: ${(e as Error).message}`, 'error')
      }
    } finally {
      if (alive.current) setBusy(false)
    }
  }

  /** The tree builder's batch: four NEW variants, one per season, tagged. */
  const buildFourSeasons = async () => {
    if (busy) return
    setBusy(true)
    setStatus(t('Generating 4 seasons…'))
    try {
      const first = await prepareBase(t('Generate 4 seasons'))
      if (!first || !alive.current) return
      const enc = encodeURIComponent(propId)
      const stamps: Parameters<typeof stampVariants>[1] = []
      let res: { full: number; low: number } | null = null
      for (let i = 0; i < SEASON_TAGS.length; i++) {
        const step = SEASON_TAGS[i]
        setStatus(`${t(step.tag)} (${i + 1}/4)…`)
        const created = await apiPost<{ index: number }>(`/world/props/${enc}/variants`, {})
        // The same seed for all four: one plant through the year.
        const p = params(step.season, seed)
        const built = await buildInto(`/world/props/${enc}/variants/${created.index}`, p, true)
        if (!built || !alive.current) return
        res = built
        stamps.push({ index: created.index, stamp: {
          generator: 'plant', dims: built.dims, description: describe(p), marker: PLANT_MARKER, seasons: [step.tag],
        } })
      }
      await stampVariants(propId, stamps, swayPatch)
      if (alive.current) {
        setLast(res ? { ...res, note: t('4 season variants added') } : null)
        setStatus('')
        await onBuilt()
        toast(t('Saved'))
      }
    } catch (e) {
      if (alive.current) {
        setStatus('')
        toast(`${t('Error')}: ${(e as Error).message}`, 'error')
      }
    } finally {
      if (alive.current) setBusy(false)
    }
  }

  const field = { display: 'flex', alignItems: 'center', gap: 4 } as const
  return (
    <section className="ga-form" style={{ gap: 8 }}>
      <div className="ga-form-section-label">{t('Procedural plant')}</div>
      <p className="ga-hint">
        {t('Builds bushes, shrubs, ferns, flower, grass and reed clumps from stems and alpha-cut leaf cards in the browser and uploads a full and a low GLB into this variant. Foliage sways in the wind of its ground.')}
      </p>
      <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <label style={field}>
          <span className="ga-hint">{t('Preset')}</span>
          <select className="ga-input" value={preset} disabled={busy}
            onChange={(e) => onPresetChange(e.target.value as PlantPreset)}>
            {PLANT_PRESETS.map((p) => <option key={p.id} value={p.id}>{t(p.label)}</option>)}
          </select>
        </label>
        <label style={field}>
          <span className="ga-hint">{t('Seed')}</span>
          <input className="ga-input" type="number" style={{ width: 80 }} value={seed}
            onChange={(e) => setSeed(Number(e.target.value) || 0)} />
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
            onClick={() => setSeed(Math.floor(Math.random() * 100000))} title={t('Random seed')}>🎲</button>
        </label>
        <label style={field}>
          <span className="ga-hint">{t('Height (m)')}</span>
          <input className="ga-input" type="number" step={0.05} min={0.1} max={8} style={{ width: 72 }} value={size}
            onChange={(e) => setSize(Number(e.target.value) || def.defaultSize)} />
        </label>
        <label style={field} title={t('How many leaf cards, blades or fronds (0 = sparse, 1 = dense)')}>
          <span className="ga-hint">{t('Fullness')}</span>
          <input className="ga-input" type="number" step={0.05} min={0} max={1} style={{ width: 66 }} value={density}
            onChange={(e) => setDensity(Math.max(0, Math.min(1, Number(e.target.value) || 0)))} />
        </label>
        <label style={field}>
          <span className="ga-hint">{t('Season / look')}</span>
          <select className="ga-input" value={season} disabled={busy}
            onChange={(e) => setSeason(e.target.value as PlantSeason)}>
            {PLANT_SEASONS.map((s) => <option key={s.id} value={s.id}>{t(s.label)}</option>)}
          </select>
        </label>
      </div>
      <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <label style={field}>
          <span className="ga-hint">{t('Leaf colour')}</span>
          <input type="color" value={leaf} disabled={busy} onChange={(e) => setLeaf(e.target.value)} />
        </label>
        <label style={field} title={t('Second leaf colour: young leaves, tips and the lit side')}>
          <span className="ga-hint">{t('Leaf colour 2')}</span>
          <input type="color" value={leaf2} disabled={busy} onChange={(e) => setLeaf2(e.target.value)} />
        </label>
        {def.usesFlowerColour && (
          <label style={field} title={t('Flowers, grass plumes or cattail heads')}>
            <span className="ga-hint">{t('Flower colour')}</span>
            <input type="color" value={flower} disabled={busy} onChange={(e) => setFlower(e.target.value)} />
          </label>
        )}
      </div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => { void buildAndUpload(true) }}>
          🌿 {busy ? (status || t('Building…')) : t('Build full + low')}
        </button>
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => { void buildAndUpload(false) }}>
          {t('Build full only')}
        </button>
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => { void buildFourSeasons() }}
          title={t('Appends 4 new variants (Spring, Summer, Autumn, Winter) with full + low GLBs and season tags.')}>
          🗓 {t('Build 4 seasons')}
        </button>
        {last ? (
          <span className="ga-hint">
            full {last.full.toLocaleString()} tris
            {last.low > 0 ? `, low ${last.low.toLocaleString()} tris` : ''}
            {last.note ? ` · ${last.note}` : ''}
          </span>
        ) : null}
      </div>
    </section>
  )
}
