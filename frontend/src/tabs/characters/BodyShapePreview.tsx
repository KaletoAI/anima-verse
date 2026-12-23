/**
 * BodyShapePreview — the live body of the "Body shape" sliders: the surface the server computes for the draft
 * (`POST …/base-body/shape/preview`, raw float32 positions; the triangles once per mount) on a floor grid with 0.5 m
 * squares. The last three rows of the positions are the eyeballs: two centres and (radius, 0, 0). Picking a body region
 * moves the camera onto it, from the side it looks from. Nothing is saved and nothing is built.
 *
 * One request at a time: values that arrive while one runs replace each other and the last one is asked next, so a
 * dragged slider never queues requests. A picture is drawn only when something changed (no animation loop cost).
 */
import { useEffect, useRef, useState } from 'react'
import type { BufferGeometry, Mesh, MeshStandardMaterial } from 'three'
import { useI18n } from '../../i18n/I18nProvider'
import { apiBytes } from '../../lib/api'
import { attachModelTurn, configureViewControls, isUpright, poseMatrix } from '../../lib/modelTurn'
import type { ModelTurnControl } from '../../lib/modelTurn'
import { ModelTurnHint } from '../../components/ModelTurnHint'
import type { ShapeValues } from './bodyShapeModel'

/** What the camera shows per slider group: the middle and the height of the picture, as shares of the body height. */
const VIEWS: Record<string, [middle: number, tall: number]> = {
  body: [0.5, 1.3], torso: [0.72, 0.6], chest: [0.74, 0.34], hips: [0.52, 0.42], arms: [0.68, 0.75], legs: [0.25, 0.62],
  head: [0.925, 0.24], eyes: [0.935, 0.09], nose: [0.92, 0.13], mouth: [0.9, 0.13], skin: [0.5, 1.3],
}
const FOV = 30
/** Iris and pupil on the eyeball, in metres (`skin.IRIS_R`, `skin.PUPIL_R`). */
const IRIS_M = 0.006, PUPIL_M = 0.0024

export function BodyShapePreview({ character, values, colour, eyeColour, focus, heightCm, height = 600 }: {
  character: string
  values: ShapeValues
  /** The skin colour (`skinColour`). */
  colour: string
  eyeColour: string
  /** The open slider group: the camera shows that region. */
  focus: string
  heightCm: number
  height?: number
}) {
  const { t } = useI18n()
  const mountRef = useRef<HTMLDivElement>(null)
  const geometryRef = useRef<BufferGeometry | null>(null)
  const materialRef = useRef<MeshStandardMaterial | null>(null)
  const eyesRef = useRef<Mesh[]>([])
  const lookRef = useRef<(middle: number, tall: number) => void>(() => {})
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
        const geometry = new THREE.BufferGeometry()
        geometry.setIndex(new THREE.BufferAttribute(new Uint16Array(faces), 1))
        const material = new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0 })
        const body = new THREE.Mesh(geometry, material)
        body.frustumCulled = false
        body.matrixAutoUpdate = false
        scene.add(body)
        // a ball of radius 1 whose pole looks forward, coloured by the distance from it
        const ball = new THREE.SphereGeometry(1, 48, 96).rotateX(Math.PI / 2)
        const eyeMaterial = new THREE.MeshStandardMaterial({ roughness: 0.25, metalness: 0, vertexColors: true })
        const eyes = [0, 1].map(() => {
          const eye = new THREE.Mesh(ball, eyeMaterial)
          eye.visible = false
          body.add(eye)
          return eye
        })
        disposers.push(() => { geometry.dispose(); material.dispose(); ball.dispose(); eyeMaterial.dispose() })
        const camera = new THREE.PerspectiveCamera(FOV, 1, 0.02, 50)
        const controls = new OrbitControls(camera, renderer.domElement)
        controls.target.set(0, 0.9, 0)
        camera.position.set(0, 1, 4)
        const look = (middle: number, tall: number) => {
          const from = camera.position.clone().sub(controls.target).normalize()
          const fit = tall / Math.min(1, camera.aspect * 1.2)
          controls.target.set(0, middle, 0)
          // the body stands out in front of its axis, the more of it the picture shows
          camera.position.copy(controls.target).addScaledVector(from, fit / 2 / Math.tan((FOV * Math.PI) / 360) + Math.min(0.12, fit / 4))
          controls.update()
          dirty = true
        }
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
        eyesRef.current = eyes
        lookRef.current = look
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
      eyesRef.current = []
      lookRef.current = () => {}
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

  const tall = heightCm / 100
  useEffect(() => {
    if (!ready) return
    const [middle, share] = VIEWS[focus] ?? VIEWS.body
    lookRef.current(middle * tall, share * tall)
  }, [focus, ready, tall])

  const [eyeRadius, setEyeRadius] = useState(0)
  useEffect(() => {
    const ball = eyesRef.current[0]?.geometry
    if (!ready || !ball || !eyeRadius) return
    let alive = true
    void import('three').then(({ BufferAttribute, Color }) => {
      if (!alive) return
      const at = ball.getAttribute('position')
      const paint = { white: new Color('#e9e4df'), iris: new Color(eyeColour), pupil: new Color('#0b0908') }
      const data = new Float32Array(at.count * 3)
      for (let i = 0; i < at.count; i++) {
        const off = at.getZ(i) > 0 ? Math.hypot(at.getX(i), at.getY(i)) * eyeRadius : 1
        const c = off < PUPIL_M ? paint.pupil : off < IRIS_M ? paint.iris : paint.white
        data.set([c.r, c.g, c.b], 3 * i)
      }
      ball.setAttribute('color', new BufferAttribute(data, 3))
      redrawRef.current()
    })
    return () => { alive = false }
  }, [eyeColour, eyeRadius, ready])

  // The poll hands in a new object with the same values every few seconds: ask only for other values.
  const wish = JSON.stringify({ phenotypes: values.phenotypes, details: values.details, head: values.head?.id ?? '' })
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
          const end = data.length - 9
          geometry.setAttribute('position', new BufferAttribute(data.slice(0, end), 3))
          eyesRef.current.forEach((eye, i) => {
            eye.position.set(data[end + 3 * i], data[end + 3 * i + 1], data[end + 3 * i + 2])
            eye.scale.setScalar(data[end + 6])
            eye.visible = true
          })
          setEyeRadius(Math.round(data[end + 6] * 1e4) / 1e4)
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
          {t('Live preview of the sliders')} · {heightCm} cm · {t('Floor squares: 0.5 m')}
        </div>
        {error ? <div className="ga-hint" role="alert" style={{ position: 'absolute', left: 8, bottom: 6,
          color: 'var(--danger, #f85149)' }}>{error}</div> : null}
      </div>
      <ModelTurnHint subject="figure" turned={turned} onReset={() => turnRef.current?.reset()} />
    </div>
  )
}
