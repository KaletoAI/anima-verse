import { createContext, useContext, type ReactNode } from 'react'

/**
 * Host-provided speech playback hook for shared player-ui components (e.g.
 * ReadingModal). In the native 3D client (Godot + gdCEF), browser `new Audio()`
 * is silent — the HUD bridges speech URLs to Godot's AudioOut via
 * `gameActions.speak` / `gameActions.stopSpeech`. When no provider is mounted
 * (standalone browser UI), callers fall back to HTML5 `Audio`.
 */
export interface SpeechPlayer {
  play: (url: string) => Promise<void>
  stop: () => void
}

const SpeechContext = createContext<SpeechPlayer | null>(null)

export function SpeechProvider({ player, children }: { player: SpeechPlayer; children: ReactNode }) {
  return <SpeechContext.Provider value={player}>{children}</SpeechContext.Provider>
}

export function useSpeechPlayer(): SpeechPlayer | null {
  return useContext(SpeechContext)
}
