/** Shared options loading and backend-scoped LoRA state for player dialogs.
 * The "video" occasion lists the video backends (the animate dialog). */
import { useEffect, useMemo, useState } from 'react'
import { apiGet } from './api'
import type { PoseCheckOption } from './PromptImprover'

/** One backend entry of `GET /world/imagegen-options` — the fields read here. */
interface BackendOption {
  name: string
  label?: string
  available?: boolean
  has_loras?: boolean
  /** This backend's LoRAs from the LoRA library; `missing` = vanished from
   *  its listing but still offered. */
  lora_options?: Array<{ name: string; missing?: boolean }>
  /** Magic Prompt preset for an explicit pick of this backend; null/absent =
   *  the alias does not offer it (app/imagegen/magic_prompt.py). */
  magic_prompt?: boolean | null
}

/** Magic Prompt of "Auto (routing)": offered by the resolved entry + its preset. */
export interface MagicPromptOption { supported: boolean; default: boolean }

interface LoraSlot { name: string; strength: number }

const LORA_SLOTS = 4
const emptySlots = (): LoraSlot[] =>
  Array.from({ length: LORA_SLOTS }, () => ({ name: '', strength: 1.0 }))

export interface BackendOptions {
  options?: BackendOption[]
  /** What "Auto (routing)" resolves this scene's occasion to right now. */
  resolved?: string | null
  media_generation_enabled?: boolean
  /** Whether the occasion offers the LLM pose check + the checkbox preset. */
  pose_check?: PoseCheckOption
  magic_prompt?: MagicPromptOption
}

export function useImageBackendPicker(occasion: 'photo' | 'scene_view' | 'regenerate' | 'video', avatar?: string,
  backendOptions?: BackendOptions,
  /** What the image being regenerated was rendered with (its meta); the
   *  server applies it on its own when the request carries no choice. */
  storedMagicPrompt?: boolean | null) {
  const [backend, setBackend] = useState('')
  const [backends, setBackends] = useState<BackendOptions | null>(backendOptions ?? null)
  const [loraSlots, setLoraSlots] = useState<LoraSlot[]>(emptySlots)
  useEffect(() => {
    if (backendOptions !== undefined) {
      setBackends(backendOptions)
      return
    }
    let stale = false
    const q = `?occasion=${occasion}${occasion === 'photo' && avatar ? `&character=${encodeURIComponent(avatar)}` : ''}`
    apiGet<BackendOptions>(`/world/imagegen-options${q}`)
      .then((d) => { if (!stale) setBackends(d || {}) })
      .catch(() => { if (!stale) setBackends({}) })
    return () => { stale = true }
  }, [avatar, occasion, backendOptions])
  // Reachable backends first; offline ones keep the server's "(offline?)" label.
  const backendList = useMemo(() => {
    const list = backends?.options || []
    return [...list.filter((o) => o.available !== false),
            ...list.filter((o) => o.available === false)]
  }, [backends])
  const mediaOff = backends?.media_generation_enabled === false
  // The backend the LoRAs belong to: the pick, or what Auto resolves to.
  const current = useMemo(
    () => backendList.find((o) => o.name === (backend || backends?.resolved || '')) || null,
    [backendList, backend, backends])
  const loraOptions = useMemo(
    () => (current?.has_loras ? current.lora_options || [] : []), [current])
  // A backend switch clears the picks the new backend does not offer.
  useEffect(() => {
    const offered = new Set(loraOptions.map((l) => l.name))
    setLoraSlots((prev) => (prev.every((s) => !s.name || offered.has(s.name))
      ? prev
      : prev.map((s) => (!s.name || offered.has(s.name) ? s : { name: '', strength: 1.0 }))))
  }, [loraOptions])
  const setSlot = (i: number, patch: Partial<LoraSlot>) =>
    setLoraSlots((prev) => prev.map((s, idx) => (idx === i ? { ...s, ...patch } : s)))

  const picked = loraSlots.filter((s) => s.name && loraOptions.some((l) => l.name === s.name))

  // Magic Prompt: offered when the picked backend (or what Auto resolves to)
  // offers it; preset from the stored image, else the entry/hub default.
  // Sent only once the user touched it — untouched, the server decides.
  const magicOffer = backend
    ? (typeof current?.magic_prompt === 'boolean' ? current.magic_prompt : null)
    : (backends?.magic_prompt?.supported ? !!backends.magic_prompt.default : null)
  const magicSupported = magicOffer !== null
  const [magicChoice, setMagicChoice] = useState<boolean | null>(null)
  const magicChecked = magicChoice ?? (typeof storedMagicPrompt === 'boolean' ? storedMagicPrompt : !!magicOffer)
  const magic = {
    supported: magicSupported,
    checked: magicChecked,
    value: magicSupported && magicChoice !== null ? magicChoice : undefined,
    set: setMagicChoice,
  }
  return { backend, setBackend, backends, backendList, mediaOff, loraOptions, loraSlots, setSlot, picked, magic }
}

