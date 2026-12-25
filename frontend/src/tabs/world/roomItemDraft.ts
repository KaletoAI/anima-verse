/** What lies in a room, and its editable fields as part of the room's draft. */
import { useCallback, useEffect, useRef, useState } from 'react'
import { apiGet, apiPatch } from '../../lib/api'

export interface RoomItem {
  item_id: string
  item_name?: string
  item_description?: string
  quantity?: number
  discovery_difficulty?: number
  found_by?: string[]
  note?: string
  hidden?: boolean
}

/** The editable fields of the items as fields of the room's draft, one per value. */
export type ItemFields = {
  [field: `hidden:${string}`]: boolean | undefined
  [field: `difficulty:${string}`]: number | null | undefined
}

export function itemFields(items: RoomItem[]): ItemFields {
  const out: ItemFields = {}
  for (const it of items) {
    out[`hidden:${it.item_id}`] = !!it.hidden
    out[`difficulty:${it.item_id}`] = it.discovery_difficulty ?? 0
  }
  return out
}

const isItemField = (key: string) => key.startsWith('hidden:') || key.startsWith('difficulty:')

/** A draft of room and items, taken apart. */
export function splitItemFields<T extends object>(draft: T): { room: T; items: ItemFields } {
  const entries = Object.entries(draft)
  return {
    room: Object.fromEntries(entries.filter(([key]) => !isItemField(key))) as T,
    items: Object.fromEntries(entries.filter(([key]) => isItemField(key))) as ItemFields,
  }
}

/** Stores the changed fields, one request per item. Answers the fields that were refused and the last reason. */
export async function saveItemFields(locationId: string, roomId: string, changed: ItemFields) {
  const failed: (keyof ItemFields)[] = []
  let reason = ''
  const ids = new Set(Object.keys(changed).map((key) => key.slice(key.indexOf(':') + 1)))
  for (const id of ids) {
    const hidden = changed[`hidden:${id}`]
    const difficulty = changed[`difficulty:${id}`]
    try {
      await apiPatch(
        `/inventory/rooms/${encodeURIComponent(locationId)}/${encodeURIComponent(roomId)}/${encodeURIComponent(id)}`, {
          ...(hidden === undefined ? {} : { hidden }),
          ...(difficulty === undefined ? {} : { discovery_difficulty: Math.max(0, Math.min(999, Math.trunc(difficulty || 0))) }),
        })
    } catch (e) {
      reason = (e as Error).message
      if (hidden !== undefined) failed.push(`hidden:${id}`)
      if (difficulty !== undefined) failed.push(`difficulty:${id}`)
    }
  }
  return { failed, reason }
}

const NONE: RoomItem[] = []

/** What lies in the room; null while it is read for the first time. */
export function useRoomItems(locationId: string, roomId: string) {
  const key = `${locationId}/${roomId}`
  const [read, setRead] = useState<{ key: string; items: RoomItem[] } | null>(null)
  const latest = useRef(key)
  latest.current = key
  const reload = useCallback(async () => {
    if (!locationId || !roomId) return
    let items: RoomItem[] | null = null
    try {
      const d = await apiGet<{ items?: RoomItem[] }>(
        `/inventory/rooms/${encodeURIComponent(locationId)}/${encodeURIComponent(roomId)}`)
      items = d.items || NONE
    } catch { /* what is shown stays */ }
    if (latest.current !== key) return
    setRead((before) => (items ? { key, items } : before?.key === key ? before : { key, items: NONE }))
  }, [locationId, roomId, key])
  useEffect(() => { void reload() }, [reload])
  return { items: read?.key === key ? read.items : null, reload }
}
