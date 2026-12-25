import { isGeneratorBackend } from '../../lib/imageBackends'
import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { SettingsLink } from '../../components/SettingsLink'
import { ROUTING_SECTION } from '../../lib/serverPages'
import { apiGet, apiPost } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { isFloorRoom, type Location } from './worldTypes'

/**
 * ImageSetDialog — generates a whole image SET for one location: the
 * location itself and/or every room, each as day + night. The preselected
 * "Auto (routing)" sends no backend — every job is routed on the `location`
 * occasion chain (with fallback + marker); a concrete pick is explicit. Uses the existing batch endpoint
 * POST /world/locations/{id}/gallery/batch (sequential background jobs,
 * visible as tracks in the task panel).
 *
 * The backend is the ONLY render choice here: since the server composes every
 * gallery prompt itself (use-case style + negative resolved for the backend's
 * configured model, app/core/prompt_compose.py), a per-run model pick would
 * swap the model AFTER the prompt was composed for a different one. A backend
 * entry carries its model; to render with another model, configure another
 * backend entry for it.
 */
interface BackendOpt {
  name: string
  label: string
  category?: string
}

export function ImageSetDialog({ location, onClose }: {
  location: Location
  onClose: () => void
}) {
  const { t } = useI18n()
  const { toast } = useToast()
  const [options, setOptions] = useState<BackendOpt[] | null>(null)
  // '' = "Auto (routing)": no backend in the body, the server routes.
  const [backend, setBackend] = useState('')
  const [routedName, setRoutedName] = useState('')
  const [incLocation, setIncLocation] = useState(true)
  const [incRooms, setIncRooms] = useState(true)
  const [incDay, setIncDay] = useState(true)
  const [incNight, setIncNight] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    apiGet<{ options?: BackendOpt[]; resolved?: string | null }>(
      '/world/imagegen-options?occasion=location')
      .then((d) => {
        // Inpaint backends are edit-only targets — not for set generation.
        const opts = (d.options || []).filter(isGeneratorBackend)
        setOptions(opts)
        setRoutedName(d.resolved || '')
        setBackend('')
      })
      .catch(() => setOptions([]))
  }, [])

  // A storey's CORRIDOR (§ A13b) is no render target: it has no geometry and
  // no prompts of its own — its picture is the location's.
  const rooms = (location.rooms || []).filter((r) => !isFloorRoom(r.id))
  const jobs = useMemo(() => {
    const types = [
      ...(incDay ? (['day'] as const) : []),
      ...(incNight ? (['night'] as const) : []),
    ]
    const out: Array<{ label: string; prompt_type: string; room_id?: string }> = []
    for (const type of types) {
      if (incLocation) {
        out.push({ label: `${location.name} · ${type}`, prompt_type: type })
      }
      if (incRooms) {
        for (const r of rooms) {
          if (!r.id) continue
          out.push({ label: `${r.name || r.id} · ${type}`, prompt_type: type, room_id: r.id })
        }
      }
    }
    return out
  }, [incLocation, incRooms, incDay, incNight, location.name, rooms])

  // "Auto (routing)" with nothing to route to would only queue failing jobs.
  const autoBlocked = backend === '' && !routedName

  const start = async () => {
    if (!jobs.length || submitting || autoBlocked) return
    setSubmitting(true)
    try {
      const body: Record<string, unknown> = { jobs }
      if (backend) body.backend = backend
      await apiPost(`/world/locations/${encodeURIComponent(location.id)}/gallery/batch`, body)
      toast(t('{n} image jobs started — watch the task panel').replace('{n}', String(jobs.length)))
      onClose()
    } catch (e) {
      toast(t('Error') + ': ' + (e as Error).message, 'error')
      setSubmitting(false)
    }
  }

  const check = (label: string, val: boolean, set: (v: boolean) => void, disabled = false) => (
    <label className="ga-form-check" style={{ marginRight: 12 }}>
      <input type="checkbox" checked={val} disabled={disabled || submitting}
        onChange={(e) => set(e.target.checked)} />
      <span>{label}</span>
    </label>
  )

  return createPortal(
    <div className="ga-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget && !submitting) onClose() }}>
      <div className="ga-modal" role="dialog" aria-label={t('Generate image set')} style={{ maxWidth: 520 }}>
        <div className="ga-modal-header">
          <span>🖼 {t('Generate image set')} — {location.name}</span>
          <button className="ga-modal-close" onClick={onClose} disabled={submitting} aria-label={t('Close')}>×</button>
        </div>
        <div className="ga-modal-body">
          {!options ? (
            <div className="ga-loading">{t('Loading…')}</div>
          ) : !options.length ? (
            <div className="ga-form-hint">{t('No image backends available.')}</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <label className="ga-imagegen-label">{t('Backend')}</label>
              <select className="ga-input" value={backend} disabled={submitting}
                onChange={(e) => setBackend(e.target.value)}>
                <option value="">
                  {routedName ? `${t('Auto (routing)')} → ${routedName}`
                    : t('Auto (routing) — no backend available')}
                </option>
                {options.map((o) => (
                  <option key={o.name} value={o.name}>{o.label}</option>
                ))}
              </select>
              <label className="ga-imagegen-label">{t('Targets')}</label>
              <div>
                {check(t('Location'), incLocation, setIncLocation)}
                {check(t('All rooms ({n})').replace('{n}', String(rooms.length)), incRooms, setIncRooms, rooms.length === 0)}
              </div>
              <div>
                {check(t('Day'), incDay, setIncDay)}
                {check(t('Night'), incNight, setIncNight)}
              </div>
              <div className="ga-form-hint">
                {t('{n} images will be generated one after another.')
                  .replace('{n}', String(jobs.length))}
              </div>
              {autoBlocked ? (
                <div className="ga-form-hint" style={{ color: 'var(--danger, #f85149)' }}>
                  {t('The routing resolves no backend for location images right now — pick a backend or fill the chain.')}{' '}
                  <SettingsLink section={ROUTING_SECTION}>{t('Open the routing')}</SettingsLink>
                </div>
              ) : null}
              <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
                <button className="ga-btn ga-btn-sm" onClick={onClose} disabled={submitting}>
                  {t('Cancel')}
                </button>
                <button className="ga-btn ga-btn-sm ga-btn-primary" onClick={() => { void start() }}
                  disabled={submitting || !jobs.length || autoBlocked}>
                  {submitting ? t('Starting…') : t('Generate {n} images').replace('{n}', String(jobs.length))}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  )
}
