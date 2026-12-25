import { FIGURE_HEIGHT_M } from '@anima/scene-render'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Field } from '@anima/player-ui'
import {
  MeshBackendDialog, type MeshBackend, type MeshGenerateOpts,
} from '../../components/MeshBackendDialog'
import { useI18n } from '../../i18n/I18nProvider'
import { apiDelete, apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { Model3DViewer } from '../characters/Model3DViewer'
import { parseItemSize } from './itemSize'
import type { DraftItem, Item } from './itemsModel'
import { useConfirm } from '../../lib/useConfirm'

interface MeshStatus {
  status: 'none' | 'running' | 'done' | 'failed'
  /** While running: 'image' = the item image is rendered first. */
  step?: string
  error?: string
  version?: string
  bbox?: number[]
  copied_from?: string
  backend?: string
  tris?: number
  face_num?: number
  tris_delivered?: number
  reduced_from?: number
  reduce_passes?: number
  reduce_error?: string
  texture_px?: number
  texture_size?: number[]
  texture_mime?: string
  texture_bytes?: number
  texture_error?: string
  auto_error?: string
}

interface ReduceResponse {
  status: 'queued' | 'unchanged'
  tris?: number
}

interface CopyCandidate {
  id: string
  name: string
}

const DEFAULT_WORLD_SIZE_M = 0.25
const DEFAULT_FACE_NUM = 20000
const MIN_FACE_NUM = 500
const MAX_FACE_NUM = 200000
const DEFAULT_TEXTURE_PX = 1024
const MIN_TEXTURE_PX = 256
const MAX_TEXTURE_PX = 4096
const REDUCE_TOLERANCE = 1.05
const POLL_INTERVAL_MS = 2000

function bboxDimensions(bbox?: number[]): [number, number, number] | null {
  if (!bbox || bbox.length < 6) return null
  const dx = Math.abs(bbox[3] - bbox[0])
  const dy = Math.abs(bbox[4] - bbox[1])
  const dz = Math.abs(bbox[5] - bbox[2])
  if (!Number.isFinite(dx) || !Number.isFinite(dy) || !Number.isFinite(dz)) return null
  return [dx, dy, dz]
}

/** `item` is the stored one; the world placement (`placeable`, `sizeText`) belongs to the item's draft and is stored by
 *  its Save, which makes nothing. `onImageMade`: "Make image and mesh" may have given the item its picture. */
export function ItemMeshTab({ item, placeable, sizeText, onUpdate, onImageMade }: {
  item: Item
  placeable: boolean
  sizeText: string
  onUpdate: <K extends keyof DraftItem>(key: K, value: DraftItem[K]) => void
  onImageMade: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()

  const [meshStatus, setMeshStatus] = useState<MeshStatus | null>(null)
  const [faceCountText, setFaceCountText] = useState(String(DEFAULT_FACE_NUM))
  const [textureSizeText, setTextureSizeText] = useState(String(DEFAULT_TEXTURE_PX))
  const [busy, setBusy] = useState(false)
  const { ask, dialog: confirmDialog } = useConfirm()
  const [backendDialogOpen, setBackendDialogOpen] = useState(false)
  const [meshBackends, setMeshBackends] = useState<MeshBackend[]>([])
  const [defaultMeshBackend, setDefaultMeshBackend] = useState('')

  const [pickerOpen, setPickerOpen] = useState(false)
  const [pickerLoading, setPickerLoading] = useState(false)
  const [candidates, setCandidates] = useState<CopyCandidate[]>([])

  const [viewerBounds, setViewerBounds] = useState<[number, number, number] | null>(null)
  const [showRefFigure, setShowRefFigure] = useState(true)

  const mountedRef = useRef(true)
  useEffect(() => {
    mountedRef.current = true
    return () => { mountedRef.current = false }
  }, [])

  useEffect(() => {
    setBackendDialogOpen(false)
    setPickerOpen(false)
    setViewerBounds(null)
  }, [item.id])

  const loadStatus = useCallback(async () => {
    try {
      const st = await apiGet<MeshStatus>(`/inventory/items/${encodeURIComponent(item.id)}/mesh/status`)
      if (mountedRef.current) setMeshStatus(st)
    } catch (e) {
      if (mountedRef.current) toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [item.id, t, toast])

  useEffect(() => {
    setMeshStatus(null)
    void loadStatus()
  }, [loadStatus])

  const isRunning = meshStatus?.status === 'running'
  useEffect(() => {
    if (!isRunning) return
    const timer = window.setInterval(() => {
      void loadStatus()
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [isRunning, loadStatus])

  // The image step of "Make image and mesh" is over: the list has the picture.
  const makingImage = isRunning && meshStatus?.step === 'image'
  const onImageMadeRef = useRef(onImageMade)
  onImageMadeRef.current = onImageMade
  useEffect(() => (makingImage ? () => onImageMadeRef.current() : undefined), [makingImage])

  const parsedFaceCount = Number(faceCountText.trim())
  const faceNum =
    faceCountText.trim() !== '' && Number.isFinite(parsedFaceCount)
      ? Math.min(MAX_FACE_NUM, Math.max(MIN_FACE_NUM, Math.round(parsedFaceCount)))
      : DEFAULT_FACE_NUM

  const parsedTextureSize = Number(textureSizeText.trim())
  const texturePx =
    textureSizeText.trim() !== '' && Number.isFinite(parsedTextureSize)
      ? Math.min(MAX_TEXTURE_PX, Math.max(MIN_TEXTURE_PX, Math.round(parsedTextureSize)))
      : DEFAULT_TEXTURE_PX

  const loadMeshBackends = useCallback(async () => {
    try {
      const data = await apiGet<{ backends?: MeshBackend[]; default?: string }>(
        '/inventory/items/mesh-backends',
      )
      if (!mountedRef.current) return
      setMeshBackends(Array.isArray(data?.backends) ? data.backends : [])
      setDefaultMeshBackend(typeof data?.default === 'string' ? data.default : '')
    } catch {
      if (!mountedRef.current) return
      setMeshBackends([])
      setDefaultMeshBackend('')
    }
  }, [])

  useEffect(() => {
    void loadMeshBackends()
  }, [loadMeshBackends])

  const openGenerateDialog = useCallback(() => {
    setBackendDialogOpen(true)
    void loadMeshBackends()
  }, [loadMeshBackends])

  const startGenerate = useCallback(async (backend: string, opts?: MeshGenerateOpts) => {
    setBackendDialogOpen(false)
    setBusy(true)
    const chosenFaces = opts?.face_num ?? faceNum
    const chosenTexturePx = opts?.texture_size ?? texturePx
    try {
      await apiPost(`/inventory/items/${encodeURIComponent(item.id)}/mesh/generate`, {
        face_num: chosenFaces,
        texture_px: chosenTexturePx,
        ...(backend ? { backend } : {}),
      })
      toast(t('Mesh queued'))
      await loadStatus()
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [faceNum, item.id, loadStatus, t, texturePx, toast])

  const makeAssets = useCallback(async () => {
    setBusy(true)
    try {
      const res = await apiPost<{ status: string }>(`/inventory/items/${encodeURIComponent(item.id)}/make-assets`, {})
      toast(res.status === 'present' ? t('The item has its mesh already') : t('Started'))
      await loadStatus()
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [item.id, loadStatus, t, toast])

  const startReduce = useCallback(async () => {
    setBusy(true)
    try {
      const res = await apiPost<ReduceResponse>(
        `/inventory/items/${encodeURIComponent(item.id)}/mesh/reduce`,
        { face_num: faceNum, texture_px: texturePx },
      )
      if (res?.status === 'unchanged') {
        toast(t('Already at or below {n} faces').replace('{n}', faceNum.toLocaleString()))
      } else {
        toast(t('Reduction queued'))
      }
      await loadStatus()
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [faceNum, item.id, loadStatus, t, texturePx, toast])

  const openCopyPicker = useCallback(async () => {
    if (pickerOpen) {
      setPickerOpen(false)
      return
    }
    setPickerOpen(true)
    setPickerLoading(true)
    setCandidates([])
    try {
      const data = await apiGet<{ items?: Item[] }>('/inventory/items?include_shared=1')
      const others = (data.items || [])
        .filter((it) => it.id !== item.id && (it.image || it.world_placeable))
        .sort((a, b) => (a.name || a.id).localeCompare(b.name || b.id))
      const found: CopyCandidate[] = []
      const batchSize = 6
      for (let i = 0; i < others.length; i += batchSize) {
        if (!mountedRef.current) return
        const slice = others.slice(i, i + batchSize)
        const results = await Promise.all(
          slice.map(async (it) => {
            try {
              const meta = await apiGet<MeshStatus>(
                `/inventory/items/${encodeURIComponent(it.id)}/model/meta`,
              )
              return meta && meta.version ? { id: it.id, name: it.name || it.id } : null
            } catch {
              return null
            }
          }),
        )
        for (const r of results) {
          if (r) found.push(r)
        }
      }
      if (mountedRef.current) setCandidates(found)
    } catch (e) {
      if (mountedRef.current) toast((e as Error).message, 'error')
    } finally {
      if (mountedRef.current) setPickerLoading(false)
    }
  }, [item.id, pickerOpen, toast])

  const copyFromItem = useCallback(async (fromItemId: string) => {
    setBusy(true)
    try {
      await apiPost(`/inventory/items/${encodeURIComponent(item.id)}/mesh/copy`, {
        from_item_id: fromItemId,
      })
      toast(t('Mesh copied'))
      setPickerOpen(false)
      await loadStatus()
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [item.id, loadStatus, t, toast])

  const deleteMesh = useCallback(async () => {
    setBusy(true)
    try {
      await apiDelete(`/inventory/items/${encodeURIComponent(item.id)}/mesh`)
      toast(t('Mesh deleted'))
      setViewerBounds(null)
      await loadStatus()
    } catch (e) {
      toast((e as Error).message, 'error')
    } finally {
      if (mountedRef.current) setBusy(false)
    }
  }, [item.id, loadStatus, t, toast])

  const hasImage = Boolean(item.image)
  const hasMesh = Boolean(meshStatus?.version)
  const canPreview = meshStatus?.status === 'done' && Boolean(meshStatus.version)
  const maxTextureEdge =
    Array.isArray(meshStatus?.texture_size) && meshStatus.texture_size.length >= 2
      ? Math.max(meshStatus.texture_size[0] || 0, meshStatus.texture_size[1] || 0)
      : 0
  const canReduce =
    hasMesh &&
    ((typeof meshStatus?.tris === 'number' && meshStatus.tris > faceNum * REDUCE_TOLERANCE) ||
      maxTextureEdge > texturePx)

  const typedSize = parseItemSize(sizeText)
  const effectiveSizeM =
    typedSize.ok && typedSize.value !== null
      ? typedSize.value
      : (item.world_size_m && item.world_size_m > 0 ? item.world_size_m : DEFAULT_WORLD_SIZE_M)

  const bboxSize = viewerBounds ?? bboxDimensions(meshStatus?.bbox)
  const maxEdge = bboxSize ? Math.max(bboxSize[0], bboxSize[1], bboxSize[2]) : 0
  const figureHeight = maxEdge > 0 && effectiveSizeM > 0 ? (FIGURE_HEIGHT_M * maxEdge) / effectiveSizeM : 0

  const statusText = (() => {
    if (meshStatus?.auto_error && meshStatus.status === 'none') {
      return t('No mesh yet — making image and mesh failed: {error}').replace('{error}', meshStatus.auto_error)
    }
    if (!meshStatus || meshStatus.status === 'none') return t('No mesh yet')
    if (makingImage) return t('Rendering the item image, the mesh follows…')
    if (meshStatus.status === 'running') return t('Generating mesh…')
    if (meshStatus.status === 'failed') {
      return meshStatus.error
        ? `${t('Mesh generation failed')}: ${meshStatus.error}`
        : t('Mesh generation failed')
    }
    const parts = [t('Mesh ready')]
    if (typeof meshStatus.tris === 'number' && meshStatus.tris > 0) {
      parts.push(t('{n} faces').replace('{n}', meshStatus.tris.toLocaleString()))
    }
    const texW = meshStatus.texture_size?.[0]
    const texH = meshStatus.texture_size?.[1]
    if (typeof texW === 'number' && typeof texH === 'number' && texW > 0 && texH > 0) {
      parts.push(
        t('{w}×{h} px')
          .replace('{w}', String(texW))
          .replace('{h}', String(texH)),
      )
    }
    if (meshStatus.backend) parts.push(meshStatus.backend)
    if (meshStatus.copied_from) {
      parts.push(t('Copied from {id}').replace('{id}', meshStatus.copied_from))
    }
    return parts.join(' · ')
  })()

  return (
    <div className="ga-form" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <div className="ga-section">
        <div className="ga-form-section-label">{t('World placement')}</div>
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 260px))',
            gap: 12,
            alignItems: 'start',
          }}
        >
          <Field label={t('Placeable in the world')}>
            <label className="ga-form-check" style={{ marginTop: 6 }}>
              <input
                type="checkbox"
                checked={placeable}
                onChange={(e) => onUpdate('world_placeable', e.target.checked)}
              />
              {t('Placeable in the world')}
            </label>
          </Field>
          <Field
            label={t('Size — longest edge (m)')}
            hint={t('Default 0.25 m. A key is about 0.08 m, a book 0.25 m, a chair 0.9 m, a person 1.70 m.')}
          >
            <input
              className="ga-input"
              type="text"
              inputMode="decimal"
              aria-invalid={!typedSize.ok}
              placeholder="0.25"
              style={{ maxWidth: 140 }}
              value={sizeText}
              onChange={(e) => onUpdate('world_size_text', e.target.value)}
            />
          </Field>
        </div>
      </div>

      <div className="ga-section">
        <div className="ga-form-section-label">{t('3D mesh')}</div>
        <div className="ga-form-hint" role="status" style={{ marginBottom: 8 }}>
          {statusText}
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <span className="ga-form-hint">{t('Face count')}</span>
            <input
              className="ga-input"
              type="number"
              min={MIN_FACE_NUM}
              max={MAX_FACE_NUM}
              step={1000}
              style={{ width: 110 }}
              disabled={isRunning || busy}
              value={faceCountText}
              onChange={(e) => setFaceCountText(e.target.value)}
              onBlur={() => setFaceCountText(String(faceNum))}
            />
          </label>
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <span className="ga-form-hint">{t('Texture size (px)')}</span>
            <input
              className="ga-input"
              type="number"
              min={MIN_TEXTURE_PX}
              max={MAX_TEXTURE_PX}
              step={256}
              style={{ width: 110 }}
              disabled={isRunning || busy}
              value={textureSizeText}
              onChange={(e) => setTextureSizeText(e.target.value)}
              onBlur={() => setTextureSizeText(String(texturePx))}
            />
          </label>
          {hasMesh ? null : (
            <button
              type="button"
              className="ga-btn ga-btn-sm ga-btn-primary"
              disabled={!item.world_placeable || isRunning || busy}
              title={item.world_placeable
                ? t('Renders the item image if there is none, then makes the mesh with the default settings')
                : t('First save the item as placeable in the world')}
              onClick={() => { void makeAssets() }}
            >
              {t('Make image and mesh')}
            </button>
          )}
          <button
            type="button"
            className={`ga-btn ga-btn-sm${hasMesh ? ' ga-btn-primary' : ''}`}
            disabled={!hasImage || isRunning || busy}
            onClick={openGenerateDialog}
          >
            {hasMesh ? t('Regenerate mesh') : t('Generate mesh')}
          </button>
          {canReduce ? (
            <button
              type="button"
              className="ga-btn ga-btn-sm"
              disabled={isRunning || busy}
              title={t('Reduce to {n} faces and a {px} px texture')
                .replace('{n}', faceNum.toLocaleString())
                .replace('{px}', String(texturePx))}
              onClick={() => { void startReduce() }}
            >
              {t('Reduce mesh')}
            </button>
          ) : null}
          <button
            type="button"
            className="ga-btn ga-btn-sm"
            disabled={isRunning || busy}
            onClick={() => { void openCopyPicker() }}
          >
            {t('Use mesh of another item')}
          </button>
          {hasMesh ? (
            <button
              type="button"
              className="ga-btn ga-btn-sm ga-btn-danger"
              disabled={isRunning || busy}
              onClick={() => ask({ title: t('Delete mesh'), message: t('Delete mesh?'), run: deleteMesh })}
            >
              {t('Delete mesh')}
            </button>
          ) : null}
        </div>
        {!hasImage ? (
          <div className="ga-form-hint" style={{ marginTop: 6 }}>
            {t('Generate the item image first')}
          </div>
        ) : null}

        {confirmDialog}

        {pickerOpen ? (
          <div
            style={{
              marginTop: 10,
              padding: 10,
              border: '1px solid var(--ga-border, #30363d)',
              borderRadius: 6,
              maxWidth: 420,
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <strong>{t('Use mesh of another item')}</strong>
              <button
                type="button"
                className="ga-btn ga-btn-sm"
                onClick={() => setPickerOpen(false)}
              >
                {t('Close')}
              </button>
            </div>
            {pickerLoading ? (
              <div className="ga-form-hint">{t('Checking available meshes…')}</div>
            ) : candidates.length === 0 ? (
              <div className="ga-form-hint">{t('No other items with a mesh found.')}</div>
            ) : (
              <ul className="ga-list" style={{ maxHeight: 200, overflowY: 'auto', margin: 0 }}>
                {candidates.map((cand) => (
                  <li key={cand.id}>
                    <button
                      type="button"
                      className="ga-list-row"
                      disabled={busy}
                      onClick={() => { void copyFromItem(cand.id) }}
                    >
                      <span className="ga-list-row-main">
                        <strong>{cand.name}</strong>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ) : null}
      </div>

      {canPreview && meshStatus?.version ? (
        <div className="ga-section">
          <div className="ga-form-section-label">{t('3D preview')}</div>
          <Model3DViewer
            url={`/inventory/items/${encodeURIComponent(item.id)}/model?v=${encodeURIComponent(meshStatus.version)}`}
            format="glb"
            height={360}
            onBounds={(b) => setViewerBounds(b.size)}
            figureHeight={figureHeight}
            scaleFigure={showRefFigure && figureHeight > 0}
          />
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', marginTop: 6 }}>
            <label
              className="ga-hint"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}
            >
              <input
                type="checkbox"
                checked={showRefFigure}
                onChange={(e) => setShowRefFigure(e.target.checked)}
              />
              {t('Reference figure (1.70 m)')}
            </label>
            {bboxSize ? (
              <span className="ga-hint">
                {t('Longest edge in the world: {size} m (mesh bbox: {x} × {y} × {z})')
                  .replace('{size}', effectiveSizeM.toFixed(2))
                  .replace('{x}', bboxSize[0].toFixed(2))
                  .replace('{y}', bboxSize[1].toFixed(2))
                  .replace('{z}', bboxSize[2].toFixed(2))}
              </span>
            ) : null}
          </div>
        </div>
      ) : null}
      <MeshBackendDialog
        open={backendDialogOpen}
        title={hasMesh ? t('Regenerate mesh') : t('Generate mesh')}
        backends={meshBackends}
        defaultBackend={
          defaultMeshBackend || (meshBackends.length === 1 ? meshBackends[0].name : '')
        }
        defaultTextureSize={texturePx}
        faceTargets={{ high: faceNum }}
        onGenerate={(backend, opts) => { void startGenerate(backend, opts) }}
        onClose={() => setBackendDialogOpen(false)}
      />
    </div>
  )
}
