import { useCallback, useState } from 'react'

/**
 * The open sub-tab, remembered in this browser under `key`. A stored id that `ids` does not list falls back; leave
 * `ids` out when the list is not known yet.
 */
export function useStoredSubTab<T extends string>(key: string, fallback: T, ids?: readonly T[]): [T, (id: T) => void] {
  const [tab, setTab] = useState<T>(() => {
    try {
      const stored = localStorage.getItem(key) as T | null
      return stored && (!ids || ids.includes(stored)) ? stored : fallback
    } catch { return fallback }
  })
  const open = useCallback((id: T) => {
    setTab(id)
    try { localStorage.setItem(key, id) } catch { /* Storage can be disabled. */ }
  }, [key])
  return [tab, open]
}
