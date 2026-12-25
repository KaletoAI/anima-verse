/** The world size of an item in metres (longest edge), as typed in the mesh tab. */
export const MAX_WORLD_SIZE_M = 5

export type ItemSize = { ok: true; value: number | null } | { ok: false }

/** Empty = the server's default. Anything else must be a number above 0 and at most `MAX_WORLD_SIZE_M`; a comma counts
 *  as the decimal point. What is not a size is refused, never stored as "no size". */
export function parseItemSize(text: string): ItemSize {
  const trimmed = text.trim()
  if (!trimmed) return { ok: true, value: null }
  const value = Number(trimmed.replace(',', '.'))
  return Number.isFinite(value) && value > 0 && value <= MAX_WORLD_SIZE_M ? { ok: true, value } : { ok: false }
}
