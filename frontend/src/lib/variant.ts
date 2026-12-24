import { useEffect, useState } from 'react'
import { apiGet } from './api'

const AGAIN_MS = 5_000, AGAIN_AT_MOST_MS = 60_000

let asked: Promise<boolean> | null = null

/** Whether the open world is a variant: it follows another one. That never changes while a server runs, so it is asked once per page. */
function askVariant(): Promise<boolean> {
  asked ??= apiGet<{ variant: boolean }>('/admin/variant').then((said) => said.variant).catch((e: unknown) => {
    asked = null
    throw e
  })
  return asked
}

/** null until it is known. A question that failed says nothing about the world, so it is asked again. */
export function useIsVariant(): boolean | null {
  const [is, setIs] = useState<boolean | null>(null)
  useEffect(() => {
    let there = true
    let later: ReturnType<typeof setTimeout> | undefined
    const ask = (wait: number) => {
      askVariant().then((said) => { if (there) setIs(said) },
        () => { if (there) later = setTimeout(() => ask(Math.min(wait * 2, AGAIN_AT_MOST_MS)), wait) })
    }
    ask(AGAIN_MS)
    return () => { there = false; clearTimeout(later) }
  }, [])
  return is
}
