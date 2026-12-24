import { announceWrite, apiGet, apiPost } from '../../lib/api'

/**
 * Upload + bookkeeping shared by the procedural Plant and Rock panels
 * (`PlantBuildPanel`, `RockBuildPanel`): export a built group as a binary
 * GLB, upload it as one tier of a variant, and write the variant's generator
 * type, real dimensions and description afterwards.
 */

export async function exportGlb(object: import('three').Object3D): Promise<ArrayBuffer> {
  const { GLTFExporter } = await import('three/examples/jsm/exporters/GLTFExporter.js')
  const exporter = new GLTFExporter()
  const result = await exporter.parseAsync(object, { binary: true, onlyVisible: true })
  if (!(result instanceof ArrayBuffer)) {
    throw new Error('GLTFExporter did not return a binary GLB buffer')
  }
  return result
}

export async function uploadGlb(targetBase: string, tier: 'full' | 'low', filename: string, buffer: ArrayBuffer): Promise<void> {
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
  announceWrite(targetBase)
}

/** The variant index a `/world/props/<id>/variants/<index>` base names. */
export function variantIndexOf(targetBase: string): number {
  const m = /\/variants\/(\d+)$/.exec(targetBase)
  return m ? Number(m[1]) : -1
}

export interface VariantStamp {
  generator: 'plant' | 'rock'
  dims: { width_m: number; depth_m: number; height_m: number }
  /** Written only when the variant has no description yet or carries this
   *  generator's own marker (an authored text is never overwritten). */
  description: string
  marker: string
  seasons?: string[]
}

/** After the upload: stamp generator type, measured dims and description on
 *  the variants (by index), and optional prop-wide fields, in one bulk write. */
export async function stampVariants(
  propId: string,
  stamps: { index: number; stamp: VariantStamp }[],
  general?: Record<string, unknown>,
): Promise<void> {
  const enc = encodeURIComponent(propId)
  const vd = await apiGet<{ revision: string; variants: { index: number; uid: string; description?: string }[] }>(
    `/world/props/${enc}/variants`,
  )
  const patch: Record<string, Record<string, unknown>> = {}
  for (const { index, stamp } of stamps) {
    const v = vd.variants.find((x) => x.index === index)
    if (!v) continue
    const current = String(v.description || '').trim()
    const p: Record<string, unknown> = { generator: stamp.generator, dims: stamp.dims }
    if (!current || current.includes(stamp.marker)) p.description = stamp.description
    if (stamp.seasons) p.seasons = stamp.seasons
    patch[v.uid] = p
  }
  if (Object.keys(patch).length === 0 && !general) return
  await apiPost(`/world/props/${enc}/bulk`, {
    base_revision: vd.revision,
    variants: patch,
    ...(general ? { general } : {}),
  })
}

/** "… seed 123 …" in a generator description → 123. */
export function seedFromDescription(desc: string | undefined): number | null {
  const m = /\bseed (\d+)\b/.exec(String(desc || ''))
  return m ? Number(m[1]) : null
}
