#!/usr/bin/env node
/** The picture addresses of the prop library and what its poll makes of an answer (tabs/props/propStatus.ts, thumbs.ts).
 *
 * Usage:  node scripts/smoke_prop_pictures.mjs      (no server)
 *
 * EXPECTED, BY HAND:
 *   addresses  three rows of 28 px on a plain screen: bucket 96, "/thumbs/assets/props/<id>/source?w=96&v=<version>". One prop
 *              has a new version -> one address changes. d2ceaea6e built "/assets/props/<id>/source?v=<counter>" and raised
 *              the one counter: all three changed.
 *   thumbUrl   variant, view and v go along, other queries do not; a texture has a thumbnail, its PBR maps and a mesh do not
 *   finished   A ran 0 and 1, now 1 -> A; B runs as before -> not; C ran and is gone -> C; D is new -> not
 *   statusKey  the same for the same answer, another one for another index, another stamp, another prop; a stamp of a prop
 *              that does not run says nothing
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { loadPropModules } from './propModules.mjs'

const root = fileURLToPath(new URL('..', import.meta.url))
const { build } = createRequire(new URL('../frontend/package.json', import.meta.url))('esbuild')
const { outputFiles } = await build({ entryPoints: [root + '/packages/player-ui/src/thumbs.ts'], bundle: true, write: false, format: 'esm' })
const { thumbUrl, thumbWidth } = await import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'))
const { propStatus: { propPictureUrl, finishedProps, statusKey } } = await loadPropModules('propStatus')

const rows = versions => Object.entries(versions).map(([id, v]) => thumbUrl(propPictureUrl(id, v), thumbWidth(28)))
const before = rows({ chair: 'a1', lamp: 'b1', shelf: 'c1' }), after = rows({ chair: 'a1', lamp: 'b2', shelf: 'c1' })
assert.deepEqual(before, ['chair', 'lamp', 'shelf'].map((id, i) => `/thumbs/assets/props/${id}/source?w=96&v=${'abc'[i]}1`))
assert.deepEqual(after.filter((url, i) => url !== before[i]), ['/thumbs/assets/props/lamp/source?w=96&v=b2'])
const old = execFileSync('git', ['show', 'd2ceaea6e:frontend/src/tabs/props/PropsTab.tsx'], { cwd: root }).toString()
assert.ok(old.includes('/source?v=${cacheBump}`'), 'the old row')
console.log('  ok   one finished prop changes one address')

assert.equal(propPictureUrl('a b', 'v1', { variant: 0, view: 'back' }), '/assets/props/a%20b/source?variant=0&view=back&v=v1')
assert.equal(propPictureUrl('a', undefined, { view: 'front' }), '/assets/props/a/source')
assert.equal(thumbUrl('/assets/props/a/source?variant=2&view=back&v=1f&t=9', 192), '/thumbs/assets/props/a/source?w=192&variant=2&view=back&v=1f')
assert.equal(thumbUrl('/characters/x/images/profile?transparent=1&t=3', 96), '/thumbs/characters/x/images/profile?w=96&transparent=1')
assert.equal(thumbUrl('/assets/surface-textures/road_1.jpg', 96), '/thumbs/assets/surface-textures/road_1.jpg?w=96')
for (const plain of ['/assets/surface-textures/maps/road_1/normal', '/assets/props/a/model', '']) assert.equal(thumbUrl(plain, 96), plain)
console.log('  ok   thumbUrl')

const status = (variants, stamps = {}) => ({ pending: Object.keys(variants), generating_variants: variants, stamps })
assert.deepEqual(finishedProps(status({ A: [0, 1], B: [0], C: [2] }), status({ A: [1], B: [0], D: [0] })), ['A', 'C'])
const key = statusKey(status({ A: [0] }, { A: '1' }))
assert.equal(statusKey(status({ A: [0] }, { A: '1', Z: '5' })), key)
for (const other of [status({ A: [1] }, { A: '1' }), status({ A: [0] }, { A: '2' }), status({ B: [0] }, { B: '1' }), status({})]) assert.notEqual(statusKey(other), key)
console.log('  ok   finished, statusKey')
