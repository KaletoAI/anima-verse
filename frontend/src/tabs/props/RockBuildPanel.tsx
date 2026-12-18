import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'
import { exportGlb, seedFromDescription, stampVariants, uploadGlb, variantIndexOf } from './generatorUpload'
import {
  ROCK_MARKER, ROCK_PRESETS, buildRock, inferRockPreset, rockPresetDef,
  type RockParams, type RockPreset,
} from './rockGenerator'

export function RockBuildPanel({ propId, propHint, variantDescription, prepareBase, onBuilt }: {
  propId: string
  propHint: string
  variantDescription?: string
  prepareBase: (label: string) => Promise<string | null>
  onBuilt: () => Promise<void>
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const initial = rockPresetDef(inferRockPreset(`${propHint} ${variantDescription || ''}`))
  const [preset, setPreset] = useState<RockPreset>(initial.id)
  const [seed, setSeed] = useState(() => seedFromDescription(variantDescription) ?? 23)
  const [size, setSize] = useState(initial.defaultSize)
  const [roughness, setRoughness] = useState(initial.defaultRoughness)
  const [angularity, setAngularity] = useState(initial.defaultAngularity)
  const [color, setColor] = useState(initial.defaultColor)
  const [moss, setMoss] = useState(0.2)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [last, setLast] = useState<{ full: number; low: number } | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const def = rockPresetDef(preset)
  const onPresetChange = (next: RockPreset) => {
    const d = rockPresetDef(next)
    setPreset(next)
    setSize(d.defaultSize)
    setRoughness(d.defaultRoughness)
    setAngularity(d.defaultAngularity)
    setColor(d.defaultColor)
  }

  const buildAndUpload = async (includeLow: boolean) => {
    if (busy) return
    setBusy(true)
    setStatus(t('Building…'))
    try {
      const targetBase = await prepareBase(t('Generate procedural rock'))
      if (!targetBase || !alive.current) return
      const THREE = await import('three')
      const p: RockParams = {
        preset,
        seed: Math.max(0, Math.floor(seed)),
        size_m: Math.max(0.05, Math.min(30, size)),
        roughness,
        angularity,
        color,
        moss,
      }
      const slug = `rock-${p.preset}-s${p.seed}`
      let low = 0
      // low BEFORE full: the server's auto-LOD job is skipped.
      if (includeLow) {
        setStatus(t('Generating low LOD…'))
        const lowBuilt = buildRock(THREE, { ...p, low: true })
        try {
          low = lowBuilt.triangles
          const buf = await exportGlb(lowBuilt.group)
          if (!alive.current) return
          setStatus(t('Uploading low…'))
          await uploadGlb(targetBase, 'low', `${slug}-low.glb`, buf)
        } finally {
          lowBuilt.dispose()
        }
      }
      setStatus(t('Exporting full GLB…'))
      const fullBuilt = buildRock(THREE, p)
      let full = 0
      let dims = fullBuilt.dims
      try {
        full = fullBuilt.triangles
        dims = fullBuilt.dims
        const buf = await exportGlb(fullBuilt.group)
        if (!alive.current) return
        setStatus(t('Uploading full…'))
        await uploadGlb(targetBase, 'full', `${slug}-full.glb`, buf)
      } finally {
        fullBuilt.dispose()
      }
      // Rocks never sway: the prop takes no part in its ground's wind.
      await stampVariants(propId, [{ index: variantIndexOf(targetBase), stamp: {
        generator: 'rock', dims, marker: ROCK_MARKER,
        description: `${def.label} · seed ${p.seed} ${ROCK_MARKER}`,
      } }], { sway_factor: 0 })
      if (alive.current) {
        setLast({ full, low })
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
      <div className="ga-form-section-label">{t('Procedural rock')}</div>
      <p className="ga-hint">
        {t('Builds boulders, slabs, stone clusters, cliff chunks and pebble piles with a flat base and procedural rock and moss textures (albedo + normal map) in the browser, and uploads a full and a low GLB into this variant. Building sets the prop\'s sway factor to 0.')}
      </p>
      <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <label style={field}>
          <span className="ga-hint">{t('Preset')}</span>
          <select className="ga-input" value={preset} disabled={busy}
            onChange={(e) => onPresetChange(e.target.value as RockPreset)}>
            {ROCK_PRESETS.map((p) => <option key={p.id} value={p.id}>{t(p.label)}</option>)}
          </select>
        </label>
        <label style={field}>
          <span className="ga-hint">{t('Seed')}</span>
          <input className="ga-input" type="number" style={{ width: 80 }} value={seed}
            onChange={(e) => setSeed(Number(e.target.value) || 0)} />
          <button type="button" className="ga-btn ga-btn-sm" disabled={busy}
            onClick={() => setSeed(Math.floor(Math.random() * 100000))} title={t('Random seed')}>🎲</button>
        </label>
        <label style={field} title={t('Largest horizontal extent; the height follows from the preset')}>
          <span className="ga-hint">{t('Width (m)')}</span>
          <input className="ga-input" type="number" step={0.1} min={0.05} max={30} style={{ width: 72 }} value={size}
            onChange={(e) => setSize(Number(e.target.value) || def.defaultSize)} />
        </label>
        <label style={field} title={t('Surface bumps (0 = smooth, 1 = rough)')}>
          <span className="ga-hint">{t('Roughness')}</span>
          <input className="ga-input" type="number" step={0.05} min={0} max={1} style={{ width: 66 }} value={roughness}
            onChange={(e) => setRoughness(Math.max(0, Math.min(1, Number(e.target.value) || 0)))} />
        </label>
        <label style={field} title={t('Flat facets and sharp edges (0 = rounded, 1 = blocky)')}>
          <span className="ga-hint">{t('Angularity')}</span>
          <input className="ga-input" type="number" step={0.05} min={0} max={1} style={{ width: 66 }} value={angularity}
            onChange={(e) => setAngularity(Math.max(0, Math.min(1, Number(e.target.value) || 0)))} />
        </label>
        <label style={field}>
          <span className="ga-hint">{t('Colour')}</span>
          <input type="color" value={color} disabled={busy} onChange={(e) => setColor(e.target.value)} />
        </label>
        <label style={field} title={t('How far down from the top moss grows (0 = none)')}>
          <span className="ga-hint">{t('Moss')}</span>
          <input className="ga-input" type="number" step={0.05} min={0} max={1} style={{ width: 66 }} value={moss}
            onChange={(e) => setMoss(Math.max(0, Math.min(1, Number(e.target.value) || 0)))} />
        </label>
      </div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => { void buildAndUpload(true) }}>
          🪨 {busy ? (status || t('Building…')) : t('Build full + low')}
        </button>
        <button type="button" className="ga-btn ga-btn-sm" disabled={busy} onClick={() => { void buildAndUpload(false) }}>
          {t('Build full only')}
        </button>
        {last ? (
          <span className="ga-hint">
            full {last.full.toLocaleString()} tris
            {last.low > 0 ? `, low ${last.low.toLocaleString()} tris` : ''}
          </span>
        ) : null}
      </div>
    </section>
  )
}
