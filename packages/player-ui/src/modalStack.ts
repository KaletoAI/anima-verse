/** The open dialogs, the last one on top. One listener for all of them: with one each, the press that closes the upper
 *  dialog would reach the lower one as well. */
interface OpenModal {
  box: HTMLElement
  /** What had the focus before. */
  opener: HTMLElement | null
  initial: HTMLElement | null
  close: () => void
}

const CONTROLS = 'button, input, select, textarea, a[href], summary, [tabindex="0"], [contenteditable="true"]'

const stack: (OpenModal & { openedAt: number })[] = []
let pageOverflow = ''

function controlsIn(root: Element | null): HTMLElement[] {
  return Array.from(root?.querySelectorAll<HTMLElement>(CONTROLS) || [])
    .filter((node) => !node.matches(':disabled') && node.tabIndex >= 0 && node.getClientRects().length > 0)
}

/** Inside the dialog, or nowhere: a list that opened over the page from a control keeps its own Tab. */
function trapTab(event: KeyboardEvent, box: HTMLElement) {
  const active = document.activeElement
  if (active && active !== document.body && !box.contains(active)) return
  const nodes = controlsIn(box)
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  if (!first) {
    event.preventDefault()
    box.focus()
  } else if (!box.contains(active) || active === box || active === (event.shiftKey ? first : last)) {
    event.preventDefault()
    ;(event.shiftKey ? last : first).focus()
  }
}

function onKey(event: KeyboardEvent) {
  const top = stack[stack.length - 1]
  if (!top || event.defaultPrevented || event.isComposing) return
  if (event.key === 'Tab') trapTab(event, top.box)
  if (event.key !== 'Escape') return
  // The page behind listens too.
  event.stopPropagation()
  // The press that opened the dialog still travels when it opens, and would close it.
  if (!event.repeat && event.timeStamp > top.openedAt) top.close()
}

function enter({ box, initial }: OpenModal) {
  if (box.contains(document.activeElement)) return
  const target = initial || controlsIn(box.querySelector('.ga-modal-body'))[0]
    || controlsIn(box.querySelector('.ga-modal-footer'))[0] || box
  target.focus()
}

export const modalStack = {
  /** Puts a dialog on top; the answer takes it away again. */
  open(modal: OpenModal): () => void {
    // The dialog that opened this one may have closed in the same step.
    const back = modal.opener?.isConnected ? modal.opener : document.activeElement as HTMLElement | null
    const entry = { ...modal, openedAt: performance.now() }
    if (!stack.length) {
      pageOverflow = document.body.style.overflow
      document.body.style.overflow = 'hidden'
      document.addEventListener('keydown', onKey)
    }
    stack.push(entry)
    enter(modal)
    return () => {
      stack.splice(stack.indexOf(entry), 1)
      if (!stack.length) {
        document.body.style.overflow = pageOverflow
        document.removeEventListener('keydown', onKey)
      }
      const active = document.activeElement
      if (back?.isConnected && (!active || active === document.body || modal.box.contains(active))) {
        back.focus({ preventScroll: true })
      }
      // The dialog below keeps the keyboard, also when its button that opened this one is disabled by now.
      const below = stack[stack.length - 1]
      const now = document.activeElement
      if (below && (!now || now === document.body)) below.box.focus({ preventScroll: true })
    }
  },
}
