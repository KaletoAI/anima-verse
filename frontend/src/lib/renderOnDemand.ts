/**
 * renderOnDemand — the frame loop of a 3D preview that rests.
 *
 * A frame is drawn when somebody asks for one (`request`): camera input, a changed setting, a finished load, a new
 * size. `draw` answers whether the picture is still moving (a playing clip, hair that has not come to rest); only
 * then does the next frame follow by itself. A still model costs nothing.
 *
 * Nothing is drawn while the element is scrolled out of view, has no size, or the browser tab is hidden; coming
 * back draws one frame. The time spent resting is not animation time: the first frame after a rest gets one nominal
 * 60 Hz step.
 *
 * `el.dataset.frames` counts the drawn frames — the case `rest` of `scripts/smoke_admin_saving_browser.mjs` reads it.
 */
export interface OnDemandLoop {
  /** Ask for one frame. Any number of calls before it is drawn is one frame. */
  request(): void
  dispose(): void
}

export function renderOnDemand(el: HTMLElement, draw: (dt: number) => boolean): OnDemandLoop {
  let raf = 0
  let last = 0
  let frames = 0
  let inView = true
  let disposed = false
  const visible = () => !disposed && inView && !document.hidden && el.clientWidth > 0 && el.clientHeight > 0

  const frame = (now: number) => {
    raf = 0
    if (!visible()) { last = 0; return }
    const dt = last ? Math.max(now - last, 0) / 1000 : 1 / 60
    last = now
    frames += 1
    el.dataset.frames = String(frames)
    const moving = draw(dt)
    // `draw` may have asked for a frame itself (the damped camera reports its own change).
    if (moving) request()
    if (!raf) last = 0
  }
  const request = () => {
    if (!raf && visible()) raf = requestAnimationFrame(frame)
  }

  // A hidden tab runs no frames, so one that is pending would be drawn only on coming back, with the whole absence as
  // its step: it is taken back instead.
  const rest = () => {
    cancelAnimationFrame(raf)
    raf = 0
    last = 0
  }

  const observer = new IntersectionObserver((entries) => {
    inView = entries[entries.length - 1].isIntersecting
    if (inView) request()
    else rest()
  })
  observer.observe(el)
  const onVisibility = () => (document.hidden ? rest() : request())
  document.addEventListener('visibilitychange', onVisibility)
  return {
    request,
    dispose() {
      disposed = true
      rest()
      observer.disconnect()
      document.removeEventListener('visibilitychange', onVisibility)
    },
  }
}
