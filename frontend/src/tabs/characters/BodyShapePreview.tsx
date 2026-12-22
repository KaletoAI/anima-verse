/**
 * BodyShapePreview — the live body of the "Body shape" sliders: the surface the server computes for the draft
 * (`POST …/base-body/shape/preview`, raw float32 positions; the triangles once per mount), beside the 1.70 m
 * reference figure on a floor grid with 0.5 m squares. Nothing is saved and nothing is built.
 *
 * One request at a time: values that arrive while one runs replace each other and the last one is asked next, so a
 * dragged slider never queues requests. A picture is drawn only when something changed (no animation loop cost).
 */
import { useEffect, useRef, useState } from 'react'
import type { BufferGeometry, MeshStandardMaterial } from 'three'
import { useI18n } from '../../i18n/I18nProvider'
import { apiBytes } from '../../lib/api'
import { attachModelTurn, configureViewControls, isUpright, poseMatrix } from '../../lib/modelTurn'
import type { ModelTurnControl } from '../../lib/modelTurn'
import { ModelTurnHint } from '../../components/ModelTurnHint'
import { disposeAids, referenceFigure } from '../world/measureKit'
import type { ShapeValues } from './bodyShapeModel'

const REFERENCE_M = 1.7

export function BodyShapePreview({ character, values, colour, heightCm, height = 600 }: {
  character: string
  values: ShapeValues
  /** The skin colour (`skinColour`). */
  colour: string
  heightCm: number
  height?: number
}) {
  const { t } = useI18n()
  const mountRef = useRef<HTMLDivElement>(null)
  const geometryRef = useRef<BufferGeometry | null>(null)
  const materialRef = useRef<MeshStandardMaterial | null>(null)
  const turnRef = useRef<ModelTurnControl | null>(null)
  /** Ask for a new picture. */
  const redrawRef = useRef<() => void>(() => {})
  const [ready, setReady] = useState(false)
  const [turned, setTurned] = useState(false)
  const [error, setError] = useState('')
  const path = `/characters/${encodeURIComponent(character)}/base-body/shape`

  useEffect(() => {
    const mount = mountRef.current
    if (!mount) return
    let disposed = false
    const disposers: Array<() => void> = []
    void (async () => {
      try {
        const [THREE, { OrbitControls }, { createDaylightRig }, faces] = await Promise.all([
          import('three'), import('three/examples/jsm/controls/OrbitControls.js'), import('@anima/scene-render'),
          apiBytes(`${path}/faces`)])
        if (disposed) return
        const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
        disposers.push(() => { renderer.dispose(); renderer.domElement.remove() })
        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
        mount.appendChild(renderer.domElement)
        const scene = new THREE.Scene()
        const rig = createDaylightRig(THREE)
        scene.add(rig.hemi, rig.sun, rig.fill)
        const grid = new THREE.GridHelper(3, 6, 0x6e7681, 0x3d444d)
        scene.add(grid)
        disposers.push(() => { grid.geometry.dispose(); (grid.material as { dispose(): void }).dispose() })
        const figure = referenceFigure(THREE, REFERENCE_M)
        figure.position.x = -1
        scene.add(figure)
        disposers.push(() => disposeAids(figure))
        const geometry = new THREE.BufferGeometry()
        geometry.setIndex(new THREE.BufferAttribute(new Uint16Array(faces), 1))
        const material = new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0 })
        const body = new THREE.Mesh(geometry, material)
        body.frustumCulled = false
        body.matrixAutoUpdate = false
        scene.add(body)
        disposers.push(() => { geometry.dispose(); material.dispose() })
        const camera = new THREE.PerspectiveCamera(30, 1, 0.05, 50)
        camera.position.set(-0.25, 1.05, 4.3)
        const controls = new OrbitControls(camera, renderer.domElement)
        controls.target.set(-0.25, 0.92, 0)
        configureViewControls(THREE, controls)
        disposers.push(() => controls.dispose())
        let dirty = true
        const redraw = () => { dirty = true }
        controls.addEventListener('change', redraw)
        const turn = attachModelTurn(mount, { onChange: (pose) => { redraw(); setTurned(!isUpright(pose)) } })
        disposers.push(() => turn.dispose())
        const resize = () => {
          const width = mount.clientWidth || 1
          renderer.setSize(width, height)
          camera.aspect = width / height
          camera.updateProjectionMatrix()
          redraw()
        }
        resize()
        const observer = new ResizeObserver(resize)
        observer.observe(mount)
        disposers.push(() => observer.disconnect())
        let frame = 0, last = performance.now()
        const tick = (now: number) => {
          frame = requestAnimationFrame(tick)
          turn.tick((now - last) / 1000)
          last = now
          if (!dirty) return
          dirty = false
          body.matrix.fromArray(poseMatrix(turn.pose, [0, 0.9, 0]))
          body.matrixWorldNeedsUpdate = true
          body.visible = !!geometry.getAttribute('position')
          renderer.render(scene, camera)
        }
        frame = requestAnimationFrame(tick)
        disposers.push(() => cancelAnimationFrame(frame))
        geometryRef.current = geometry
        materialRef.current = material
        turnRef.current = turn
        redrawRef.current = redraw
        setReady(true)
      } catch (e) {
        if (!disposed) setError((e as Error).message)
      }
    })()
    return () => {
      disposed = true
      geometryRef.current = null
      materialRef.current = null
      turnRef.current = null
      setReady(false)
      for (const dispose of disposers.reverse()) dispose()
    }
  }, [height, path])

  useEffect(() => {
    if (!ready) return
    materialRef.current?.color.set(colour)
    redrawRef.current()
  }, [colour, ready])

  // The poll hands in a new object with the same values every few seconds: ask only for other values.
  const wish = JSON.stringify({ phenotypes: values.phenotypes, details: values.details })
  const wanted = useRef<string | null>(null)
  const asking = useRef(false)
  useEffect(() => {
    if (!ready) return
    wanted.current = wish
    if (asking.current) return
    asking.current = true
    void (async () => {
      const { BufferAttribute } = await import('three')
      while (wanted.current) {
        const next = wanted.current
        wanted.current = null
        try {
          const data = new Float32Array(await apiBytes(`${path}/preview`, JSON.parse(next)))
          const geometry = geometryRef.current
          if (!geometry) break
          geometry.setAttribute('position', new BufferAttribute(data, 3))
          geometry.computeVertexNormals()
          setError('')
          redrawRef.current()
        } catch (e) {
          setError((e as Error).message)
        }
      }
      asking.current = false
    })()
  }, [path, ready, wish, heightCm])

  return (
    <div>
      <div ref={mountRef} style={{ height, position: 'relative', overflow: 'hidden', borderRadius: 6,
        border: '1px solid var(--border, #30363d)', touchAction: 'none' }}>
        <div className="ga-hint" style={{ position: 'absolute', left: 8, top: 6, fontSize: 11, pointerEvents: 'none' }}>
          {t('Live preview of the sliders')} · {heightCm} cm · {t('Grey figure: 1.70 m, floor squares: 0.5 m')}
        </div>
        {error ? <div className="ga-hint" role="alert" style={{ position: 'absolute', left: 8, bottom: 6,
          color: 'var(--danger, #f85149)' }}>{error}</div> : null}
      </div>
      <ModelTurnHint subject="figure" turned={turned} onReset={() => turnRef.current?.reset()} />
    </div>
  )
}
