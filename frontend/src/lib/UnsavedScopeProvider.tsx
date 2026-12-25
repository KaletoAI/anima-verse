import type { ReactNode } from 'react'
import { ScopeContext } from './useDraft'
import type { UnsavedScope } from './unsavedGuard'

/** The editors inside `children` report their unsaved state to `scope` (from `useUnsavedScope`, lib/useDraft). */
export function UnsavedScopeProvider({ scope, children }: { scope: UnsavedScope; children: ReactNode }) {
  return <ScopeContext.Provider value={scope}>{children}</ScopeContext.Provider>
}
