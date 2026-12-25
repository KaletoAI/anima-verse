import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useI18n } from '../../i18n/I18nProvider'
import { ApiError, apiDelete, apiGet, apiPost, apiPut } from '../../lib/api'
import { useToast } from '../../lib/Toast'
import { loadCharacters, type CharacterRef } from '../../lib/refs'
import { STYLE_HINT_OPTIONS } from '../../lib/styleHints'
import { DetailToolbar } from '../../components/DetailToolbar'
import { StaleNotice } from '../../components/StaleNotice'
import { ListHeader } from '../../components/ListHeader'
import { ListPane } from '../../components/ListPane'
import { ExportButton, ImportButton, PublishButton } from '../../components/ImportExport'
import { Silhouette } from '../../components/Silhouette'
import { ConfirmDialog, syncHub } from '@anima/player-ui'
import { FilterChipRow } from '../../components/FilterChipRow'
import { ImageGenDialog, type ImageGenSubmit } from '../../components/ImageGenDialog'
import { useEnlarge } from '../../components/ZoomButton'
import { ItemForm } from './ItemForm'
import { ItemMeshTab } from './ItemMeshTab'
import { MAX_WORLD_SIZE_M, parseItemSize } from './itemSize'
import { takeItemsSelection } from './itemsModel'
import {
  CATEGORIES,
  EMPTY_DRAFT,
  RARITIES,
  VALID_PIECE_SLOTS,
  draftToBody,
  isPartItem,
  itemToDraft,
  type Category,
  type ConditionOption,
  type DraftItem,
  type Item,
  type Owner,
  type Rarity,
} from './itemsModel'
import { useDiscardGuard, useDraft } from '../../lib/useDraft'
import { useConfirm } from '../../lib/useConfirm'
import { isStale } from '../../lib/stale'
import { debounced } from '../../lib/guardedPoll'
import { trackResult } from '../../lib/trackResult'

interface ItemRowProps {
  item: Item
  isActive: boolean
  onSelect: (item: Item) => void
}

const ItemRow = memo(function ItemRow({ item, isActive, onSelect }: ItemRowProps) {
  return (
    <li>
      <button
        type="button"
        className={`ga-list-row ga-cat-${item.category || 'tool'}${isActive ? ' is-active' : ''}`}
        onClick={() => onSelect(item)}
      >
        <span className="ga-list-row-main">
          <strong>{item.name || item.id}</strong>
          <span className="ga-list-row-sub">— {item.category || 'tool'}</span>
          {isPartItem(item) ? <PartBadge /> : null}
        </span>
        <span className="ga-source ga-source-shared" style={{ visibility: item._shared ? 'visible' : 'hidden' }}>
          shared
        </span>
      </button>
    </li>
  )
})

function PartBadge() {
  const { t } = useI18n()
  return <span className="ga-chip" style={{ marginLeft: 6, fontSize: '0.72em' }}
    title={t('A part item: worn through its chain or belt, no slot')}>{t('Part')}</span>
}

interface UsedByEntry { item_id: string; name: string; role: string; shared: boolean }

export function ItemsTab() {
  const { t } = useI18n()
  const enlarge = useEnlarge()
  const { toast } = useToast()
  const { ask, dialog: confirmDialog } = useConfirm()
  const [items, setItems] = useState<Item[] | null>(null)
  // One draft for both tabs of the item (Details, Mesh), with the one Save of the bar.
  const { draft, setDraft, load, dirty } = useDraft<DraftItem>()
  const { guard, dialog: discardDialog } = useDiscardGuard(dirty)
  const [saving, setSaving] = useState(false)
  /** The last save was refused: the item changed since this form was loaded. */
  const [stale, setStale] = useState(false)
  const loadDraft = useCallback((next: DraftItem | null) => { load(next); setStale(false) }, [load])
  const [search, setSearch] = useState('')
  const [filterCategory, setFilterCategory] = useState<Category | ''>('')
  const [filterRarity, setFilterRarity] = useState<Rarity | ''>('')
  const [filterScope, setFilterScope] = useState<'' | 'world' | 'shared'>('')
  // Slot + outfit-type filter, only relevant when the category is
  // 'outfit_piece'. The type vocabulary comes from the server — hardcoding
  // it here would drift from the constant every save path uses.
  const [filterSlot, setFilterSlot] = useState('')
  const [filterType, setFilterType] = useState('')
  const [outfitTypes, setOutfitTypes] = useState<string[]>([])
  useEffect(() => {
    apiGet<{ outfit_types?: string[] }>('/inventory/outfit-types')
      .then((d) => setOutfitTypes(d.outfit_types || []))
      .catch(() => setOutfitTypes([]))
  }, [])
  // '' = all, '__none__' = owned by nobody, otherwise a character name.
  const [filterOwner, setFilterOwner] = useState('')
  // design G: only the part items (buckles, pendants, charms)
  const [onlyParts, setOnlyParts] = useState(false)
  // A delete refused because chains / belts still link the part (409): who uses it.
  const [usedBy, setUsedBy] = useState<UsedByEntry[] | null>(null)
  const [characters, setCharacters] = useState<CharacterRef[]>([])
  const [owners, setOwners] = useState<Owner[]>([])
  const [ownership, setOwnership] = useState<Record<string, string[]>>({})
  const [outfitTypeOptions, setOutfitTypeOptions] = useState<string[]>([])
  const [conditionOptions, setConditionOptions] = useState<ConditionOption[]>([])
  const [genDialogOpen, setGenDialogOpen] = useState(false)
  const [editorTab, setEditorTab] = useState<'details' | 'mesh'>('details')

  const loadOwnership = useCallback(async () => {
    try {
      const d = await apiGet<{ ownership?: Record<string, string[]> }>('/inventory/ownership')
      setOwnership(d.ownership || {})
    } catch {
      setOwnership({})
    }
  }, [])

  const reload = useCallback(async () => {
    try {
      const data = await apiGet<{ items?: Item[] }>('/inventory/items?include_shared=1')
      setItems(data.items || [])
    } catch (e) {
      toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
    }
  }, [t, toast])

  useEffect(() => {
    reload()
    loadOwnership()
    loadCharacters().then(setCharacters).catch(() => setCharacters([]))
    // Step 7 (May 2026, plan-outfit-system-rethink.md §1): outfit types
    // reduced to the short style_hint vocabulary. Items keep the tags so the
    // ChangeOutfit skill can still match "show me a business piece".
    setOutfitTypeOptions([...STYLE_HINT_OPTIONS])
    apiGet<{ conditions?: ConditionOption[] }>('/world/conditions/list')
      .then((d) => setConditionOptions(d.conditions || []))
      .catch(() => setConditionOptions([]))
  }, [reload, loadOwnership])

  const loadOwners = useCallback(async (id: string) => {
    if (!id) {
      setOwners([])
      return
    }
    try {
      const d = await apiGet<{ owners?: Owner[] }>(`/inventory/items/${encodeURIComponent(id)}/owners`)
      setOwners(d.owners || [])
    } catch {
      setOwners([])
    }
  }, [])

  const filtered = useMemo(() => {
    if (!items) return []
    const q = search.trim().toLowerCase()
    return items
      .filter((it) => {
        if (filterCategory && it.category !== filterCategory) return false
        if (filterRarity && it.rarity !== filterRarity) return false
        if (onlyParts && !isPartItem(it)) return false
        if (filterScope === 'shared' && !it._shared) return false
        if (filterScope === 'world' && it._shared) return false
        if (filterCategory === 'outfit_piece' && filterSlot && !(it.outfit_piece?.slots || []).includes(filterSlot)) return false
        // An UNTAGGED piece passes every type filter — the same wildcard rule
        // the coherence check and the wardrobe use: a deliberately neutral
        // belt goes with everything and must not vanish behind a style.
        if (filterCategory === 'outfit_piece' && filterType) {
          const types = it.outfit_piece?.outfit_types || []
          if (types.length && !types.includes(filterType)) return false
        }
        if (filterOwner) {
          const ownedBy = ownership[it.id] || []
          if (filterOwner === '__none__') {
            if (ownedBy.length > 0) return false
          } else if (!ownedBy.includes(filterOwner)) {
            return false
          }
        }
        if (q && !((it.name || '').toLowerCase().includes(q) || (it.description || '').toLowerCase().includes(q))) {
          return false
        }
        return true
      })
      .sort((a, b) => (a.name || '').localeCompare(b.name || ''))
  }, [items, search, filterCategory, filterRarity, filterScope, filterSlot,
    filterType, filterOwner, ownership, onlyParts])

  // Derive the used slots from the existing outfit pieces, in canonical
  // order (head→feet) — like the slot filter in the player inventory.
  const slotOptions = useMemo(() => {
    if (!items) return []
    const used = new Set<string>()
    items.forEach((it) => {
      if (it.category === 'outfit_piece') (it.outfit_piece?.slots || []).forEach((s) => used.add(s))
    })
    return VALID_PIECE_SLOTS.filter((s) => used.has(s))
  }, [items])

  const newItem = useCallback(() => guard(() => {
    loadDraft({ ...EMPTY_DRAFT })
    setOwners([])
    setEditorTab('details')
  }), [guard, loadDraft])

  const editItem = useCallback(
    (it: Item) => guard(() => {
      loadDraft(itemToDraft(it))
      loadOwners(it.id)
    }),
    [guard, loadDraft, loadOwners],
  )

  const copyItem = useCallback(() => {
    setDraft((prev) =>
      prev ? { ...prev, id: '', name: `${prev.name} (copy)`.trim(), isNew: true } : prev,
    )
    setStale(false)
    setOwners([])
    setEditorTab('details')
  }, [setDraft])

  const update = useCallback(<K extends keyof DraftItem>(key: K, value: DraftItem[K]) => {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev))
  }, [setDraft])

  // Writes a value into the extras dict (spell/tracker/evidence fields).
  // Empty values are deleted so draftToBody doesn't post the key along.
  const updateExtra = useCallback((key: string, value: unknown) => {
    setDraft((prev) => {
      if (!prev) return prev
      const extras = { ...prev.extras }
      if (value === '' || value === null || value === undefined) delete extras[key]
      else extras[key] = value
      return { ...prev, extras }
    })
  }, [setDraft])

  const toggleListItem = useCallback(
    (key: 'outfit_types' | 'slots' | 'covers' | 'partially_covers', value: string) => {
      if (!value) return
      setDraft((prev) => {
        if (!prev) return prev
        const set = new Set(prev[key])
        if (set.has(value)) set.delete(value)
        else set.add(value)
        return { ...prev, [key]: Array.from(set) }
      })
    },
    [setDraft],
  )

  // Click-to-cycle on the silhouette: empty → slot → cover → partial → empty.
  // Each click moves the slot one step around the loop, so the user can
  // mark all four states without juggling the three tag pickers.
  const cycleSlot = useCallback((slot: string) => {
    setDraft((prev) => {
      if (!prev) return prev
      const inSlots = prev.slots.includes(slot)
      const inCovers = prev.covers.includes(slot)
      const inPartial = prev.partially_covers.includes(slot)
      const dropFrom = (list: string[]) => list.filter((s) => s !== slot)
      if (!inSlots && !inCovers && !inPartial) {
        return { ...prev, slots: [...prev.slots, slot] }
      }
      if (inSlots) {
        return { ...prev, slots: dropFrom(prev.slots), covers: [...prev.covers, slot] }
      }
      if (inCovers) {
        return { ...prev, covers: dropFrom(prev.covers), partially_covers: [...prev.partially_covers, slot] }
      }
      // inPartial → empty
      return { ...prev, partially_covers: dropFrom(prev.partially_covers) }
    })
  }, [setDraft])

  /** What a save says: an item that just became placeable and has no mesh shows nothing in the world yet. */
  const savedText = useCallback(async (saved: DraftItem, before: Item | undefined): Promise<string> => {
    if (saved.world_placeable && !before?.world_placeable) {
      const mesh = await apiGet<{ version?: string }>(`/inventory/items/${encodeURIComponent(saved.id)}/mesh/status`)
        .catch(() => null)
      if (mesh && !mesh.version) {
        return saved.isNew ? t('Item created · it has no 3D mesh yet: “Make image and mesh” on the Mesh tab')
          : t('Item saved · it has no 3D mesh yet: “Make image and mesh” on the Mesh tab')
      }
    }
    return saved.isNew ? t('Item created') : t('Item saved')
  }, [t])

  const save = useCallback(async () => {
    if (!draft) return
    if (!draft.name.trim()) {
      toast(t('Name required'), 'error')
      return
    }
    if (!parseItemSize(draft.world_size_text).ok) {
      toast(t('The size must be a number above 0 and at most {max} m.').replace('{max}', String(MAX_WORLD_SIZE_M)), 'error')
      return
    }
    setSaving(true)
    try {
      const body = draftToBody(draft)
      let saved: Item | undefined
      if (draft.isNew) {
        const r = await apiPost<{ item?: Item }>('/inventory/items', body)
        saved = r.item
        toast(await savedText({ ...draft, id: saved?.id || draft.id }, undefined))
      } else {
        const r = await apiPut<{ item?: Item }>(`/inventory/items/${encodeURIComponent(draft.id)}`, body)
        saved = r.item
        toast(await savedText(draft, items?.find((it) => it.id === draft.id)))
      }
      await reload()
      // Keep the detail panel open on the just-saved item. The server
      // returns the persisted record; if for any reason it doesn't, fall
      // back to flipping the draft to non-new state instead of closing.
      if (saved) {
        loadDraft(itemToDraft(saved))
        if (draft.isNew) loadOwners(saved.id)
      } else {
        loadDraft({ ...draft, isNew: false })
      }
    } catch (e) {
      if (isStale(e)) setStale(true)
      else toast(t('Error') + ': ' + (e as Error).message, 'error')
    } finally {
      setSaving(false)
    }
  }, [draft, items, loadDraft, loadOwners, reload, savedText, t, toast])

  // The question is an in-app dialog: `remove` only arms it, `confirmRemove`
  // below deletes.
  const [confirmRemove, setConfirmRemove] = useState(false)
  const remove = useCallback(() => {
    if (!draft || draft.isNew) return
    setConfirmRemove(true)
  }, [draft])
  const doRemove = useCallback(async () => {
    setConfirmRemove(false)
    if (!draft || draft.isNew) return
    try {
      await apiDelete(`/inventory/items/${encodeURIComponent(draft.id)}`)
      toast(t('Deleted'))
      await reload()
      loadDraft(null)
      setOwners([])
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        // a part still linked by chains / belts: say who, with links — unlink it there first
        try {
          const r = await apiGet<{ used_by: UsedByEntry[] }>(`/inventory/items/${encodeURIComponent(draft.id)}/used-by`)
          setUsedBy(r.used_by)
          return
        } catch { /* fall through to the plain message */ }
      }
      toast(t('Error') + ': ' + (e as Error).message, 'error')
    }
  }, [draft, loadDraft, reload, t, toast])

  // After the server changed the open item (a part made for this host): the list and the form re-read it.
  const reloadOpen = useCallback(async () => {
    try {
      const data = await apiGet<{ items?: Item[] }>('/inventory/items?include_shared=1')
      const list = data.items || []
      setItems(list)
      const it = draft ? list.find((x) => x.id === draft.id) : undefined
      if (it) loadDraft(itemToDraft(it))
    } catch (e) {
      toast(t('Failed to load') + ': ' + (e as Error).message, 'error')
    }
  }, [draft, loadDraft, t, toast])

  // "Open in Items" from a part link: select that item once the list is there.
  useEffect(() => {
    if (!items) return
    const want = takeItemsSelection()
    if (!want) return
    const it = items.find((x) => x.id === want)
    if (it) editItem(it)
  }, [items]) // eslint-disable-line react-hooks/exhaustive-deps

  // A move closes the entry, so it asks first.
  const move = useCallback(
    (target: 'world' | 'shared') => guard(async () => {
      if (!draft || draft.isNew) return
      const path =
        target === 'shared'
          ? `/inventory/items/${encodeURIComponent(draft.id)}/move-to-shared`
          : `/inventory/items/${encodeURIComponent(draft.id)}/move-to-world`
      try {
        await apiPost(path, {})
        toast(target === 'shared' ? t('Moved to shared') : t('Moved to world'))
        await reload()
        loadDraft(null)
        setOwners([])
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      }
    }),
    [draft, guard, loadDraft, reload, t, toast],
  )

  // Build the dialog's default prompt — mirrors the server fallback chain
  // in generate_item_image_sync: image_prompt > prompt_fragment > name,
  // with the same product-photography suffix the server appends.
  const buildItemPrompt = useCallback((d: DraftItem): string => {
    const base =
      (d.image_prompt || '').trim() ||
      (d.prompt_fragment || '').trim() ||
      (d.name || '').trim() ||
      d.id
    return `${base}, isolated object on green background, product photography, sharp focus, realistic`
  }, [])

  /** The picture renders this tab started and has not seen the end of: queue row → item name. */
  const renders = useRef(new Map<string, string>())
  /** Asks how the open renders of this tab ended: a finished one re-reads the list for the picture and its caption (the
   *  draft stays as it is), a failed one is named. */
  const checkRenders = useCallback(() => {
    if (!renders.current.size) return
    for (const [id, name] of renders.current) {
      trackResult(id).then((error) => {
        if (error === undefined || !renders.current.delete(id)) return
        if (!error) void reload()
        else toast(t('No image for {name}: {error}').replace('{name}', () => name).replace('{error}', () => error), 'error')
      }).catch(() => { /* no answer: the next push asks again */ })
    }
  }, [reload, t, toast])
  // A render that ended pushes "generation" — any render, so most pushes are none of this tab's.
  useEffect(() => {
    const onPush = debounced(checkRenders, 300)
    const off = syncHub().onTopics(['generation'], onPush)
    return () => { off(); onPush.cancel() }
  }, [checkRenders])

  // Submit handler the ImageGenDialog calls on Generate. The dialog
  // payload uses LoRA name+strength; the items endpoint expects
  // {file, strength}, so map across.
  const submitGenerateImage = useCallback(
    async (payload: ImageGenSubmit) => {
      if (!draft || draft.isNew) return
      const body: Record<string, unknown> = { prompt: payload.prompt }
      if (payload.backend) body.backend = payload.backend
      if (payload.loras && payload.loras.length) {
        body.loras = payload.loras.map((l) => ({ file: l.name, strength: l.strength }))
      }
      if (payload.negative_prompt) body.negative_prompt = payload.negative_prompt
      if (typeof payload.magic_prompt === 'boolean') body.magic_prompt = payload.magic_prompt
      try {
        const r = await apiPost<{ track_id?: string }>(`/inventory/items/${encodeURIComponent(draft.id)}/generate-image`, body)
        toast(t('Image queued'))
        // The push shows the picture, or says why there is none; a render that ended before this answer already pushed.
        if (r?.track_id) {
          renders.current.set(r.track_id, draft.name || draft.id)
          checkRenders()
        }
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
        throw e
      }
    },
    [checkRenders, draft, t, toast],
  )

  const addOwner = useCallback(
    async (characterName: string, qty: number) => {
      if (!draft || draft.isNew || !characterName) return
      try {
        await apiPost(`/inventory/characters/${encodeURIComponent(characterName)}`, {
          item_id: draft.id,
          quantity: qty,
          obtained_method: 'manual',
        })
        toast(t('Given'))
        loadOwners(draft.id)
        loadOwnership()
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      }
    },
    [draft, loadOwners, loadOwnership, t, toast],
  )

  const removeOwner = useCallback(
    async (characterName: string) => {
      if (!draft || draft.isNew) return
      try {
        await apiDelete(`/inventory/characters/${encodeURIComponent(characterName)}/${encodeURIComponent(draft.id)}`)
        toast(t('Removed'))
        loadOwners(draft.id)
        loadOwnership()
      } catch (e) {
        toast(t('Error') + ': ' + (e as Error).message, 'error')
      }
    },
    [draft, loadOwners, loadOwnership, t, toast],
  )

  if (items === null) return <div className="ga-loading">{t('Loading…')}</div>

  const isOutfit = draft?.category === 'outfit_piece'
  // The file name changes with every render: the address stays the same until there is another picture.
  const imageUrl = draft && !draft.isNew
    ? `/inventory/items/${encodeURIComponent(draft.id)}/image?v=${encodeURIComponent(items.find((it) => it.id === draft.id)?.image || '')}`
    : ''

  return (
    <div className={`ga-items-grid${isOutfit ? ' has-silhouette' : ''}`}>
      <ListPane id="items" className="ga-items-list-col" label={t('Item library')}>
        <ListHeader
          title={t('Item library')}
          onNew={newItem}
          onCopy={copyItem}
          copyDisabled={!draft || draft.isNew}
          extra={
            <ImportButton
              onImported={() => reload()}
            />
          }
        />
        <input
          className="ga-input"
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder={t('Search…')}
        />
        <div className="ga-form-row" style={{ marginTop: 4 }}>
          <select
            className="ga-input"
            style={{ flex: 1 }}
            value={filterCategory}
            onChange={(e) => {
              const v = e.target.value as Category | ''
              setFilterCategory(v)
              if (v !== 'outfit_piece') { setFilterSlot(''); setFilterType('') }
            }}
          >
            <option value="">{t('All categories')}</option>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
          <select
            className="ga-input"
            style={{ flex: 1 }}
            value={filterScope}
            onChange={(e) => setFilterScope(e.target.value as '' | 'world' | 'shared')}
            title={t('Filter by source')}
          >
            <option value="">{t('All sources')}</option>
            <option value="world">{t('World only')}</option>
            <option value="shared">{t('Shared only')}</option>
          </select>
          <select
            className="ga-input"
            style={{ flex: 1 }}
            value={filterRarity}
            onChange={(e) => setFilterRarity(e.target.value as Rarity | '')}
          >
            <option value="">{t('All rarities')}</option>
            {RARITIES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <select
            className="ga-input"
            style={{ flex: 1 }}
            value={filterOwner}
            onChange={(e) => setFilterOwner(e.target.value)}
            title={t('Filter by owner')}
          >
            <option value="">{t('All owners')}</option>
            <option value="__none__">{t('Owned by nobody')}</option>
            {characters.map((c) => (
              <option key={c.name} value={c.name}>
                {c.display_name || c.name}
              </option>
            ))}
          </select>
        </div>
        <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
          <button type="button" className={`ga-btn ga-btn-sm${onlyParts ? ' is-active' : ''}`} aria-pressed={onlyParts}
            title={t('Only part items: buckles, pendants and charms, worn through a chain or belt')}
            onClick={() => setOnlyParts((v) => !v)}>
            {t('Parts')}
          </button>
        </div>
        {/* Outfit pieces filter exactly like the character wardrobe does:
            two chip rows, slots and outfit types — same component, so the
            same job does not look different depending on where you stand. */}
        {filterCategory === 'outfit_piece' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 4 }}>
            <FilterChipRow
              allLabel={t('All slots')}
              value={filterSlot}
              onChange={setFilterSlot}
              options={slotOptions}
            />
            <FilterChipRow
              allLabel={t('All types')}
              value={filterType}
              onChange={setFilterType}
              options={outfitTypes}
              title={t('Filter by outfit type. Pieces without a type are shown in every filter — they go with everything.')}
            />
          </div>
        )}
        <ul className="ga-list" style={{ marginTop: 6 }}>
          {filtered.length === 0 ? (
            <li className="ga-list-empty">{t('No items')}</li>
          ) : (
            filtered.map((it) => (
              <ItemRow
                key={it.id}
                item={it}
                isActive={!!(draft && !draft.isNew && draft.id === it.id)}
                onSelect={editItem}
              />
            ))
          )}
        </ul>
      </ListPane>

      {draft ? (
        <div className="ga-items-toolbar-row">
          <DetailToolbar
            title={draft.name || draft.id || t('New item')}
            onSave={save}
            saving={saving}
            saveKind={draft.isNew ? 'create' : undefined}
            onDiscard={draft.isNew ? undefined : () => {
              // Refused as stale: the list still holds the old item.
              if (stale) {
                void reloadOpen()
                return
              }
              const it = items.find((x) => x.id === draft.id)
              if (it) loadDraft(itemToDraft(it))
            }}
            onCancel={() => {
              loadDraft(null)
              setOwners([])
            }}
            dirty={dirty}
            onDelete={draft.isNew ? undefined : remove}
            onMove={draft.isNew ? undefined : move}
            storage={draft.shared ? 'shared' : 'world'}
            extra={
              draft.isNew || !draft.id || draft.shared ? null : (
                <>
                  <ExportButton
                    endpoint={`/inventory/items/${encodeURIComponent(draft.id)}/export`}
                    filename={`${draft.id}.zip`}
                  />
                  <PublishButton
                    packType="item"
                    entityId={draft.id}
                    defaultName={draft.name || draft.id}
                  />
                </>
              )
            }
          />
        </div>
      ) : null}

      <section className="ga-items-form-col">
        {draft ? (
          <>
            {stale ? (
              <StaleNotice onReload={() => { void reloadOpen() }}
                message={t('This item was changed elsewhere since you opened it. Reload it to continue; your edits here are lost.')} />
            ) : null}
            {!draft.isNew ? (
              <nav className="ga-subtabs" role="tablist" aria-label={t('Item editor')} style={{ margin: '0 0 10px' }}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={editorTab === 'details'}
                  className={`ga-btn ga-btn-sm${editorTab === 'details' ? ' ga-btn-primary' : ''}`}
                  onClick={() => setEditorTab('details')}
                >
                  {t('Details')}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={editorTab === 'mesh'}
                  className={`ga-btn ga-btn-sm${editorTab === 'mesh' ? ' ga-btn-primary' : ''}`}
                  onClick={() => setEditorTab('mesh')}
                >
                  {t('Mesh')}
                </button>
              </nav>
            ) : null}
            {!draft.isNew && editorTab === 'mesh' && items.find((it) => it.id === draft.id) ? (
              <ItemMeshTab
                item={items.find((it) => it.id === draft.id)!}
                placeable={draft.world_placeable}
                sizeText={draft.world_size_text}
                onUpdate={update}
                onImageMade={() => { void reload() }}
              />
            ) : (
              <ItemForm
                draft={draft}
                items={items || []}
                outfitTypeOptions={outfitTypeOptions}
                conditionOptions={conditionOptions}
                onUpdate={update}
                onUpdateExtra={updateExtra}
                onToggleListItem={toggleListItem}
                dirty={dirty}
                onReload={() => { void reloadOpen() }}
              />
            )}
          </>
        ) : (
          <div className="ga-placeholder">{t('Click an item or create a new one.')}</div>
        )}
      </section>

      {isOutfit && draft ? (
        <aside className="ga-items-silhouette-col">
          <Silhouette
            slots={draft.slots}
            covers={draft.covers}
            partially_covers={draft.partially_covers}
            onCycleSlot={cycleSlot}
          />
        </aside>
      ) : null}

      <aside className="ga-items-side-col">
        {draft && !draft.isNew ? (
          <>
            <div className="ga-items-image-panel">
              <div className="ga-form-section-label">{t('Image')}</div>
              <div className="ga-items-image-preview">
                <img src={imageUrl} alt=""
                  {...enlarge({ src: imageUrl, alt: draft.name || draft.id })} />
              </div>
              {(() => {
                const meta = items?.find((it) => it.id === draft.id)?.image_meta
                if (!meta || (!meta.model && !meta.backend)) return null
                return (
                  <div className="ga-gallery-meta" style={{ marginTop: 6 }}>
                    {meta.model ? (
                      <div>
                        <strong>{t('Model')}</strong> {meta.model}
                      </div>
                    ) : null}
                    {meta.backend ? (
                      <div>
                        <strong>{t('Provider')}</strong> {meta.backend}
                      </div>
                    ) : null}
                  </div>
                )
              })()}
              <button className="ga-btn ga-btn-sm" onClick={() => setGenDialogOpen(true)}>
                {t('Generate image')}
              </button>
            </div>
            {genDialogOpen ? (
              <ImageGenDialog
                open
                title={t('Generate item image — {name}').replace('{name}', draft.name || draft.id)}
                defaultPrompt={buildItemPrompt(draft)}
                occasion="item"
                offerMagicPrompt
                magicDefaultOff
                onSubmit={submitGenerateImage}
                onClose={() => setGenDialogOpen(false)}
              />
            ) : null}
            <div className="ga-items-owners-panel">
              <div className="ga-form-section-label">{t('Owners of this item')}</div>
              {draft.is_part ? <span className="ga-hint">{t("A part item is worn through its chain or belt")}</span>
                : <OwnerAdder characters={characters} onAdd={addOwner} />}
              {owners.length === 0 ? (
                <div className="ga-form-hint">{t('Nobody')}</div>
              ) : (
                <ul className="ga-items-owners-list">
                  {owners.map((o) => (
                    <li key={o.character}>
                      <span>
                        {o.character} <span className="ga-form-hint">×{o.quantity}</span>
                        {o.equipped ? <span className="ga-form-hint"> · {t('equipped')}</span> : null}
                        {o.obtained_from ? <span className="ga-form-hint"> · {t('from')} {o.obtained_from}</span> : null}
                      </span>
                      <button
                        className="ga-btn ga-btn-sm ga-btn-danger"
                        aria-label={t('Remove')}
                        onClick={() => ask({ title: t('Remove from inventory'), confirmLabel: t('Remove'), run: () => removeOwner(o.character),
                          message: t('“{name}” leaves the inventory of {character}. The item itself stays in the item library.')
                            .replace('{name}', draft.name || draft.id).replace('{character}', o.character) })}
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        ) : (
          <div className="ga-placeholder">{t('Select an item to manage image and owners.')}</div>
        )}
      </aside>

      <ConfirmDialog
        open={confirmRemove}
        title={t('Delete item')}
        message={t('Item "{name}" is removed from the world, including every copy characters carry.')
          .replace('{name}', draft ? draft.name || draft.id : '')}
        confirmLabel={t('Delete')}
        danger
        onConfirm={() => { void doRemove() }}
        onClose={() => setConfirmRemove(false)}
      />
      {usedBy ? createPortal(
        <div className="ga-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) setUsedBy(null) }}>
          <div className="ga-modal" role="dialog" aria-modal="true" aria-label={t('Delete item')} style={{ maxWidth: 520 }}>
            <div className="ga-modal-header"><h3>{t('Delete item')}</h3></div>
            <div className="ga-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <span>{t('Used by: … — unlink it there first').replace('…', usedBy.map((u) => u.name).join(', '))}</span>
              <ul style={{ margin: '0 0 0 16px', padding: 0 }}>
                {usedBy.map((u) => {
                  const host = items?.find((x) => x.id === u.item_id)
                  return (
                    <li key={`${u.item_id}-${u.role}`}>
                      <button type="button" className="ga-btn ga-btn-sm" disabled={!host}
                        onClick={() => { setUsedBy(null); if (host) editItem(host) }}>{u.name}</button>
                    </li>
                  )
                })}
              </ul>
            </div>
            <div className="ga-modal-footer">
              <button type="button" className="ga-btn" onClick={() => setUsedBy(null)}>{t('Close')}</button>
            </div>
          </div>
        </div>, document.body) : null}
      {confirmDialog}
      {discardDialog}
    </div>
  )
}

interface OwnerAdderProps {
  characters: CharacterRef[]
  onAdd: (name: string, qty: number) => void
}

function OwnerAdder({ characters, onAdd }: OwnerAdderProps) {
  const { t } = useI18n()
  const [name, setName] = useState('')
  const [qty, setQty] = useState(1)
  return (
    <div className="ga-form-row" style={{ marginTop: 6 }}>
      <select className="ga-input" style={{ flex: 1, fontSize: 11 }} value={name} onChange={(e) => setName(e.target.value)}>
        <option value="">— {t('character')} —</option>
        {characters.map((c) => (
          <option key={c.name} value={c.name}>
            {c.display_name || c.name}
          </option>
        ))}
      </select>
      <input
        type="number"
        className="ga-input"
        style={{ width: 60, fontSize: 11 }}
        min={1}
        value={qty}
        onChange={(e) => setQty(parseInt(e.target.value, 10) || 1)}
      />
      <button
        className="ga-btn ga-btn-sm ga-btn-primary"
        onClick={() => {
          if (name) {
            onAdd(name, qty)
            setName('')
            setQty(1)
          }
        }}
      >
        + {t('Give')}
      </button>
    </div>
  )
}
