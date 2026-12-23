import { useState } from 'react'

/** A number typed freely (a lone "-" survives); a readable one is reported at once, the rest is the server's to judge. */
export function NumberBox({ label, value, limits, step, onChange }: {
  label: string; value: number; limits: [number, number]; step: number; onChange: (value: number) => void
}) {
  const [text, setText] = useState(String(value))
  const [shown, setShown] = useState(value)
  if (shown !== value) { // changed from outside (Revert) or by the last keystroke
    setShown(value)
    if (text === '' || Number(text) !== value) setText(String(value))
  }
  return <label className="ga-atm-field"><span>{label}</span>
    <input type="number" className="ga-input" min={limits[0]} max={limits[1]} step={step} value={text}
      onChange={e => {
        setText(e.target.value)
        if (e.target.value !== '') onChange(Number(e.target.value))
      }}
      onBlur={() => setText(String(value))} />
  </label>
}
