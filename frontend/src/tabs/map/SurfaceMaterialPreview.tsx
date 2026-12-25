/**
 * SurfaceMaterialPreview — 3 × 3 tiles of the surface, lit the way the game
 * lights it, with the 1.70 m figure standing on it.
 *
 * EVERY kind gets it, not just water. Nine tiles because that is what a
 * tileable texture has to survive: a seam shows at the joins, a too-obvious
 * feature shows as a grid, and neither is visible on a single tile — which is
 * all the list thumbnail ever shows. The figure states the scale, so
 * `size_m` becomes judgeable at the same time ("is that gravel or boulders?").
 *
 * For water it also carries the one dial that made this necessary: `wave_m`
 * is a REAL METRE value, and by this project's rule a metre dial without a
 * reference size is not dialable — nobody can picture "1.6 m between wave
 * crests" in the abstract.
 *
 * The material comes from `surfaceMaterial` — the SAME routine the 3D client
 * and the floor-plan preview use. A preview that painted its own water would
 * be the third implementation of the thing that package exists to unify.
 *
 * three is loaded lazily: the Map tab does not otherwise carry it.
 */
import { useEffect, useRef } from 'react'
import type { SurfacePbrMaps, SurfacePbrMode } from '@anima/scene-render'
import { useI18n } from '../../i18n/I18nProvider'
import { renderOnDemand } from '../../lib/renderOnDemand'
import type { SurfaceMaterialSpec } from './surfaceTypes'

/** How many texture tiles the patch shows per edge. */
const TILES = 3
const FIGURE_M = 1.7
/** Tall enough that the nine tiles are worth looking at — a strip shows the
 *  joins but not the material. */
const PREVIEW_H = 460

export function SurfaceMaterialPreview({ material, textureUrl, maps, pbr, sizeM }: {
  material: SurfaceMaterialSpec | null | undefined
  /** Active version of the kind ('' = none, the tint carries the colour). */
  textureUrl?: string
  /** Optional PBR map URLs of the active version (§ A9 R1/R2). */
  maps?: SurfacePbrMaps | null
  /** Effective PBR mode of the kind ('off' | 'relief' | 'full'). */
  pbr?: SurfacePbrMode | null
  /** Physical edge length of that texture in metres (tiling scale). */
  sizeM?: number
}) {
  const { t } = useI18n()
  const mountRef = useRef<HTMLDivElement>(null)
  // Ref, not a dependency: re-running the effect would rebuild the whole
  // scene on every keystroke in a dial.
  const specRef = useRef(material)
  specRef.current = material
  const pbrRef = useRef(pbr)
  pbrRef.current = pbr
  const sizeMRef = useRef(sizeM)
  sizeMRef.current = sizeM
  const rebuildRef = useRef<(() => void) | null>(null)

  // Rebuild only the MATERIAL when a dial changes — cheap, and the ripples
  // keep running while you drag a number. Only water moves; every other
  // surface is drawn once per change.
  useEffect(() => { rebuildRef.current?.() }, [material, textureUrl, maps, pbr, sizeM])

  useEffect(() => {
    const mount = mountRef.current
    if (!mount) return
    let disposed = false
    const disposers: Array<() => void> = []

    void (async () => {
      const THREE = await import('three')
      const { surfaceMaterial, updateSurfaceMaterials } =
        await import('@anima/scene-render')
      const { referenceFigure } = await import('../world/measureKit')
      if (disposed) return

      const w = mount.clientWidth || 320
      const h = PREVIEW_H
      const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
      renderer.setSize(w, h)
      renderer.outputColorSpace = THREE.SRGBColorSpace
      mount.appendChild(renderer.domElement)
      disposers.push(() => {
        renderer.dispose()
        renderer.domElement.remove()
      })

      const scene = new THREE.Scene()
      scene.background = new THREE.Color(0x9fc7e8)   // the client's day sky
      // Same three lights as the 3D client, so the specular highlight the
      // roughness dial controls behaves the way it will in the game.
      scene.add(new THREE.HemisphereLight(0xdfeeff, 0x8a9a78, 1.5))
      const sun = new THREE.DirectionalLight(0xfff2d8, 2.0)
      sun.position.set(6, 8, 4)
      scene.add(sun)
      const fill = new THREE.DirectionalLight(0xdde8ff, 0.5)
      fill.position.set(-6, 4, -5)
      scene.add(fill)

      // Low camera: water only shows its sky reflection at a grazing angle,
      // so a top-down preview would hide the very thing being dialled. High
      // enough to see all nine tiles at once — that is what the joins are for.
      const camera = new THREE.PerspectiveCamera(38, w / h, 0.1, 500)

      // A UNIT plate, scaled per rebuild: the patch is TILES × size_m, and
      // size_m is editable while this is on screen.
      const geo = new THREE.PlaneGeometry(1, 1)
      geo.rotateX(-Math.PI / 2)
      const plate: import('three').Mesh<
        import('three').BufferGeometry, import('three').Material
      > = new THREE.Mesh(geo, new THREE.MeshStandardMaterial())
      scene.add(plate)
      disposers.push(() => geo.dispose())

      const fig = referenceFigure(THREE, FIGURE_M)
      scene.add(fig)
      disposers.push(() => {
        fig.traverse((o) => {
          const m = o as unknown as { geometry?: { dispose(): void }
                                      material?: { dispose(): void } }
          m.geometry?.dispose?.()
          m.material?.dispose?.()
        })
      })

      let tex: import('three').Texture | null = null
      let normalTex: import('three').Texture | null = null
      let ormTex: import('three').Texture | null = null
      const rebuild = () => {
        const tile = Math.max(sizeMRef.current || 3, 0.05)
        const patch = TILES * tile
        plate.scale.set(patch, 1, patch)
        // The figure stands at the front-left corner, a step inside the patch.
        fig.position.set(-patch * 0.34, 0, patch * 0.3)
        // Frame the whole patch from a low angle; both grow with it.
        camera.position.set(0, patch * 0.26, patch * 0.92)
        camera.lookAt(0, FIGURE_M * 0.25, 0)
        if (tex) {
          tex.repeat.set(TILES, TILES)
          for (const aux of [normalTex, ormTex]) {
            if (!aux) continue
            aux.wrapS = tex.wrapS
            aux.wrapT = tex.wrapT
            aux.repeat.copy(tex.repeat)
            aux.offset.copy(tex.offset)
          }
        }
        const old = plate.material
        plate.material = surfaceMaterial(THREE, {
          material: specRef.current, map: tex,
          normalMap: normalTex, ormMap: ormTex,
          ao: pbrRef.current === 'full',
          color: 0x8fa0a8,
        })
        old.dispose()
      }
      const loop = renderOnDemand(mount, (dt) => {
        updateSurfaceMaterials(Math.min(dt, 0.1))
        renderer.render(scene, camera)
        return specRef.current?.class === 'water'
      })
      disposers.push(() => loop.dispose())
      rebuildRef.current = () => { rebuild(); loop.request() }
      disposers.push(() => {
        rebuildRef.current = null
        plate.material.dispose()
      })

      // Exactly TILES × TILES repetitions — the joins are the point: a seam
      // or a too-obvious feature shows there and nowhere else.
      if (textureUrl) {
        const loader = new THREE.TextureLoader()
        const loadOne = (u?: string) =>
          u ? loader.loadAsync(u).catch(() => null) : Promise.resolve(null)
        const wantPbr = !!(maps?.normal && maps?.orm)
        const [loaded, loadedNormal, loadedOrm] = await Promise.all([
          loadOne(textureUrl),
          wantPbr ? loadOne(maps?.normal) : Promise.resolve(null),
          wantPbr ? loadOne(maps?.orm) : Promise.resolve(null),
        ])
        if (disposed) {
          loaded?.dispose()
          loadedNormal?.dispose()
          loadedOrm?.dispose()
          return
        }
        if (loaded) {
          loaded.colorSpace = THREE.SRGBColorSpace
          loaded.wrapS = loaded.wrapT = THREE.RepeatWrapping
          loaded.repeat.set(TILES, TILES)
          tex = loaded
          disposers.push(() => loaded.dispose())
          // R2: missing or failed PBR map download renders albedo only.
          if (wantPbr && loadedNormal && loadedOrm) {
            loadedNormal.colorSpace = THREE.NoColorSpace
            loadedNormal.wrapS = loaded.wrapS
            loadedNormal.wrapT = loaded.wrapT
            loadedNormal.repeat.copy(loaded.repeat)
            loadedNormal.offset.copy(loaded.offset)
            loadedOrm.colorSpace = THREE.NoColorSpace
            loadedOrm.wrapS = loaded.wrapS
            loadedOrm.wrapT = loaded.wrapT
            loadedOrm.repeat.copy(loaded.repeat)
            loadedOrm.offset.copy(loaded.offset)
            loadedOrm.channel = 0
            normalTex = loadedNormal
            ormTex = loadedOrm
            disposers.push(() => {
              loadedNormal.dispose()
              loadedOrm.dispose()
            })
          } else {
            loadedNormal?.dispose()
            loadedOrm?.dispose()
          }
        } else {
          loadedNormal?.dispose()
          loadedOrm?.dispose()
        }
      }
      rebuild()
      loop.request()
    })()

    return () => {
      disposed = true
      for (const d of disposers.reverse()) {
        try { d() } catch { /* teardown is best effort */ }
      }
    }
    // Mount once; dial changes go through rebuildRef.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const patchM = TILES * Math.max(sizeM || 3, 0.05)
  return (
    <div>
      <div ref={mountRef} style={{
        width: '100%', height: PREVIEW_H, borderRadius: 6,
        overflow: 'hidden', background: '#0d1117',
      }} />
      <div className="ga-field-hint">
        {t('{t} × {t} tiles = {m} × {m} m, with the 1.70 m figure for scale — '
          + 'seams and repeating features show at the joins.')
          .replace(/\{t\}/g, String(TILES))
          .replace(/\{m\}/g, patchM.toFixed(patchM < 10 ? 1 : 0))}
      </div>
    </div>
  )
}
