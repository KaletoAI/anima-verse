/**
 * The places in the map's draft: `frontend/src/tabs/map/placeDraft.ts`, without a browser.
 *
 * Usage: node scripts/smoke_place_draft.mjs
 *
 * Derived by hand from the rules "an entry holds only what was changed", "a boundary goes with the revision it was drawn
 * on" and "unplacing is said, never implied". Places: A at (1, 2) turned by 30, a 10 m square, revision "a1"; B unplaced,
 * no boundary, revision "b1".
 *   [1] A dragged twice is one change. Turned as well: the body names the position beside the angle; turned ONLY, it names
 *       the stored position. Back where it stood = no change. The list shows the draft and the stored list is not touched.
 *   [2] A's boundary is 14 x 10 m: the list shows the width 14, the body carries boundary + base "a1" and no position.
 *       A reload that brings revision "a2" keeps the base "a1" (so the server can refuse it); a boundary first drawn after
 *       that reload carries "a2".
 *   [3] Unplacing A says so and carries no position; its draft position goes, its draft boundary stays. Putting it down
 *       again clears the mark. B put down and taken off again = no change at all, also with the boundary it was given.
 *   [4] After a save: a stored place leaves the buffer, a refused one stays with its reason. A dragged on while the save
 *       ran keeps the newer position, and a boundary drawn on meanwhile is based on the revision the save made. Dragged
 *       BACK to (1, 2) meanwhile is an edit of the stored (7, 8), not "no change"; the boundary sent is not sent again,
 *       also when the server narrowed its gate.
 *   [5] The gates (`reshapeBoundary`, one rule for the map and the floor plan). Side i = corner i to i+1 of the square
 *       (-5,-5) (5,-5) (5,5) (-5,5); gate W on side 3 at 0.25 = (-5, 2.5), gate N on side 0 at 0.5 = (0, -5).
 *       Corner 1 removed: sides 0 and 1 go, N with them; W's side is now number 2. Corner 0 removed: sides 3 and 0 go, both.
 *       Corner inserted at (-1, -5), 0.4 of side 0: N lies behind it, on side 1 at (0.5-0.4)/0.6 = 0.1667; W is on side 4.
 *       Inserted at (-5, 0), the middle of side 3 (last place in the ring): W stays on side 3 at 0.25/0.5 = 0.5.
 *       That corner removed again: it lay on a line, so W is back on side 3 at 0.25 and N untouched. Inserted at (0, -5),
 *       on N itself: N belongs to side 0, at its end (1).
 *       Moving a corner renames nothing. The draft's body carries the gates, and the list shows them.
 */
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'

const SRC = join(fileURLToPath(new URL('..', import.meta.url)), 'frontend/src/tabs/map/placeDraft.ts')
const dir = await mkdtemp(join(tmpdir(), 'placedraft-smoke-'))
let failed = 0
const check = (label, got, want) => {
  const ok = JSON.stringify(got) === JSON.stringify(want)
  if (!ok) failed += 1
  console.log(ok ? `  ok   ${label}` : `  FAIL ${label}\n       expected ${JSON.stringify(want)}\n       actual   ${JSON.stringify(got)}`)
}
try {
  const outfile = join(dir, 'placeDraft.mjs')
  await build({ entryPoints: [SRC], bundle: true, format: 'esm', outfile, logLevel: 'error' })
  const rules = join(dir, 'boundaryApi.mjs')
  await build({ entryPoints: [join(SRC, '../../world/boundaryApi.ts')], bundle: true, format: 'esm', outfile: rules, logLevel: 'error' })
  const { reshapeBoundary } = await import(`file://${rules}`)
  const { changePlace, applyPlaces, placementsBody, mergeSaved, settlePlaces } = await import(`file://${outfile}`)
  const SQUARE = [[-5, -5], [5, -5], [5, 5], [-5, 5]]
  const WIDE = [[-7, -5], [7, -5], [7, 5], [-7, 5]]
  const A = { id: 'A', name: 'A', pos_x: 1, pos_z: 2, yaw_deg: 30, revision: 'a1', boundary_problems: ['x'],
    map3d: { boundary: SQUARE, plan_width_m: 10, storey_height_m: 3 } }
  const B = { id: 'B', name: 'B', revision: 'b1' }
  const LIST = [A, B]
  const EMPTY = new Map()
  const body = (buf, list = LIST) => placementsBody(list, buf).placements

  console.log('[1] position and yaw')
  let buf = changePlace(changePlace(EMPTY, A, { pos_x: 5, pos_z: 5 }), A, { pos_x: 7, pos_z: 8 })
  check('one change', [buf.size, body(buf)], [1, [{ pos_x: 7, pos_z: 8, id: 'A' }]])
  check('and turned', body(changePlace(buf, A, { yaw_deg: 90 })), [{ pos_x: 7, pos_z: 8, id: 'A', yaw_deg: 90 }])
  check('turned only', body(changePlace(EMPTY, A, { yaw_deg: 90 })), [{ pos_x: 1, pos_z: 2, yaw_deg: 90, id: 'A' }])
  check('back where it stood', changePlace(buf, A, { pos_x: 1, pos_z: 2 }).size, 0)
  const shown = applyPlaces(LIST, buf)
  check('the list shows it', [shown[0].pos_x, shown[0].yaw_deg, shown[1] === B, A.pos_x], [7, 30, true, 1])
  check('no draft, the same list', applyPlaces(LIST, EMPTY) === LIST, true)

  console.log('[2] the boundary')
  buf = changePlace(EMPTY, A, { boundary: WIDE })
  const wide = applyPlaces(LIST, buf)[0]
  check('shown with its width', [wide.map3d, wide.boundary_problems ?? null], [{ boundary: WIDE, plan_width_m: 14, storey_height_m: 3 }, null])
  check('the body', body(buf), [{ id: 'A', boundary: WIDE, boundary_openings: [], base_revision: 'a1' }])
  const A2 = { ...A, revision: 'a2' }
  check('a reload keeps its base', body(changePlace(buf, A2, { boundary: SQUARE.map(([x, z]) => [x * 2, z]) }))[0].base_revision, 'a1')
  check('drawn after the reload', body(changePlace(changePlace(EMPTY, A, { pos_x: 9, pos_z: 9 }), A2, { boundary: WIDE }))[0].base_revision, 'a2')
  check('back to the stored one', changePlace(buf, A, { boundary: SQUARE }).size, 0)

  console.log('[3] unplace')
  buf = changePlace(changePlace(buf, A, { pos_x: 9, pos_z: 9 }), A, { unplace: true })
  check('said, without a position', body(buf), [{ id: 'A', unplace: true, boundary: WIDE, boundary_openings: [], base_revision: 'a1' }])
  check('the list has it in the tray', [applyPlaces(LIST, buf)[0].pos_x, applyPlaces(LIST, buf)[0].pos_z], [null, null])
  check('put down again', body(changePlace(changePlace(EMPTY, A, { unplace: true }), A, { pos_x: 3, pos_z: 4 })), [{ pos_x: 3, pos_z: 4, id: 'A' }])
  check('put down where it stood', changePlace(changePlace(EMPTY, A, { unplace: true }), A, { pos_x: 1, pos_z: 2 }).size, 0)
  buf = changePlace(EMPTY, B, { pos_x: 3, pos_z: 4, boundary: SQUARE })
  check('B put down', body(buf), [{ pos_x: 3, pos_z: 4, id: 'B', boundary: SQUARE, boundary_openings: [], base_revision: 'b1' }])
  check('and taken off again', changePlace(buf, B, { unplace: true }).size, 0)

  console.log('[4] after a save')
  const sent = changePlace(changePlace(EMPTY, A, { pos_x: 7, pos_z: 8, boundary: WIDE }), B, { pos_x: 3, pos_z: 4 })
  const saved = { id: 'A', pos_x: 7, pos_z: 8, yaw_deg: 30, revision: 'a3', map3d: { ...A.map3d, boundary: WIDE, plan_width_m: 14 } }
  const answer = { saved: [saved], rejected: [{ op: 'upsert', id: 'B', temp_id: '', reason: 'deleted on the server' }] }
  const list = mergeSaved(LIST, [saved])
  check('the stored list', [list[0].pos_x, list[0].name, list[0].revision, list[1] === B], [7, 'A', 'a3', true])
  let after = settlePlaces(sent, sent, answer, list)
  check('the refused one stays', [[...after.keys()], after.get('B').reason], [['B'], 'deleted on the server'])
  after = settlePlaces(changePlace(sent, A, { pos_x: 20, pos_z: 8 }), sent, answer, list)
  check('dragged on meanwhile', placementsBody(list, after).placements[0], { pos_x: 20, pos_z: 8, id: 'A' })
  const TALL = [[-7, -9], [7, -9], [7, 9], [-7, 9]]
  after = settlePlaces(changePlace(sent, A, { boundary: TALL }), sent, answer, list)
  check('drawn on meanwhile', placementsBody(list, after).placements[0], { id: 'A', boundary: TALL, boundary_openings: [], base_revision: 'a3' })
  after = settlePlaces(changePlace(sent, A, { pos_x: 1, pos_z: 2 }, true), sent, answer, list)
  check('dragged back meanwhile', placementsBody(list, after).placements, [
    { pos_x: 1, pos_z: 2, id: 'A' }, { pos_x: 3, pos_z: 4, id: 'B' }])
  check('and forth again', [...settlePlaces(changePlace(sent, A, { pos_x: 7, pos_z: 8 }, true), sent, answer, list).keys()], ['B'])

  console.log('[5] the gates')
  const gate = (edge, at) => ({ edge, at, width_m: 2, type: 'passage' })
  const [N, W] = [gate(0, 0.5), gate(3, 0.25)]
  const where = (got) => got.gates.map((g) => [g.edge, g.at])
  const without = (i, ring = SQUARE, gates = [N, W]) => reshapeBoundary(ring, gates, { remove: i })
  const plus = (i, to) => reshapeBoundary(SQUARE, [N, W], { insert: i, to })
  check('corner 1 removed', [without(1).boundary, where(without(1))], [[[-5, -5], [5, 5], [-5, 5]], [[2, 0.25]]])
  check('corner 0 removed', [without(0).boundary.length, where(without(0))], [3, []])
  check('inserted on side 0', [plus(1, [-1, -5]).boundary[1], where(plus(1, [-1, -5]))], [[-1, -5], [[1, 0.1667], [4, 0.25]]])
  const split = plus(4, [-5, 0])
  check('inserted on side 3', [split.boundary[4], where(split)], [[-5, 0], [[0, 0.5], [3, 0.5]]])
  check('and removed again', without(4, split.boundary, split.gates), { boundary: SQUARE, gates: [N, W] })
  check('inserted at the gate', where(plus(1, [0, -5])), [[0, 1], [4, 0.25]])
  check('a corner moved', reshapeBoundary(SQUARE, [N, W], { move: 1, to: [7, -5] }), { boundary: [[-5, -5], [7, -5], [5, 5], [-5, 5]], gates: [N, W] })
  const F = { ...A, map3d: { ...A.map3d, boundary_openings: [N, W] } }
  const cut = changePlace(EMPTY, F, without(1))
  check('the body names them', body(cut, [F])[0].boundary_openings, [{ ...W, edge: 2 }])
  check('the list shows them', applyPlaces([F], cut)[0].map3d.boundary_openings, [{ ...W, edge: 2 }])
  check('put back = no change', changePlace(cut, F, { boundary: SQUARE, gates: [N, W] }).size, 0)
  const narrowed = { ...saved, map3d: { boundary: WIDE, boundary_openings: [{ ...W, width_m: 1 }] } }
  const wideSent = changePlace(EMPTY, F, { boundary: WIDE, gates: [W] })
  const wideList = mergeSaved([F], [narrowed])
  after = settlePlaces(changePlace(wideSent, F, { pos_x: 20, pos_z: 8 }, true), wideSent, { saved: [narrowed] }, wideList)
  check('a narrowed gate is not sent again', body(after, wideList), [{ pos_x: 20, pos_z: 8, id: 'A' }])
} finally {
  await rm(dir, { recursive: true, force: true })
}
console.log(failed ? `\n${failed} FAILED` : '\nall checks passed')
process.exit(failed ? 1 : 0)
