import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../../i18n/I18nProvider'
import { useToast } from '../../lib/Toast'
import { buildFenceMesh, FENCE_STYLES, type FenceStyle } from './fenceGenerator'

async function exportGlb(object: import('three').Object3D): Promise<ArrayBuffer> {
  const { GLTFExporter } = await import('three/examples/jsm/exporters/GLTFExporter.js')
  const exporter = new GLTFExporter()
  const result = await exporter.parseAsync(object, { binary: true, onlyVisible: true })
  if (!(result instanceof ArrayBuffer)) {
    throw new Error('GLTFExporter did not return a binary GLB buffer')
  }
  return result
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

export function FenceBuildPanel({ prepareBase, onBuilt }: {
  prepareBase: (label: string) => Promise<string | null>
  onBuilt: () => Promise<void>
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [style, setStyle] = useState<FenceStyle>('picket')
  const [lengthM, setLengthM] = useState(2.5)
  const [heightM, setHeightM] = useState(1.2)
  const [color, setColor] = useState('#a6825b')
  const [weathering, setWeathering] = useState(0.35)
  const [seed, setSeed] = useState(42)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [lastTris, setLastTris] = useState<{ full: number; low: number } | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const onStyleChange = (next: FenceStyle) => {
    setStyle(next)
    const def = FENCE_STYLES.find((s) => s.id === next)
    if (def) {
      setHeightM(def.defaultHeight)
      setLengthM(def.defaultLength)
      setColor(def.defaultColor)
    }
  }

  const buildAndUpload = async (includeLow: boolean) => {
    if (busy) return
    setBusy(true)
    setStatus(t('Building…'))
    try {
      const targetBase = await prepareBase(t('Generate fence / wall'))
      if (!targetBase || !alive.current) return

      const baseParams = {
        style,
        length_m: lengthM,
        height_m: heightM,
        seed: Math.max(0, Math.floor(seed)),
        color,
        weathering,
      }

      let lowTris = 0
      // Upload `low` BEFORE `full` so the server's auto-LOD job is skipped.
      if (includeLow) {
        setStatus(t('Generating low LOD…'))
        const lowBuilt = await buildFenceMesh({ ...baseParams, low: true })
        try {
          lowTris = lowBuilt.triangles
          const lowBuf = await exportGlb(lowBuilt.group)
          if (!alive.current) return
          setStatus(t('Uploading low…'))
          await uploadGlb(targetBase, 'low', `fence-${style}-s${baseParams.seed}-low.glb`, lowBuf)
        } finally {
          lowBuilt.dispose()
        }
      }

      setStatus(t('Exporting full GLB…'))
      const fullBuilt = await buildFenceMesh({ ...baseParams, low: false })
      let fullTris = 0
      try {
        fullTris = fullBuilt.triangles
        const fullBuf = await exportGlb(fullBuilt.group)
        if (!alive.current) return
        setStatus(t('Uploading full…'))
        await uploadGlb(targetBase, 'full', `fence-${style}-s${baseParams.seed}-full.glb`, fullBuf)
      } finally {
        fullBuilt.dispose()
      }

      if (alive.current) {
        setLastTris({ full: fullTris, low: lowTris })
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
    <section className="ga-form" style={{ gap: 8 }}>
      <div className="ga-form-section-label">{t('Procedural fence / wall')}</div>
      <p className="ga-hint">
        {t('Generates exact-length tileable fence or wall GLBs (full + low) with procedural PBR textures for both browser and native Godot client.')}
      </p>
      <div className="ga-form-row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className="ga-hint">{t('Style')}</span>
          <select
            className="ga-input"
            value={style}
            disabled={busy}
            onChange={(e) => onStyleChange(e.target.value as FenceStyle)}
          >
            {FENCE_STYLES.map((s) => (
              <option key={s.id} value={s.id}>{t(s.label)}</option>
            ))}
          </select>
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className="ga-hint">{t('Length (m)')}</span>
          <input
            className="ga-input"
            type="number"
            step={0.25}
            min={0.5}
            max={20}
            style={{ width: 74 }}
            value={lengthM}
            onChange={(e) => setLengthM(Number(e.target.value) || 2.5)}
          />
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className="ga-hint">{t('Height (m)')}</span>
          <input
            className="ga-input"
            type="number"
            step={0.1}
            min={0.3}
            max={6}
            style={{ width: 74 }}
            value={heightM}
            onChange={(e) => setHeightM(Number(e.target.value) || 1.2)}
          />
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className="ga-hint">{t('Colour')}</span>
          <input
            type="color"
            value={color}
            disabled={busy}
            onChange={(e) => setColor(e.target.value)}
          />
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className="ga-hint">{t('Weathering')}</span>
          <input
            className="ga-input"
            type="number"
            step={0.1}
            min={0}
            max={1}
            style={{ width: 66 }}
            value={weathering}
            onChange={(e) => setWeathering(Math.max(0, Math.min(1, Number(e.target.value) || 0)))}
          />
        </label>
        <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <span className="ga-hint">{t('Seed')}</span>
          <input
            className="ga-input"
            type="number"
            style={{ width: 80 }}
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
      </div>
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <button
          type="button"
          className="ga-btn ga-btn-sm"
          disabled={busy}
          onClick={() => { void buildAndUpload(true) }}
        >
          🧱 {busy ? (status || t('Building…')) : t('Build full + low')}
        </button>
        <button
          type="button"
          className="ga-btn ga-btn-sm"
          disabled={busy}
          onClick={() => { void buildAndUpload(false) }}
        >
          {t('Build full only')}
        </button>
        {lastTris ? (
          <span className="ga-hint">
            full {lastTris.full.toLocaleString()} tris
            {lastTris.low > 0 ? `, low ${lastTris.low.toLocaleString()} tris` : ''}
          </span>
        ) : null}
      </div>
    </section>
  )
}
