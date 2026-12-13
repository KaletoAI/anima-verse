import { useEffect, useMemo, useRef, useState } from 'react'
import type { TreeAssetRecord, TreeBuildInput } from 'threejs-tree-gen'
import { useI18n } from '../../i18n/I18nProvider'
import { apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'

type TreeGenModule = typeof import('threejs-tree-gen')

interface BuildStats {
  fullTris: number
  lowTris: number
  species: string
  seed: number
  note?: string
}

type SeasonPresetId =
  | 'default'
  | 'spring'
  | 'summer'
  | 'autumn_gold'
  | 'autumn_red'
  | 'winter_bare'
  | 'winter_snow'
  | 'winter_snow_bare'

const SEASON_PRESETS: readonly { id: SeasonPresetId; label: string }[] = [
  { id: 'default', label: 'Preset default' },
  { id: 'spring', label: 'Spring (fresh green)' },
  { id: 'summer', label: 'Summer (deep green)' },
  { id: 'autumn_gold', label: 'Autumn (golden yellow)' },
  { id: 'autumn_red', label: 'Autumn (orange-red)' },
  { id: 'winter_bare', label: 'Winter (bare branches)' },
  { id: 'winter_snow', label: 'Winter (snow on foliage)' },
  { id: 'winter_snow_bare', label: 'Winter (snow on bare branches)' },
]

const DEFAULT_SPECIES = 'English Oak'
const RESOLUTIONS: readonly (256 | 512 | 1024)[] = [256, 512, 1024]
const MAP_SLOTS = ['map', 'normalMap', 'roughnessMap', 'aoMap', 'metalnessMap', 'emissiveMap'] as const

function seasonPresetOverrides(preset: SeasonPresetId, baseShape: unknown): Partial<TreeBuildInput> {
  const keepsFruitTips = baseShape === 'apple' || baseShape === 'citrus'
  switch (preset) {
    case 'spring':
      return {
        habit: 'natural',
        leaf: '#689f38',
        ...(keepsFruitTips ? { tips: '#ffc2d1' } : { tips: '#b5db58' }),
      }
    case 'summer':
      return {
        habit: 'natural',
        leaf: '#3b6626',
        ...(keepsFruitTips ? {} : { tips: '#74a13c' }),
      }
    case 'autumn_gold':
      return {
        habit: 'natural',
        leaf: '#c48422',
        ...(keepsFruitTips ? {} : { tips: '#f0c846' }),
      }
    case 'autumn_red':
      return {
        habit: 'natural',
        leaf: '#b83c1c',
        ...(keepsFruitTips ? {} : { tips: '#f2a829' }),
      }
    case 'winter_bare':
      return { habit: 'winter' }
    case 'winter_snow':
      return { habit: 'snow' }
    case 'winter_snow_bare':
      return { habit: 'snow', density: 0 }
    default:
      return {}
  }
}

function dataTextureToCanvas(
  THREE: typeof import('three'),
  tex: import('three').Texture,
): import('three').CanvasTexture | null {
  const img = tex.image as { data?: ArrayBufferView; width?: number; height?: number } | undefined
  if (!img?.data || !img.width || !img.height) return null
  const canvas = document.createElement('canvas')
  canvas.width = img.width
  canvas.height = img.height
  const ctx = canvas.getContext('2d')
  if (!ctx) return null
  const bytes = new Uint8ClampedArray(img.data.buffer, img.data.byteOffset, img.data.byteLength)
  ctx.putImageData(new ImageData(bytes, img.width, img.height), 0, 0)
  const out = new THREE.CanvasTexture(canvas)
  out.name = tex.name
  out.colorSpace = tex.colorSpace
  out.wrapS = tex.wrapS
  out.wrapT = tex.wrapT
  out.magFilter = tex.magFilter
  out.minFilter = tex.minFilter
  out.flipY = tex.flipY
  out.needsUpdate = true
  return out
}

async function exportGlb(object: import('three').Object3D): Promise<ArrayBuffer> {
  const [THREE, { GLTFExporter }] = await Promise.all([
    import('three'),
    import('three/examples/jsm/exporters/GLTFExporter.js'),
  ])
  // ProcThreeTree builds DataTextures ({data, width, height}), which GLTFExporter's
  // Canvas2D drawImage() rejects. Swap them temporarily for CanvasTextures with the
  // same flipY/colorSpace/wrap flags and deduplicate shared ORM maps.
  const converted = new Map<import('three').Texture, import('three').CanvasTexture>()
  const swaps: Array<{ mat: Record<string, unknown>; slot: string; orig: import('three').Texture }> = []
  object.traverse((node) => {
    const mesh = node as import('three').Mesh
    if (!mesh.isMesh) return
    const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
    for (const mat of mats) {
      if (!mat) continue
      const rec = mat as unknown as Record<string, unknown>
      for (const slot of MAP_SLOTS) {
        const tex = rec[slot] as import('three').Texture | null | undefined
        if (!tex || !(tex as import('three').DataTexture).isDataTexture) continue
        let next = converted.get(tex)
        if (!next) {
          const built = dataTextureToCanvas(THREE, tex)
          if (!built) continue
          converted.set(tex, built)
          next = built
        }
        swaps.push({ mat: rec, slot, orig: tex })
        rec[slot] = next
      }
    }
  })
  try {
    const exporter = new GLTFExporter()
    const result = await exporter.parseAsync(object, { binary: true, onlyVisible: true })
    if (!(result instanceof ArrayBuffer)) {
      throw new Error('GLTFExporter did not return a binary GLB buffer')
    }
    return result
  } finally {
    for (const s of swaps) s.mat[s.slot] = s.orig
    for (const tex of converted.values()) tex.dispose()
  }
}

async function uploadGlb(targetBase: string, tier: 'full' | 'low', filename: string, buffer: ArrayBuffer) {
  const fd = new FormData()
  fd.append('file', new File([buffer], filename, { type: 'model/gltf-binary' }))
  fd.append('tier', tier)
  const res = await fetch(`${targetBase}/upload`, {
    method: 'POST',
    body: fd,
    credentials: 'same-origin',
  })
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const errs: string[] = Array.isArray(body?.detail?.errors) ? body.detail.errors : []
    throw new Error(errs.length ? errs.join(' · ') : (body?.detail?.toString?.() || `HTTP ${res.status}`))
  }
}

function parseOptNum(raw: string, min: number, max: number): number | undefined {
  const trimmed = raw.trim()
  if (!trimmed) return undefined
  const n = Number(trimmed)
  if (!Number.isFinite(n)) return undefined
  return Math.max(min, Math.min(max, n))
}

export function TreeBuildPanel({ propId, prepareBase, onBuilt }: {
  propId: string
  prepareBase: (label: string) => Promise<string | null>
  onBuilt: () => Promise<void>
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [open, setOpen] = useState(false)
  const [mod, setMod] = useState<TreeGenModule | null>(null)
  const [loadErr, setLoadErr] = useState('')
  const [query, setQuery] = useState('')
  const [species, setSpecies] = useState(DEFAULT_SPECIES)
  const [seed, setSeed] = useState(413)
  const [height, setHeight] = useState(8)
  const [seasonPreset, setSeasonPreset] = useState<SeasonPresetId>('default')
  const [habit, setHabit] = useState('natural')
  const [resolution, setResolution] = useState<256 | 512 | 1024>(512)
  const [fullFactor, setFullFactor] = useState(0.25)
  const [lowFactor, setLowFactor] = useState(0.07)
  // Optional shape/colour overrides (blank = species preset default).
  const [startRaw, setStartRaw] = useState('')
  const [spreadRaw, setSpreadRaw] = useState('')
  const [bendRaw, setBendRaw] = useState('')
  const [droopRaw, setDroopRaw] = useState('')
  const [densityRaw, setDensityRaw] = useState('')
  const [leafColor, setLeafColor] = useState('')
  const [tipsColor, setTipsColor] = useState('')
  const [barkColor, setBarkColor] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [lastBuild, setLastBuild] = useState<BuildStats | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  // Lazy-load threejs-tree-gen only when the panel is actually opened so
  // ordinary props pay zero bundle/parse cost.
  useEffect(() => {
    if (!open || mod || loadErr) return
    let cancelled = false
    void import('threejs-tree-gen')
      .then((m) => { if (!cancelled) setMod(m) })
      .catch((e: Error) => { if (!cancelled) setLoadErr(e.message) })
    return () => { cancelled = true }
  }, [open, mod, loadErr])

  const filtered = useMemo<readonly TreeAssetRecord[]>(() => {
    if (!mod) return []
    const q = query.trim().toLowerCase()
    if (!q) return mod.assetCatalog.slice(0, 60)
    const words = q.split(/\s+/).filter(Boolean)
    return mod.assetCatalog
      .filter((item) => {
        const hay = `${item.name} ${item.kind} ${item.tags.join(' ')}`.toLowerCase()
        return words.every((w) => hay.includes(w))
      })
      .slice(0, 60)
  }, [mod, query])

  const habits = mod?.options.habit ?? ['natural']

  const composeInput = (m: TreeGenModule, presetOverride: SeasonPresetId, seedOverride: number): TreeBuildInput => {
    const baseRules = m.rules({ species })
    const seasonOpts = seasonPresetOverrides(presetOverride, baseRules.shape)
    const input: TreeBuildInput = {
      species,
      seed: Math.max(0, Math.floor(seedOverride)),
      height: Math.max(0.2, Math.min(60, height)),
      detail: 'balanced',
      habit: presetOverride === 'default' ? habit : (seasonOpts.habit ?? habit),
      resolution,
      ...seasonOpts,
    }
    const start = parseOptNum(startRaw, 0.04, 0.65)
    const spread = parseOptNum(spreadRaw, 0.08, 1.5)
    const bend = parseOptNum(bendRaw, 0, 1)
    const droop = parseOptNum(droopRaw, 0, 1)
    const density = parseOptNum(densityRaw, 0, 2)
    if (start !== undefined) input.start = start
    if (spread !== undefined) input.spread = spread
    if (bend !== undefined) input.bend = bend
    if (droop !== undefined) input.droop = droop
    if (density !== undefined) input.density = density
    if (leafColor.trim()) input.leaf = leafColor.trim()
    if (tipsColor.trim()) input.tips = tipsColor.trim()
    if (barkColor.trim()) input.bark = barkColor.trim()
    return input
  }

  const generateAndUploadInto = async (
    m: TreeGenModule,
    targetBase: string,
    input: TreeBuildInput,
    includeLow: boolean,
  ): Promise<{ fullTris: number; lowTris: number }> => {
    const tree = m.createTree(input)
    let fullLod: ReturnType<TreeGenModule['createMeshLOD']> | null = null
    let lowLod: ReturnType<TreeGenModule['createMeshLOD']> | null = null
    try {
      const slug = species.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'tree'
      let lowTris = 0
      // Upload `low` BEFORE `full` so `LOW_TIER` is already present when `full`
      // lands — otherwise the server's auto-LOD job starts on `full` and later
      // overwrites our procedural `low` mesh, leaving an inactive duplicate.
      if (includeLow) {
        setStatus(t('Generating low LOD…'))
        try {
          lowLod = m.createMeshLOD(tree, lowFactor)
          lowTris = Math.round(lowLod.stats?.triangles ?? 0)
        } catch {
          lowLod = null
        }
        if (lowLod && lowTris > 0) {
          const lowBuf = await exportGlb(lowLod)
          if (!alive.current) return { fullTris: 0, lowTris }
          setStatus(t('Uploading low…'))
          await uploadGlb(targetBase, 'low', `${slug}-s${input.seed}-low.glb`, lowBuf)
        }
      }

      let fullObj: import('three').Object3D = tree
      let fullTris = Math.round(tree.stats?.triangles ?? 0)
      if (fullFactor < 0.99) {
        try {
          const cand = m.createMeshLOD(tree, fullFactor)
          if ((cand.stats?.triangles ?? 0) >= 400) {
            fullLod = cand
            fullObj = cand
            fullTris = Math.round(cand.stats?.triangles ?? 0)
          } else {
            cand.dispose()
          }
        } catch {
          // Fall back to unreduced tree for assets without LOD grids.
        }
      }
      setStatus(t('Exporting full GLB…'))
      const fullBuf = await exportGlb(fullObj)
      if (!alive.current) return { fullTris, lowTris }
      setStatus(t('Uploading full…'))
      await uploadGlb(targetBase, 'full', `${slug}-s${input.seed}-full.glb`, fullBuf)
      return { fullTris, lowTris }
    } finally {
      lowLod?.dispose()
      fullLod?.dispose()
      tree.dispose()
    }
  }

  const buildAndUpload = async (includeLow: boolean) => {
    if (!mod || busy) return
    setBusy(true)
    setStatus(t('Generating tree…'))
    try {
      const targetBase = await prepareBase(t('Generate procedural tree'))
      if (!targetBase || !alive.current) return
      const input = composeInput(mod, seasonPreset, seed)
      const { fullTris, lowTris } = await generateAndUploadInto(mod, targetBase, input, includeLow)
      if (alive.current) {
        setLastBuild({ fullTris, lowTris, species, seed: input.seed ?? 0 })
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

  const buildFourSeasons = async () => {
    if (!mod || busy) return
    setBusy(true)
    setStatus(t('Generating 4 seasons…'))
    try {
      const targetBase = await prepareBase(t('Generate 4 seasons'))
      if (!targetBase || !alive.current) return
      const enc = encodeURIComponent(propId)
      const baseRules = mod.rules({ species })
      const isConifer = baseRules.shape === 'needle' || baseRules.shape === 'pine' || baseRules.shape === 'scale'
      const plan: { season: string; preset: SeasonPresetId }[] = [
        { season: 'Spring', preset: 'spring' },
        { season: 'Summer', preset: 'summer' },
        { season: 'Autumn', preset: 'autumn_gold' },
        { season: 'Winter', preset: isConifer ? 'winter_snow' : 'winter_bare' },
      ]
      const added: { index: number; season: string; desc: string }[] = []
      let lastTris = { fullTris: 0, lowTris: 0 }
      for (let i = 0; i < plan.length; i++) {
        const step = plan[i]
        setStatus(`${step.season} (${i + 1}/4)…`)
        const created = await apiPost<{ index: number }>(`/world/props/${enc}/variants`, {})
        const idx = created.index
        const input = composeInput(mod, step.preset, seed + i)
        lastTris = await generateAndUploadInto(mod, `/world/props/${enc}/variants/${idx}`, input, true)
        added.push({ index: idx, season: step.season, desc: `${species} in ${step.season.toLowerCase()} (ProcThreeTree)` })
        if (!alive.current) return
      }
      const vd = await apiGet<{ revision: string; variants: { index: number; uid: string }[] }>(
        `/world/props/${enc}/variants`,
      )
      const byIdx = new Map(vd.variants.map((v) => [v.index, v.uid]))
      const patch: Record<string, { seasons: string[]; description: string }> = {}
      for (const a of added) {
        const uid = byIdx.get(a.index)
        if (uid) patch[uid] = { seasons: [a.season], description: a.desc }
      }
      if (Object.keys(patch).length > 0) {
        await apiPost(`/world/props/${enc}/bulk`, { base_revision: vd.revision, variants: patch })
      }
      if (alive.current) {
        setLastBuild({ ...lastTris, species, seed, note: t('4 season variants added') })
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

  return (
    <details
      className="ga-form"
      style={{ gap: 8 }}
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary className="ga-form-section-label">{t('Procedural tree / plant (ProcThreeTree)')}</summary>
      <p className="ga-hint">
        {t('Generates full + low GLBs directly in the browser (MIT, 900+ species & rocks) and uploads them into this variant.')}
      </p>
      {loadErr ? <p role="alert">{loadErr}</p> : null}
      {!mod && !loadErr ? <div className="ga-hint">{t('Loading generator…')}</div> : null}
      {mod ? (
        <>
          <div className="ga-form-row" style={{ gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <input
              className="ga-input"
              type="search"
              style={{ flex: '1 1 160px' }}
              placeholder={t('Filter species / plant / rock…')}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select
              className="ga-input"
              style={{ flex: '1 1 200px' }}
              value={species}
              onChange={(e) => setSpecies(e.target.value)}
            >
              {!filtered.some((x) => x.name === species) ? (
                <option value={species}>{species}</option>
              ) : null}
              {filtered.map((item) => (
                <option key={item.name} value={item.name}>
                  {item.name} ({item.kind})
                </option>
              ))}
            </select>
          </div>
          <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <span className="ga-hint">{t('Seed')}</span>
              <input
                className="ga-input"
                type="number"
                style={{ width: 84 }}
                value={seed}
                onChange={(e) => setSeed(Number(e.target.value) || 0)}
              />
              <button
                type="button"
                className="ga-btn ga-btn-sm"
                disabled={busy}
                onClick={() => setSeed(Math.floor(Math.random() * 100000))}
                title={t('Random seed')}
              >
                🎲
              </button>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <span className="ga-hint">{t('Height (m)')}</span>
              <input
                className="ga-input"
                type="number"
                step={0.5}
                min={0.2}
                max={60}
                style={{ width: 72 }}
                value={height}
                onChange={(e) => setHeight(Number(e.target.value) || 1)}
              />
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <span className="ga-hint">{t('Season / look')}</span>
              <select
                className="ga-input"
                value={seasonPreset}
                onChange={(e) => {
                  const next = e.target.value as SeasonPresetId
                  setSeasonPreset(next)
                  if (next === 'winter_bare') setHabit('winter')
                  else if (next === 'winter_snow' || next === 'winter_snow_bare') setHabit('snow')
                  else if (next !== 'default') setHabit('natural')
                }}
              >
                {SEASON_PRESETS.map((p) => (
                  <option key={p.id} value={p.id}>{t(p.label)}</option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <span className="ga-hint">{t('Form')}</span>
              <select
                className="ga-input"
                value={habit}
                onChange={(e) => setHabit(e.target.value)}
              >
                {habits.map((h) => (
                  <option key={h} value={h}>{h}</option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <span className="ga-hint">{t('Texture')}</span>
              <select
                className="ga-input"
                value={resolution}
                onChange={(e) => setResolution(Number(e.target.value) as 256 | 512 | 1024)}
              >
                {RESOLUTIONS.map((r) => (
                  <option key={r} value={r}>{r} px</option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }} title={t('Triangle factor for full (0.25 = game-ready, 1.0 = studio)')}>
              <span className="ga-hint">{t('Full LOD')}</span>
              <input
                className="ga-input"
                type="number"
                step={0.05}
                min={0.1}
                max={1.0}
                style={{ width: 66 }}
                value={fullFactor}
                onChange={(e) => setFullFactor(Math.max(0.1, Math.min(1.0, Number(e.target.value) || 0.25)))}
              />
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }} title={t('Triangle factor for the low tier (0.03–0.5)')}>
              <span className="ga-hint">{t('Low LOD')}</span>
              <input
                className="ga-input"
                type="number"
                step={0.02}
                min={0.03}
                max={0.5}
                style={{ width: 66 }}
                value={lowFactor}
                onChange={(e) => setLowFactor(Math.max(0.03, Math.min(0.5, Number(e.target.value) || 0.07)))}
              />
            </label>
          </div>
          <details className="ga-form" style={{ gap: 6 }}>
            <summary className="ga-hint">{t('Shape & colour overrides (optional)')}</summary>
            <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }} title={t('Where branches start on the trunk (0.04–0.65; high = long bare trunk)')}>
                <span className="ga-hint">{t('Crown start')}</span>
                <input className="ga-input" type="number" step={0.05} min={0.04} max={0.65} style={{ width: 68 }}
                  placeholder="auto" value={startRaw} onChange={(e) => setStartRaw(e.target.value)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span className="ga-hint">{t('Spread')}</span>
                <input className="ga-input" type="number" step={0.05} min={0.08} max={1.5} style={{ width: 68 }}
                  placeholder="auto" value={spreadRaw} onChange={(e) => setSpreadRaw(e.target.value)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span className="ga-hint">{t('Bend')}</span>
                <input className="ga-input" type="number" step={0.05} min={0} max={1} style={{ width: 68 }}
                  placeholder="auto" value={bendRaw} onChange={(e) => setBendRaw(e.target.value)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span className="ga-hint">{t('Droop')}</span>
                <input className="ga-input" type="number" step={0.05} min={0} max={1} style={{ width: 68 }}
                  placeholder="auto" value={droopRaw} onChange={(e) => setDroopRaw(e.target.value)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span className="ga-hint">{t('Density')}</span>
                <input className="ga-input" type="number" step={0.1} min={0} max={2} style={{ width: 68 }}
                  placeholder="auto" value={densityRaw} onChange={(e) => setDensityRaw(e.target.value)} />
              </label>
            </div>
            <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span className="ga-hint">{t('Leaf colour')}</span>
                <input className="ga-input" type="text" style={{ width: 88 }} placeholder="#4e752d"
                  value={leafColor} onChange={(e) => setLeafColor(e.target.value)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }} title={t('Leaf tips, blossoms or fruit colour (e.g. #d62d18 for apples)')}>
                <span className="ga-hint">{t('Tips / fruit')}</span>
                <input className="ga-input" type="text" style={{ width: 88 }} placeholder="#d62d18"
                  value={tipsColor} onChange={(e) => setTipsColor(e.target.value)} />
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <span className="ga-hint">{t('Bark colour')}</span>
                <input className="ga-input" type="text" style={{ width: 88 }} placeholder="#665448"
                  value={barkColor} onChange={(e) => setBarkColor(e.target.value)} />
              </label>
            </div>
          </details>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <button
              type="button"
              className="ga-btn ga-btn-sm"
              disabled={busy}
              onClick={() => { void buildAndUpload(true) }}
            >
              🌳 {busy ? (status || t('Building…')) : t('Build full + low')}
            </button>
            <button
              type="button"
              className="ga-btn ga-btn-sm"
              disabled={busy}
              onClick={() => { void buildAndUpload(false) }}
            >
              {t('Build full only')}
            </button>
            <button
              type="button"
              className="ga-btn ga-btn-sm"
              disabled={busy}
              onClick={() => { void buildFourSeasons() }}
              title={t('Appends 4 new variants (Spring, Summer, Autumn, Winter) with full + low GLBs and season tags.')}
            >
              🗓 {t('Build 4 seasons')}
            </button>
            {lastBuild ? (
              <span className="ga-hint">
                {lastBuild.species} #{lastBuild.seed}: full {lastBuild.fullTris.toLocaleString()} tris
                {lastBuild.lowTris > 0 ? `, low ${lastBuild.lowTris.toLocaleString()} tris` : ''}
                {lastBuild.note ? ` · ${lastBuild.note}` : ''}
              </span>
            ) : null}
          </div>
        </>
      ) : null}
    </details>
  )
}
