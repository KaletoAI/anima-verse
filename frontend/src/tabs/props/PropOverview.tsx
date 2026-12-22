import { useRef } from 'react'
import { Field } from '@anima/player-ui'
import { PropVariantStrip } from './PropVariantStrip'
import { SmallMotionForm } from './SmallMotionForm'
import { CATEGORY_DATALIST_ID, MOUNT_KINDS, type PropSurface, type PropSurfaceRect, type SmallMotion } from './propTypes'
import { draftValue, GENERAL_TARGET } from './pendingFields'
import type { PropWorkspace } from './usePropWorkspace'

const SURFACE_SVG_WIDTH = 220
const SURFACE_INNER_MAX_W = 188
const SURFACE_INNER_MAX_H = 156
const SURFACE_BOX_TOP = 10
const SURFACE_BOTTOM_PAD = 26
const SURFACE_GRID_M = 0.5
/** Server mirrors — `props.sanitize_block_pad` (−0.2 … 0.5 m per side; the
 *  server refuses anything outside). */
const BLOCK_PAD_MIN_M = -0.2
const BLOCK_PAD_MAX_M = 0.5
const BLOCK_PAD_STEP_M = 0.05

function r3(v: number): number {
  const out = Math.round(v * 1000) / 1000
  return Object.is(out, -0) ? 0 : out
}

function clampSurfaceRect(rect: PropSurfaceRect, footW: number, footD: number): PropSurfaceRect {
  const minW = Math.min(footW, 0.02)
  const minD = Math.min(footD, 0.02)
  const w = r3(Math.max(minW, Math.min(footW, rect.width_m)))
  const d = r3(Math.max(minD, Math.min(footD, rect.depth_m)))
  const maxX = Math.max(0, (footW - w) / 2)
  const maxZ = Math.max(0, (footD - d) / 2)
  const x = r3(Math.max(-maxX, Math.min(maxX, rect.x_m)))
  const z = r3(Math.max(-maxZ, Math.min(maxZ, rect.z_m)))
  return { x_m: x, z_m: z, width_m: w, depth_m: d }
}

function rectFromDrag(a: { x: number; z: number }, b: { x: number; z: number },
  footW: number, footD: number): PropSurfaceRect {
  const x0 = Math.round(Math.min(a.x, b.x) * 100) / 100
  const x1 = Math.round(Math.max(a.x, b.x) * 100) / 100
  const z0 = Math.round(Math.min(a.z, b.z) * 100) / 100
  const z1 = Math.round(Math.max(a.z, b.z) * 100) / 100
  return clampSurfaceRect({
    x_m: (x0 + x1) / 2,
    z_m: (z0 + z1) / 2,
    width_m: x1 - x0,
    depth_m: z1 - z0,
  }, footW, footD)
}

function gridOffsets(spanM: number): number[] {
  const half = spanM / 2
  const steps = Math.floor((half - 1e-6) / SURFACE_GRID_M)
  const out: number[] = []
  for (let k = -steps; k <= steps; k += 1) {
    out.push(r3(k * SURFACE_GRID_M))
  }
  return out
}

export function PropOverview({ workspace }: { workspace: PropWorkspace }) {
  const { t, nameNow, queueGeneral, categoryNow, tagsNow, swayNow,
    mountSuggested, mountNow, prop, shownVariant, queueVariant, variant,
    shownHasMesh, actions, shownDims, buf, variants, variantMax,
    meshesChanged, onVariantDeleted, generatingVariants, worldSeasons,
    currentSeason, prepareVariantOperation } = workspace
  const mountKnown = MOUNT_KINDS.some((mount) => mount.kind === mountNow)
  const mountInDraft = 'mount' in (buf.get(GENERAL_TARGET) || {})
  const surfaceNow = draftValue<PropSurface | null>(
    buf, GENERAL_TARGET, 'surface', prop.surface ?? null)
  const hasSurface = surfaceNow !== null
  const footW = Math.max(0.02, shownDims.width_m || prop.width_m || 1)
  const footD = Math.max(0.02, shownDims.depth_m || prop.depth_m || 1)
  const variantHeight = shownDims.height_m
  // The blocking footprint of the SHOWN variant — the server's formula
  // (`walk_blockers`: half = mesh / 2 + pad, per side).
  const blocksNow = draftValue<boolean>(buf, GENERAL_TARGET, 'blocks', !!prop.blocks)
  const motionNow = draftValue<SmallMotion | null>(buf, GENERAL_TARGET, 'prop_motion', prop.prop_motion ?? null)
  // A screen, hologram or effect moves by its own spec (Assets).
  const builtMotion = !!prop.tags?.includes('motion')
  const shelterNow = draftValue<boolean>(buf, GENERAL_TARGET, 'shelter', !!prop.shelter)
  const padNow = draftValue<number>(buf, GENERAL_TARGET, 'block_pad_m', prop.block_pad_m ?? 0)
  const meshW = shownDims.width_m || prop.width_m || 0
  const meshD = shownDims.depth_m || prop.depth_m || 0
  const blockW = r3(meshW + 2 * padNow)
  const blockD = r3(meshD + 2 * padNow)
  const dragRef = useRef<{ pointerId: number; start: { x: number; z: number }; moved: boolean } | null>(null)
  const pxPerM = Math.min(SURFACE_INNER_MAX_W / footW, SURFACE_INNER_MAX_H / footD)
  const boxW = footW * pxPerM
  const boxH = footD * pxPerM
  const boxX = (SURFACE_SVG_WIDTH - boxW) / 2
  const boxY = SURFACE_BOX_TOP
  const svgH = Math.round(boxY + boxH + SURFACE_BOTTOM_PAD)
  const drawnRect = surfaceNow?.rect ? clampSurfaceRect(surfaceNow.rect, footW, footD) : null
  const svgPoint = (svg: SVGSVGElement, clientX: number, clientY: number) => {
    const bounds = svg.getBoundingClientRect()
    const sx = (clientX - bounds.left) * (SURFACE_SVG_WIDTH / (bounds.width || SURFACE_SVG_WIDTH))
    const sy = (clientY - bounds.top) * (svgH / (bounds.height || svgH))
    return {
      x: Math.max(-footW / 2, Math.min(footW / 2, (sx - boxX) / pxPerM - footW / 2)),
      z: Math.max(-footD / 2, Math.min(footD / 2, (sy - boxY) / pxPerM - footD / 2)),
    }
  }
  const bindings = workspace.derivedBindings[shownVariant?.uid || ''] || []
  const places = new Set(bindings.flatMap(binding => binding.marker_ids)).size
  return <div className="ga-form prop-area-content">
    <h3>{t('Overview')}</h3>
    <p className="ga-hint">{t('Save applies object fields and geometry fields together.')}</p>
    <div className="prop-overview-short-fields">
    <Field label={t('Name')}>
      <input aria-label={t('Name')} className="ga-input" value={nameNow} onChange={(event) => queueGeneral({ name: event.target.value })} />
    </Field>
    <Field label={t('Category')}>
      <input aria-label={t('Category')} className="ga-input" list={CATEGORY_DATALIST_ID} value={categoryNow}
        onChange={(event) => queueGeneral({ category: event.target.value })} />
    </Field>
    <Field label={t('Tags (comma-separated)')}
      tip={t('Tag "walkable" lets figures stand on this prop; its surface is baked from the mesh.')}>
      <input aria-label={t('Tags (comma-separated)')} className="ga-input" value={tagsNow} onChange={(event) => queueGeneral({ tags: event.target.value })} />
    </Field>
    </div>
    {shownVariant && <Field label={t('Description / generation subject of the selected variant')}>
      <textarea aria-label={t('Description / generation subject of the selected variant')} className="ga-textarea" rows={5} value={shownVariant.description || ''}
        onChange={(event) => queueVariant(variant, { description: event.target.value })} />
    </Field>}
    <section className="prop-inspector-group">
      <h3>{t('Mount & wind')}</h3>
      <div className="prop-overview-short-fields">
      <Field label={t('Mount')} hint={t(!mountNow ? 'Unclassified'
        : !mountKnown ? 'Unknown mount value — choose a mount'
          : mountSuggested ? 'LLM suggestion — confirm or change'
            : mountInDraft ? 'Confirmation in draft — not saved yet' : 'Confirmed')}>
        <select aria-label={t('Mount')} className="ga-input" value={mountNow} onChange={(event) => queueGeneral({ mount: event.target.value })}>
          <option value="">{t('— unclassified —')}</option>
          {mountNow && !mountKnown && <option value={mountNow}>{t('Unknown value')}: {mountNow}</option>}
          {MOUNT_KINDS.map((mount) => <option key={mount.kind} value={mount.kind}>{t(mount.label)}</option>)}
        </select>
      </Field>
      {mountSuggested && <button type="button" className="ga-btn ga-btn-sm"
        disabled={!mountKnown}
        onClick={() => queueGeneral({ mount: mountNow })}>{t('Confirm suggestion in draft')}</button>}
      <Field label={t('Sway factor')}
        tip={t('1 = full wind motion of the surface; 0 = fixed. Applies to the entire prop.')}>
        <input aria-label={t('Sway factor')} className="ga-input" type="number" min={0} max={1} step={0.05} value={swayNow}
          onChange={(event) => {
            const value = event.currentTarget.valueAsNumber
            if (Number.isFinite(value)) queueGeneral({ sway_factor: Math.max(0, Math.min(1, value)) })
          }} />
      </Field>
      </div>
    </section>
    {/* WEATHER (Paket 4): whether every placement of this prop keeps the
        rain off what lies under it — no drops under its footprint and a drier
        ground there. A placement on the map may override it. */}
    <section className="prop-inspector-group">
      <h3>{t('Weather')}</h3>
      <label className="ga-form-row"
        title={t('No rain falls under any placement of this prop and the ground under it stays drier — for awnings, canopies, bridges and viaducts. The footprint is the mesh box seen from above. A placement on the map may say otherwise.')}>
        <input type="checkbox" checked={shelterNow}
          onChange={(event) => queueGeneral({ shelter: event.target.checked })} />
        {t('Rain shelter')}
      </label>
    </section>
    {/* MOTION (Paket 6): a fan, a lamp in the wind, a steaming stall, a warning light — for every placement. */}
    {!builtMotion && <section className="prop-inspector-group">
      <h3>{t('How it moves')}</h3>
      <SmallMotionForm propId={prop.id} value={motionNow} chosen="" rest={[{ id: '', label: t('Stands still') }]}
        onChange={(motion) => queueGeneral({ prop_motion: motion })} onRest={() => queueGeneral({ prop_motion: null })} />
      <p className="ga-hint">{t('For every placement of this prop; one on the map may move differently or stand still.')}</p>
    </section>}
    {/* WALKING (Harte Grenzen): whether every placement of this prop stops
        walkers by default, and how far its blocking box reaches past the
        mesh. The footprint line says what that means for the variant shown. */}
    <section className="prop-inspector-group">
      <h3>{t('Walking')}</h3>
      <label className="ga-form-row"
        title={t('Every placement of this prop stops walking figures, unless a placement on the map says otherwise. The blocking box is the mesh box plus the pad on each side.')}>
        <input type="checkbox" checked={blocksNow}
          onChange={(event) => queueGeneral({ blocks: event.target.checked })} />
        {t('Blocks walkers')}
      </label>
      {blocksNow && <>
        <div className="prop-overview-short-fields">
          <Field label={t('Pad per side (m)')}
            hint={t('Added to each side of the mesh box ({min} … {max} m); negative shrinks it. A person is about 0.5 m across.')
              .replace('{min}', String(BLOCK_PAD_MIN_M)).replace('{max}', String(BLOCK_PAD_MAX_M))}>
            <input aria-label={t('Pad per side (m)')} className="ga-input" type="number"
              min={BLOCK_PAD_MIN_M} max={BLOCK_PAD_MAX_M} step={BLOCK_PAD_STEP_M}
              value={padNow}
              onChange={(event) => {
                const value = event.currentTarget.valueAsNumber
                if (Number.isFinite(value)) {
                  queueGeneral({ block_pad_m: Math.max(BLOCK_PAD_MIN_M,
                    Math.min(BLOCK_PAD_MAX_M, r3(value))) })
                }
              }} />
          </Field>
        </div>
        <p className={'ga-hint' + (blockW <= 0 || blockD <= 0 ? ' ga-field-warn' : '')}>
          {blockW <= 0 || blockD <= 0
            ? t('Footprint: none — the pad shrinks the mesh box ({w0} × {d0} m) to nothing, so this prop stops nobody.')
              .replace('{w0}', meshW.toFixed(2)).replace('{d0}', meshD.toFixed(2))
            : t('Footprint: {w} × {d} m (mesh {w0} × {d0} m + {p} m pad per side)')
              .replace('{w}', blockW.toFixed(2)).replace('{d}', blockD.toFixed(2))
              .replace('{w0}', meshW.toFixed(2)).replace('{d0}', meshD.toFixed(2))
              .replace('{p}', padNow.toFixed(2))}
        </p>
      </>}
    </section>
    <section className="prop-inspector-group">
      <h3>{t('Storage surface')}</h3>
      <label className="ga-form-row">
        <input type="checkbox" checked={hasSurface} onChange={(event) => {
          if (!event.target.checked) {
            queueGeneral({ surface: null })
          } else {
            const start = Math.round(Math.max(0.01, Math.min(10, variantHeight || 0.75)) * 1000) / 1000
            queueGeneral({ surface: { height_m: start } })
          }
        }} />
        {t('Storage surface')}
      </label>
      {surfaceNow && <>
        <div className="prop-overview-short-fields">
          <Field label={t('Surface height (m)')}
            hint={`${t('Prop height {h} m').replace('{h}', variantHeight.toFixed(2))} · ${t('A table top is about 0.75 m; a person is 1.70 m')}`}>
            <input aria-label={t('Surface height (m)')} className="ga-input" type="number" min={0.01} max={10} step={0.01}
              value={surfaceNow.height_m}
              onChange={(event) => {
                const value = event.currentTarget.valueAsNumber
                if (Number.isFinite(value) && value > 0) {
                  queueGeneral({
                    surface: {
                      height_m: Math.min(10, r3(value)),
                      ...(surfaceNow.rect ? { rect: surfaceNow.rect } : {}),
                    },
                  })
                }
              }} />
          </Field>
        </div>
        <label className="ga-form-row">
          <input type="checkbox" checked={!!surfaceNow.rect} onChange={(event) => {
            if (!event.target.checked) {
              queueGeneral({ surface: { height_m: surfaceNow.height_m } })
            } else {
              queueGeneral({
                surface: {
                  height_m: surfaceNow.height_m,
                  rect: { x_m: 0, z_m: 0, width_m: r3(footW), depth_m: r3(footD) },
                },
              })
            }
          }} />
          {t('Only part of the top')}
        </label>
        {surfaceNow.rect && <>
          <div className="prop-overview-short-fields">
            <Field label={t('Offset X (m)')}>
              <input aria-label={t('Offset X (m)')} className="ga-input" type="number" step={0.01}
                value={surfaceNow.rect.x_m}
                onChange={(event) => {
                  const value = event.currentTarget.valueAsNumber
                  if (Number.isFinite(value) && surfaceNow.rect) {
                    queueGeneral({
                      surface: {
                        height_m: surfaceNow.height_m,
                        rect: { ...surfaceNow.rect, x_m: r3(value) },
                      },
                    })
                  }
                }} />
            </Field>
            <Field label={t('Offset Z (m)')}>
              <input aria-label={t('Offset Z (m)')} className="ga-input" type="number" step={0.01}
                value={surfaceNow.rect.z_m}
                onChange={(event) => {
                  const value = event.currentTarget.valueAsNumber
                  if (Number.isFinite(value) && surfaceNow.rect) {
                    queueGeneral({
                      surface: {
                        height_m: surfaceNow.height_m,
                        rect: { ...surfaceNow.rect, z_m: r3(value) },
                      },
                    })
                  }
                }} />
            </Field>
            <Field label={t('Width (m)')}>
              <input aria-label={t('Width (m)')} className="ga-input" type="number" min={0.02} step={0.01}
                value={surfaceNow.rect.width_m}
                onChange={(event) => {
                  const value = event.currentTarget.valueAsNumber
                  if (Number.isFinite(value) && value > 0.01 && surfaceNow.rect) {
                    queueGeneral({
                      surface: {
                        height_m: surfaceNow.height_m,
                        rect: { ...surfaceNow.rect, width_m: r3(value) },
                      },
                    })
                  }
                }} />
            </Field>
            <Field label={t('Depth (m)')}>
              <input aria-label={t('Depth (m)')} className="ga-input" type="number" min={0.02} step={0.01}
                value={surfaceNow.rect.depth_m}
                onChange={(event) => {
                  const value = event.currentTarget.valueAsNumber
                  if (Number.isFinite(value) && value > 0.01 && surfaceNow.rect) {
                    queueGeneral({
                      surface: {
                        height_m: surfaceNow.height_m,
                        rect: { ...surfaceNow.rect, depth_m: r3(value) },
                      },
                    })
                  }
                }} />
            </Field>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}>
            <svg
              aria-label={t('Top view of storage surface')}
              width={SURFACE_SVG_WIDTH}
              height={svgH}
              viewBox={`0 0 ${SURFACE_SVG_WIDTH} ${svgH}`}
              style={{ touchAction: 'none', cursor: 'crosshair', userSelect: 'none', display: 'block' }}
              onPointerDown={(event) => {
                if (event.button !== 0) return
                event.currentTarget.setPointerCapture?.(event.pointerId)
                dragRef.current = {
                  pointerId: event.pointerId,
                  start: svgPoint(event.currentTarget, event.clientX, event.clientY),
                  moved: false,
                }
              }}
              onPointerMove={(event) => {
                const drag = dragRef.current
                if (!drag || drag.pointerId !== event.pointerId) return
                const cur = svgPoint(event.currentTarget, event.clientX, event.clientY)
                drag.moved = true
                queueGeneral({
                  surface: {
                    height_m: surfaceNow.height_m,
                    rect: rectFromDrag(drag.start, cur, footW, footD),
                  },
                })
              }}
              onPointerUp={(event) => {
                const drag = dragRef.current
                if (!drag || drag.pointerId !== event.pointerId) return
                dragRef.current = null
                event.currentTarget.releasePointerCapture?.(event.pointerId)
                if (!drag.moved) return
                const cur = svgPoint(event.currentTarget, event.clientX, event.clientY)
                queueGeneral({
                  surface: {
                    height_m: surfaceNow.height_m,
                    rect: rectFromDrag(drag.start, cur, footW, footD),
                  },
                })
              }}
              onPointerCancel={(event) => {
                if (dragRef.current?.pointerId === event.pointerId) {
                  dragRef.current = null
                }
              }}
            >
              <rect
                x={boxX}
                y={boxY}
                width={boxW}
                height={boxH}
                fill="rgba(255, 255, 255, 0.04)"
                stroke="#6e7681"
                strokeWidth={1.25}
              />
              {gridOffsets(footW).map((gx) => {
                const x = boxX + (gx + footW / 2) * pxPerM
                return <line key={`gx-${gx}`} x1={x} y1={boxY} x2={x} y2={boxY + boxH}
                  stroke={gx === 0 ? 'rgba(255, 255, 255, 0.24)' : 'rgba(255, 255, 255, 0.12)'}
                  strokeWidth={1} />
              })}
              {gridOffsets(footD).map((gz) => {
                const y = boxY + (gz + footD / 2) * pxPerM
                return <line key={`gz-${gz}`} x1={boxX} y1={y} x2={boxX + boxW} y2={y}
                  stroke={gz === 0 ? 'rgba(255, 255, 255, 0.24)' : 'rgba(255, 255, 255, 0.12)'}
                  strokeWidth={1} />
              })}
              {drawnRect && <rect
                x={boxX + (drawnRect.x_m - drawnRect.width_m / 2 + footW / 2) * pxPerM}
                y={boxY + (drawnRect.z_m - drawnRect.depth_m / 2 + footD / 2) * pxPerM}
                width={drawnRect.width_m * pxPerM}
                height={drawnRect.depth_m * pxPerM}
                fill="rgba(46, 160, 67, 0.35)"
                stroke="#3fb950"
                strokeWidth={1.5}
              />}
              <line
                x1={boxX}
                y1={boxY + boxH}
                x2={boxX + boxW}
                y2={boxY + boxH}
                stroke="#58a6ff"
                strokeWidth={2.5}
              />
              <polygon
                points={`${boxX + boxW / 2 - 4},${boxY + boxH + 1} ${boxX + boxW / 2 + 4},${boxY + boxH + 1} ${boxX + boxW / 2},${boxY + boxH + 6}`}
                fill="#58a6ff"
              />
              <text
                x={boxX + boxW / 2}
                y={boxY + boxH + 18}
                textAnchor="middle"
                fontSize={11}
                fill="#8b949e"
              >
                {t('Front')}
              </text>
            </svg>
            <span className="ga-hint">
              {t('Footprint {w} × {d} m · 0.5 m grid — drag to draw')
                .replace('{w}', footW.toFixed(2))
                .replace('{d}', footD.toFixed(2))}
            </span>
          </div>
        </>}
      </>}
    </section>
    <section className="prop-inspector-group">
      <h3>{t('Variants & seasons')}</h3>
      <PropVariantStrip propId={prop.id} variants={variants} max={variantMax}
        selected={variant} onChanged={meshesChanged}
        onEditVariant={queueVariant} onDeleted={onVariantDeleted}
        generating={generatingVariants} worldSeasons={worldSeasons}
        currentSeason={currentSeason} prepareVariantOperation={prepareVariantOperation} />
    </section>
    <section className="prop-inspector-group prop-overview-status">
      <h3>{t('Model & actions')}</h3>
      <span>{t(shownHasMesh ? 'Model available for this variant' : 'This variant has no model yet')}</span>
      <span>{actions.length} {t('actions')} · {places} {t('places')}</span>
      {prop.measured?.tris ? <span className="ga-hint">
        {prop.measured.tris.toLocaleString()} {t('tris')}
        {prop.measured.uv_layers === 0 && (prop.measured.vertex_colors || 0) > 0 ? ` · ${t('no UVs, colour in the vertices')}` : ''}
      </span> : null}
      {prop.prompt && <span className="ga-hint" title={prop.prompt}>
        {t(prop.source === 'generated' ? 'Generated' : 'Source')}{prop.backend ? ` · ${prop.backend}` : ''}
      </span>}
    </section>
  </div>
}
