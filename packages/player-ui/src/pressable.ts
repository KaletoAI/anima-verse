/**
 * pressable — the props of a clickable thing that cannot be a <button> (a row with its own buttons inside, a picture):
 * it is announced as a button, the Tab key reaches it, and Enter and Space do what a click does. A key pressed on a
 * control INSIDE it belongs to that control.
 */
import type { KeyboardEvent, MouseEvent } from 'react'

export function pressable(press: (event: MouseEvent | KeyboardEvent) => void) {
  return { role: 'button' as const, ...pressableRow(press) }
}

/** The same for a table row, which stays a row: as a button it would swallow its cells. */
export function pressableRow(press: (event: MouseEvent | KeyboardEvent) => void) {
  return {
    tabIndex: 0,
    onClick: press,
    onKeyDown: (event: KeyboardEvent) => {
      if (event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return
      event.preventDefault()
      press(event)
    },
  }
}
