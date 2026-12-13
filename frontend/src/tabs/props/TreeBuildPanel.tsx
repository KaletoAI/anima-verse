import { useEffect, useMemo, useRef, useState } from 'react'
import type { TreeAssetRecord, TreeBuildInput } from 'threejs-tree-gen'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'

type TreeGenModule = typeof import('threejs-tree-gen')

interface BuildStats {
  fullTris: number
  lowTris: number
  species: string
  seed: number
}

const DEFAULT_SPECIES = 'English Oak'
const RESOLUTIONS: readonly (256 | 512 | 1024)[] = [256, 512, 1024]

const MAP_SLOTS = ['map', 'normalMap', 'roughnessMap', 'aoMap', 'metalnessMap', 'emissiveMap'] as const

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

export function TreeBuildPanel({ prepareBase, onBuilt }: {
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
  const [habit, setHabit] = useState('natural')
  const [resolution, setResolution] = useState<256 | 512 | 1024>(512)
  const [lowFactor, setLowFactor] = useState(0.15)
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

  const buildAndUpload = async (includeLow: boolean) => {
    if (!mod || busy) return
    setBusy(true)
    setStatus(t('Generating tree…'))
    try {
      const targetBase = await prepareBase(t('Generate procedural tree'))
      if (!targetBase || !alive.current) return

      const input: TreeBuildInput = {
        species,
        seed: Math.max(0, Math.floor(seed)),
        height: Math.max(0.2, Math.min(60, height)),
        detail: 'balanced',
        habit,
        resolution,
      }
      const tree = mod.createTree(input)
      let lowLod: ReturnType<TreeGenModule['createMeshLOD']> | null = null
      try {
        const fullTris = Math.round(tree.stats?.triangles ?? 0)
        setStatus(t('Exporting full GLB…'))
        const fullBuf = await exportGlb(tree)
        if (!alive.current) return

        const slug = species.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'tree'
        let lowTris = 0
        // Upload `low` BEFORE `full` so `LOW_TIER` is already present when `full`
        // lands — otherwise the server's auto-LOD job starts on `full` and later
        // overwrites our procedural `low` mesh, leaving an inactive duplicate.
        if (includeLow) {
          setStatus(t('Generating low LOD…'))
          try {
            lowLod = mod.createMeshLOD(tree, lowFactor)
            lowTris = Math.round(lowLod.stats?.triangles ?? 0)
          } catch {
            lowLod = null
          }
          if (lowLod && lowTris > 0) {
            const lowBuf = await exportGlb(lowLod)
            if (!alive.current) return
            setStatus(t('Uploading low…'))
            await uploadGlb(targetBase, 'low', `${slug}-s${input.seed}-low.glb`, lowBuf)
          }
        }

        setStatus(t('Uploading full…'))
        await uploadGlb(targetBase, 'full', `${slug}-s${input.seed}-full.glb`, fullBuf)

        if (alive.current) {
          setLastBuild({ fullTris, lowTris, species, seed: input.seed ?? 0 })
          setStatus('')
          await onBuilt()
          toast(t('Saved'))
        }
      } finally {
        lowLod?.dispose()
        tree.dispose()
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
            <label style={{ display: 'flex', alignItems: 'center', gap: 4 }} title={t('Triangle factor for the low tier (0.05–0.4)')}>
              <span className="ga-hint">{t('Low LOD')}</span>
              <input
                className="ga-input"
                type="number"
                step={0.03}
                min={0.03}
                max={0.5}
                style={{ width: 68 }}
                value={lowFactor}
                onChange={(e) => setLowFactor(Math.max(0.03, Math.min(0.5, Number(e.target.value) || 0.15)))}
              />
            </label>
          </div>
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
            {lastBuild ? (
              <span className="ga-hint">
                {lastBuild.species} #{lastBuild.seed}: full {lastBuild.fullTris.toLocaleString()} tris
                {lastBuild.lowTris > 0 ? `, low ${lastBuild.lowTris.toLocaleString()} tris` : ''}
              </span>
            ) : null}
          </div>
        </>
      ) : null}
    </details>
  )
}
