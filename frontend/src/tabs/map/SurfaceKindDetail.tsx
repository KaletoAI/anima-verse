/**
 * SurfaceKindDetail — every stored version of ONE texture kind: thumbnail,
 * provenance, physical edge length, the ⭐ activation (what the 3D client
 * gets) and the armed two-step delete.
 *
 * The generator (backend + prompts + actions) is slotted in by the container
 * (`generateForm`) and sits WITH the properties, not as an island below the
 * versions: the selected entry shows its own prompts and starts a run there.
 */
import type { ReactNode } from 'react'
import { DetailToolbar } from '../../components/DetailToolbar'
import { Field } from '@anima/player-ui'
import { openLightbox } from '../../components/Lightbox'
import { SurfaceMaterialPreview } from './SurfaceMaterialPreview'
import { useI18n } from '../../i18n/I18nProvider'
import { CLASS_DEFAULTS, CLASS_DIALS, CLASS_HINTS, SURFACE_PROMPT_CONTEXT,
  dateShort, madeWith } from './surfaceTypes'
import { useClockSettings } from '../../lib/clockFormat'
import type { SurfacePbrMode, TexGroup, TexVersion } from './surfaceTypes'

interface SurfaceKindDetailProps {
  group: TexGroup
  /** A generation for this kind is running. */
  pending: boolean
  /** Version filenames with a running PBR map job. */
  mapsPending?: string[]
  /** Cache buster for the thumbnails — bumped after a generation/upload. */
  cacheBump: number
  /** Filename armed for deletion ('' = none). */
  armedDel: string
  onSize: (filename: string, raw: string) => void
  /** Select a version — for the seasonless default, or for ONE season slot
   *  (E2c). An empty filename with a season clears that slot again. */
  onSelect: (filename: string, season?: string) => void
  onGenerateMaps: (filename: string) => void
  onRemove: (filename: string) => void
  onZoom: (version: TexVersion) => void
  onUpload: () => void
  /** Persist name / description / material class / PBR mode. The ID is not editable. */
  onMeta: (meta: { name?: string; description?: string
                   material?: Record<string, unknown>
                   pbr?: SurfacePbrMode }) => void
  /** The world's season NAMES; empty = no seasons, no season controls. */
  worldSeasons?: string[]
  /** The season the world is in right now (for the "shown now" marker). */
  currentSeason?: string
  generateForm: ReactNode
}

export function SurfaceKindDetail({
  group, pending, mapsPending = [], cacheBump, armedDel, onSize, onSelect,
  onGenerateMaps, onRemove, onZoom, onUpload, onMeta, worldSeasons = [],
  currentSeason = '', generateForm,
}: SurfaceKindDetailProps) {
  // Subscribe to the shared clock settings so the stamps above re-render
  // once the server-configured format and timezone arrive.
  useClockSettings()
  const { t } = useI18n()
  const mat = (group.material || {}) as Record<string, unknown>
  // The version the 3D client gets — the preview must show THAT one under the
  // effective PBR mode (`relief`: original colour + normal/ORM without AO;
  // `full`: delit basecolor + normal/ORM with AO; `off`: original without maps).
  const active = group.versions.find((v) => v.active) || group.versions[0]
  const activeStem = active ? active.filename.replace(/\.[^.]+$/, '') : ''
  const activeHasMaps = !!active && (['basecolor', 'normal', 'orm', 'height'] as const)
    .every((m) => (active.maps || []).includes(m))
  const storedPbr: SurfacePbrMode = group.pbr_mode || 'relief'
  const pbrForcedOff = Boolean(group.pbr_forced_off)
  const effectivePbr: SurfacePbrMode = (!activeHasMaps || pbrForcedOff) ? 'off' : storedPbr
  const activePreviewUrl = active
    ? (effectivePbr === 'full'
        ? `/assets/surface-textures/maps/${encodeURIComponent(activeStem)}/basecolor?v=${cacheBump}`
        : `${active.url}?v=${cacheBump}`)
    : undefined
  const activePreviewMaps = effectivePbr !== 'off' ? {
    normal: `/assets/surface-textures/maps/${encodeURIComponent(activeStem)}/normal?v=${cacheBump}`,
    orm: `/assets/surface-textures/maps/${encodeURIComponent(activeStem)}/orm?v=${cacheBump}`,
    height: `/assets/surface-textures/maps/${encodeURIComponent(activeStem)}/height?v=${cacheBump}`,
  } : null
  const cls = (group.material?.class as string) || 'matte'
  /** Patch ONE dial — the whole declaration travels, the server clamps it. */
  const setMat = (key: string, value: unknown) => onMeta({
    material: { ...CLASS_DEFAULTS[cls], ...mat, class: cls, [key]: value },
  })

  return (
    <>
      <DetailToolbar
        title={group.name || group.kind}
        extra={
          <button type="button" className="ga-btn ga-btn-sm" onClick={onUpload}
            title={t('Upload a new version for this kind (JPEG/PNG/WebP, seamless, top-down)')}>
            ⬆ {t('Upload version')}
          </button>
        }
      />
      {/* Two columns: the fields left, what they PRODUCE right. A texture is
          judged by looking at it tiled, not by reading its numbers. */}
      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start',
        flexWrap: 'wrap' }}>
      <div className="ga-form" style={{ flex: '1 1 380px', minWidth: 0 }}>
        <div className="ga-form-section-label">{t('Properties')}</div>
        <div className="ga-form-row">
          <Field label={t('Name')}
            hint={t('Free text, spaces welcome — this is what every picker shows. Rename it whenever you like.')}>
            <input
              key={`name-${group.kind}-${group.name || ''}`}
              className="ga-input"
              defaultValue={group.name || ''}
              placeholder={group.kind}
              onBlur={(e) => {
                if (e.target.value.trim() !== (group.name || ''))
                  onMeta({ name: e.target.value })
              }}
              onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
            />
          </Field>
          <Field label={t('ID')} compact
            hint={t('Fixed — it sits in file names and in world data.')}>
            <input
              className="ga-input"
              style={{ width: 130 }}
              value={group.kind}
              readOnly
              title={t('The id the terrain field, the level/room floor kinds and the blends point at. Changing it would be a data migration, so it stays — and it never reaches a prompt.')}
            />
          </Field>
        </div>
        <Field label={t('Description')} help="surface_prompt"
          promptContext={SURFACE_PROMPT_CONTEXT}
          hint={t('The one text that goes into the prompt of new versions.')}>
          <textarea
            key={`desc-${group.kind}-${group.description || ''}`}
            className="ga-textarea"
            rows={2}
            defaultValue={group.description || ''}
            placeholder={t('What the texture shows, e.g. "seamless rubber flooring with a fine round-stud pattern"')}
            onBlur={(e) => {
              if (e.target.value.trim() !== (group.description || ''))
                onMeta({ description: e.target.value })
            }}
          />
        </Field>
        {/* How the kind is LIT. A water surface is not recognised by its
            colour but by what it reflects and how it moves — the class says
            so once, and BOTH renderers build the same material from it. */}
        <Field label={t('Material')} hint={t(CLASS_HINTS[cls] || CLASS_HINTS.matte)}>
          <select
            className="ga-input"
            style={{ maxWidth: 220 }}
            value={cls}
            onChange={(e) => {
              const next = e.target.value
              // Switching class keeps whatever the new one shares with the
              // old (a tint stays a tint); the server drops the rest.
              onMeta({
                material: next === 'matte'
                  ? { class: 'matte' }
                  : { ...CLASS_DEFAULTS[next], ...mat, class: next },
              })
            }}
          >
            <option value="matte">{t('Matte (default)')}</option>
            <option value="water">{t('Water')}</option>
            <option value="ice">{t('Ice')}</option>
            <option value="gloss">{t('Polished / wet')}</option>
            <option value="glow">{t('Glowing')}</option>
          </select>
        </Field>
        {cls !== 'matte' ? (
          <div className="ga-form-row" style={{ flexWrap: 'wrap' }}>
            <Field label={t('Tint')} compact
              hint={cls === 'glow'
                ? t('The colour it emits.')
                : t('Base colour the texture is mixed against.')}>
              <input
                className="ga-input"
                type="color"
                style={{ width: 56, padding: 2 }}
                value={(mat.tint as string)
                  || (CLASS_DEFAULTS[cls]?.tint as string) || '#ffffff'}
                onChange={(e) => setMat('tint', e.target.value)}
              />
            </Field>
            {(CLASS_DIALS[cls] || []).map(([key, label, min, max, step]) => (
              <Field key={key} label={t(label)} compact
                hint={key === 'wave_m'
                  ? t('1.6 m is a lake, 6 m an open sea — judge it against the figure.')
                  : undefined}>
                <input
                  className="ga-input"
                  type="number"
                  min={min}
                  max={max}
                  step={step}
                  style={{ width: 84 }}
                  value={(mat[key] as number | undefined)
                    ?? (CLASS_DEFAULTS[cls]?.[key] as number) ?? 0}
                  onChange={(e) => {
                    const n = parseFloat(e.target.value)
                    if (Number.isFinite(n)) setMat(key, n)
                  }}
                />
              </Field>
            ))}
          </div>
        ) : null}
        <Field label={t('PBR maps')}
          hint={pbrForcedOff
            ? t('Water, ice and glow surfaces never use PBR maps')
            : undefined}>
          <select
            className="ga-input"
            style={{ maxWidth: 260 }}
            value={pbrForcedOff ? 'off' : storedPbr}
            disabled={pbrForcedOff}
            onChange={(e) => onMeta({ pbr: e.target.value as SurfacePbrMode })}
          >
            <option value="off">{t('Off')}</option>
            <option value="relief">{t('Relief (original colours)')}</option>
            <option value="full">{t('Full (estimated colours + AO)')}</option>
          </select>
        </Field>
        {/* HOW it is made sits with WHAT it is — one entry, one place. */}
        {generateForm}
        <div className="ga-form-section-label">{t('Versions')}</div>
        {pending ? (
          <span className="ga-hint">{t('Generating…')}</span>
        ) : null}
        <span className="ga-hint">
          {t('The ⭐ active version is what the 3D client gets; click a thumbnail to enlarge.')}
          {worldSeasons.length ? (
            ' ' + t('A version can also be chosen FOR a season: the world shows it while that season lasts and falls back to the ⭐ default otherwise. Rooms and terrain keep naming nothing but the kind.')
          ) : null}
        </span>
        <div className="ga-tex-versions">
          {group.versions.map((v) => {
            const vMapsPending = mapsPending.includes(v.filename)
            const stem = v.filename.replace(/\.[^.]+$/, '')
            const previewMaps = (['normal', 'orm', 'height'] as const).filter(
              (m) => (v.maps || []).includes(m),
            )
            return (
            <div key={v.filename} className={`ga-tex-card${v.active ? ' is-active' : ''}`}>
              <img
                src={`${v.url}?v=${cacheBump}`}
                alt={`${group.kind} ${v.filename}`}
                title={t('Click to enlarge')}
                onClick={() => onZoom(v)}
              />
              <span className="ga-hint ga-tex-card-meta" title={v.prompt || undefined}>
                {madeWith(v, t)}
                {dateShort(v.created_at) ? ` · ${dateShort(v.created_at)}` : ''}
              </span>
              <div className="ga-tex-card-row">
                <input
                  className="ga-input"
                  type="number"
                  min={0.1}
                  step={0.5}
                  style={{ width: 52 }}
                  defaultValue={v.size_m}
                  title={t('Physical edge length in metres — the client tiles in world scale (10 m cell = 10/size repetitions).')}
                  onBlur={(e) => onSize(v.filename, e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
                />
                {v.active ? (
                  <span title={t('Active — this version is what the 3D client gets.')}>⭐</span>
                ) : (
                  <button
                    type="button"
                    className="ga-btn ga-btn-sm"
                    onClick={() => onSelect(v.filename)}
                    title={t('Make this version the active one (what the 3D client gets)')}
                  >
                    {t('Select')}
                  </button>
                )}
                <button
                  type="button"
                  className="ga-btn ga-btn-sm ga-btn-danger"
                  style={{ marginLeft: 'auto' }}
                  onClick={() => onRemove(v.filename)}
                >
                  {armedDel === v.filename ? t('Really delete?') : '🗑'}
                </button>
              </div>
              <div className="ga-tex-card-row">
                <button
                  type="button"
                  className="ga-btn ga-btn-sm"
                  style={{ width: '100%' }}
                  disabled={pending || vMapsPending}
                  onClick={() => onGenerateMaps(v.filename)}
                  title={t('Estimate basecolor, normal, ORM and 16-bit height maps for this version')}
                >
                  {vMapsPending ? t('Generating PBR maps…') : t('Generate PBR maps')}
                </button>
              </div>
              {previewMaps.length ? (
                <div className="ga-tex-card-row" style={{ gap: 4 }}>
                  {previewMaps.map((m) => {
                    const mapUrl = `/assets/surface-textures/maps/${encodeURIComponent(stem)}/${m}?v=${cacheBump}`
                    const label = m === 'normal'
                      ? t('Normal map')
                      : m === 'orm'
                        ? t('ORM map')
                        : t('Height map')
                    const caption = v.pbr?.backend
                      ? `${group.kind} · ${label} (${v.pbr.backend})`
                      : `${group.kind} · ${label}`
                    return (
                      <img
                        key={m}
                        src={mapUrl}
                        alt={`${group.kind} ${m}`}
                        title={caption}
                        style={{ width: 34, height: 34 }}
                        onClick={() => openLightbox({ src: mapUrl, alt: caption, caption })}
                      />
                    )
                  })}
                </div>
              ) : null}
              {v.pbr_error ? (
                <span className="ga-hint ga-tex-card-meta"
                  style={{ color: 'var(--danger, #e5534b)', wordBreak: 'break-word' }}>
                  {v.pbr_error}
                </span>
              ) : null}
              {/* Season slots (E2c): one toggle per season of the world. Lit =
                  this version is what the kind shows in that season. Nothing
                  lit anywhere = the kind is seasonless, exactly as before. */}
              {worldSeasons.length ? (
                <div className="ga-tex-card-row" style={{ flexWrap: 'wrap' }}>
                  {worldSeasons.map((season) => {
                    const key = season.toLowerCase()
                    const on = v.seasons.includes(key)
                    const now = season.toLowerCase() === currentSeason.toLowerCase()
                    return (
                      <button
                        key={season}
                        type="button"
                        className={`ga-btn ga-btn-sm${on ? ' ga-btn-primary' : ''}`}
                        style={{ padding: '0 5px', fontSize: '0.85em' }}
                        onClick={() => onSelect(on ? '' : v.filename, season)}
                        title={on
                          ? t('Shown in {season}. Click to drop that slot — the kind falls back to its ⭐ default there.')
                            .replace('{season}', season)
                          : t('Show THIS version in {season}.').replace('{season}', season)}
                      >
                        {season}{now ? ' ·' : ''}
                      </button>
                    )
                  })}
                </div>
              ) : null}
            </div>
            )
          })}
        </div>
      </div>

      {/* Right column: 3 × 3 tiles of the ACTIVE version, with the material
          the kind declares. One tile hides exactly what matters — a seam at
          the join, a feature that turns into a grid. */}
      <div style={{ flex: '1 1 300px', minWidth: 260, position: 'sticky',
        top: 8 }}>
        <div className="ga-form-section-label">{t('Preview')}</div>
        <SurfaceMaterialPreview
          key={`${group.kind}-${active?.filename || ''}-${effectivePbr}-${cacheBump}`}
          material={group.material}
          textureUrl={activePreviewUrl}
          maps={activePreviewMaps}
          pbr={effectivePbr}
          sizeM={active?.size_m}
        />
      </div>
      </div>
    </>
  )
}
