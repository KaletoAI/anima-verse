import { useEffect, useState } from 'react'
import { apiGet } from './api'

let asked: Promise<boolean> | null = null

/** Whether the open world is a variant: it follows another one. That never changes while a server runs, so it is asked once
 *  per page; a request that failed is asked again by the next caller. */
function askVariant(): Promise<boolean> {
  asked ??= apiGet<{ variant: boolean }>('/admin/variant').then((said) => said.variant).catch(() => {
    asked = null
    return false
  })
  return asked
}

/** null until it is known. */
export function useIsVariant(): boolean | null {
  const [is, setIs] = useState<boolean | null>(null)
  useEffect(() => {
    let there = true
    void askVariant().then((said) => { if (there) setIs(said) })
    return () => { there = false }
  }, [])
  return is
}
