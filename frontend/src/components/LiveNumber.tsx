import { useState } from 'react'

/** A number field that hands on every number while it is typed, for a draft. The typed text stays until the field is left. */
export function LiveNumber({ value, onChange, min, max, step, label, title, width }: {
  value: number; onChange: (value: number) => void; min: number; max: number; step: number
  label: string; title?: string; width: number
}) {
  const [text, setText] = useState<string | null>(null)
  return <input className="ga-input" type="number" aria-label={label} title={title} min={min} max={max} step={step}
    style={{ width }} value={text ?? String(value)}
    onChange={(e) => {
      setText(e.target.value)
      if (Number.isFinite(e.target.valueAsNumber)) onChange(Math.min(max, Math.max(min, e.target.valueAsNumber)))
    }}
    onBlur={() => setText(null)}
    onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur() }} />
}
