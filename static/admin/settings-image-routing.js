// ── Media Generation › Routing: ONE backend chain per render occasion ──
// development_instructions/plan-image-routing.md § 6. Loaded AFTER
// static/admin/settings.js and uses its globals at run time (CONFIG, SCHEMA,
// ACTIVE_PAGE, sJs, toast, authHeaders). This file owns one quote-safe escaper.
//
// Two pages of the paged section `image_generation` (config_schema.py):
//   routing           Rules — one card per occasion with its ordered chain
//   routing_overview  Overview — GET /admin/settings/image-routing/effective
// Config model: CONFIG.image_generation.routing = {occasion: [glob, ...]};
// the order in the list is the position (1..n). Saved with the Save button;
// saveConfig() hands every outcome to imageRoutingSaveResult() so a refused
// chain stays visible on the Rules page. Loading the page never rewrites a
// stored chain — a malformed or unknown one is shown with a remove button.

// >>> harness-extract:imageRoutingModel
// Pure functions over the routing object {occasion: [spec]} and plain
// catalog/backend rows. No DOM, no globals — scripts/check_image_routing_model.js
// runs this block on its own. The kind rule mirrors
// app/imagegen/occasions.py::backend_fits; the glob rule mirrors fnmatch.
function irNormSpec(spec) {
    let s = String(spec === undefined || spec === null ? '' : spec).trim();
    if (/^workflow:/i.test(s)) s = s.slice(9).trim();
    if (/^backend:/i.test(s)) s = s.slice(8).trim();
    return s;
}

function irChain(routing, occ) {
    const c = routing && Array.isArray(routing[occ]) ? routing[occ] : [];
    return c.filter(s => typeof s === 'string');
}

function _irHas(chain, spec, exceptIdx) {
    const k = spec.toLowerCase();
    return chain.some((s, i) => i !== exceptIdx && irNormSpec(s).toLowerCase() === k);
}

function irAdd(routing, occ, spec) {
    const s = irNormSpec(spec);
    if (!s) return false;
    const chain = irChain(routing, occ);
    if (_irHas(chain, s, -1)) return false;
    chain.push(s);
    routing[occ] = chain;
    return true;
}

function irRemove(routing, occ, idx) {
    const chain = irChain(routing, occ);
    if (idx < 0 || idx >= chain.length) return false;
    chain.splice(idx, 1);
    const defaults = typeof IR_OCCASIONS !== 'undefined' && (IR_OCCASIONS || []).some(o => o.id === occ && (o.default_chain || []).length);
    if (chain.length || defaults) routing[occ] = chain; else delete routing[occ];
    return true;
}

function irMove(routing, occ, idx, delta) {
    const chain = irChain(routing, occ);
    const j = idx + delta;
    if (idx < 0 || idx >= chain.length || j < 0 || j >= chain.length) return false;
    const t = chain[idx]; chain[idx] = chain[j]; chain[j] = t;
    routing[occ] = chain;
    return true;
}

function irSet(routing, occ, idx, spec) {
    const chain = irChain(routing, occ);
    if (idx < 0 || idx >= chain.length) return false;
    const s = irNormSpec(spec);
    if (!s) return irRemove(routing, occ, idx);
    if (_irHas(chain, s, idx)) return false;
    chain[idx] = s;
    routing[occ] = chain;
    return true;
}

// Python's fnmatch.translate, case-insensitive (the server lowers both
// sides): '*' any run, '?' one char, '[...]' a class where a leading '!'
// negates, a leading '^' is literal, a ']' right after '[' / '[!' is a
// member, and an unclosed '[' is literal. A class JS cannot compile
// (a reversed range like [z-a]) never matches — fnmatch drops such ranges.
function irGlobToRegex(pattern) {
    const p = String(pattern || '');
    let re = '';
    for (let i = 0; i < p.length; i++) {
        const c = p[i];
        if (c === '*') re += '.*';
        else if (c === '?') re += '.';
        else if (c === '[') {
            let j = i + 1;
            if (p[j] === '!') j++;
            if (p[j] === ']') j++;
            const k = p.indexOf(']', j);
            if (k < 0) { re += '\\['; continue; }
            let body = p.slice(i + 1, k);
            const neg = body.startsWith('!');
            if (neg) body = body.slice(1);
            re += '[' + (neg ? '^' : '') + body.replace(/[\\\]\[^]/g, '\\$&') + ']';
            i = k;
        } else {
            re += c.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&');
        }
    }
    try {
        return new RegExp('^' + re + '$', 'is');
    } catch (e) {
        return /(?!)/;
    }
}

function irMatches(pattern, backends) {
    const s = irNormSpec(pattern);
    if (!s) return [];
    const re = irGlobToRegex(s);
    return (backends || []).filter(b => b && re.test(String(b.name || ''))).map(b => b.name);
}

function irFits(occ, b) {
    if (!occ || !b) return false;
    if (occ.id && Array.isArray(b.occasions) && b.occasions.length && !b.occasions.includes(occ.id)) return false;
    if ((b.media || 'image') !== occ.media) return false;
    const cat = String(b.category || '').toLowerCase();
    if (occ.media === 'mesh') {
        if (cat !== occ.category) return false;
        return true;
    }
    if (occ.category === 'upscale') return cat === 'upscale';
    if (cat === 'inpaint' || cat === 'upscale') return false;
    // The occasion's reference-slot budget (occasions.backend_fits): garment_cut_texture needs 2.
    const need = Number(occ.min_ref_slots) || (occ.needs_ref_slot ? 1 : 0);
    if ((Number(b.ref_slot_count) || 0) < need) return false;
    return true;
}

function irVerdict(occ, spec, backends) {
    const names = new Set(irMatches(spec, backends));
    if (!names.size) return 'no_match';
    return (backends || []).some(b => names.has(b.name) && irFits(occ, b)) ? 'ok' : 'wrong_kind';
}

// A chain the page can edit: a list of strings. Anything else (a string, an
// object, a list with a non-string member) is shown as stored, never rewritten.
function irWellFormed(chain) {
    return Array.isArray(chain) && chain.every(s => typeof s === 'string');
}

// The routing can take an edit only when it is a plain object that came with
// the loaded config. Every config load seeds `routing` (config.py
// _migrate_image_routing, even as {}), so an ABSENT routing means this tab
// did not load it — a fresh object there would, on the first Save, replace
// every stored chain with the one just edited.
function irEditable(routing) {
    return !!routing && typeof routing === 'object' && !Array.isArray(routing);
}

// Read-only survey of the STORED routing. It never mutates: loading the page
// must not turn an untouched chain into an edited one — the save refuses an
// EDITED invalid chain (HTTP 400) but only warns about an unchanged one.
//   loaded     false when the routing is absent (undefined/null) — see irEditable
//   root_ok    false when it is present but not a plain object
//   unknown    keys that are not catalog occasions, in key order
//   malformed  catalog occasions whose chain is not a list of strings
function irSurvey(routing, knownIds) {
    const out = { loaded: true, root_ok: true, unknown: [], malformed: [] };
    if (routing === undefined || routing === null) { out.loaded = false; return out; }
    if (typeof routing !== 'object' || Array.isArray(routing)) { out.root_ok = false; return out; }
    for (const occ of Object.keys(routing)) {
        if (!knownIds.has(occ)) out.unknown.push(occ);
        else if (!irWellFormed(routing[occ])) out.malformed.push(occ);
    }
    return out;
}

// {index: note} for the entries of a stored chain the server skips:
// 'empty' (blank after trim + prefix strip) or 'duplicate' (the same pattern
// as an earlier entry, case-insensitive). Shown, never removed on load.
function irEntryNotes(chain) {
    const notes = {}, seen = new Set();
    (Array.isArray(chain) ? chain : []).forEach((raw, i) => {
        const k = irNormSpec(raw).toLowerCase();
        if (!k) notes[i] = 'empty';
        else if (seen.has(k)) notes[i] = 'duplicate';
        else seen.add(k);
    });
    return notes;
}
// <<< harness-extract:imageRoutingModel

// ── User-facing strings (English only — Python-rendered admin page) ────
const IR_TEXT = {
    rulesTitle: 'Routing', overviewTitle: 'Routing overview',
    rulesIntro: 'One chain per render occasion. A render uses the FIRST entry that names a usable '
              + 'backend right now; a failure re-runs the whole occasion on the next entry. An empty '
              + 'chain uses the cheapest available backend of the right kind, except rig occasions: configure their mesh2rig chains explicitly. A chain whose entries '
              + 'are all unusable fails instead of falling back to the cheapest.',
    position0: 'Position 0: the character\'s own backend glob (Game-Admin → Characters, on the tab of the step: Image, Pose, Base body, Hair or 3D) comes before this chain.',
    emptyChain: 'empty — cheapest available backend of this kind',
    addPlaceholder: 'Backend name or glob, e.g. Flux*', add: 'Add',
    moveUp: 'Move up (earlier)', moveDown: 'Move down (later)', remove: 'Remove',
    noMatch: 'matches no backend', wrongKind: 'only backends of the wrong kind',
    matches: 'matches: {names}', more: '+{n} more', duplicate: 'Already in this chain.',
    entryEmpty: 'empty entry — ignored', entryDuplicate: 'listed twice — ignored, remove one',
    malformed: 'The stored chain is not a list of patterns and is ignored: {raw}. Remove it to edit this occasion.',
    removeChain: 'Remove chain',
    notLoaded: 'Routing is not loaded — reload the page.',
    rootMalformed: 'The stored routing is not an object {occasion: [pattern, …]} and is ignored: {raw}.',
    rootReset: 'Replace with an empty routing',
    unknownTitle: 'Chains for unknown occasions',
    unknownHint: 'These occasion ids are not in the catalog (removed or renamed). They have no effect — remove them.',
    saveHint: 'Changes take effect after Save.',
    saveRefused: 'The last Save was refused — nothing was saved. Fix the chain below and save again:',
    saveWarnings: 'The last Save succeeded with warnings:',
    catalogFailed: 'Could not load the occasion catalog.',
    ovMediaOff: 'Media generation is switched off for this world — nothing renders, whatever the chain resolves to.',
    ovBanner: 'Shows the SAVED configuration as the server resolves it right now — unsaved changes are not included. Nothing is probed.',
    ovTie: 'When several usable backends of a chain entry cost the same, a render rotates between them and may use another one than shown here.',
    ovCharacter: 'For character:', ovNoCharacter: '— no character —', refresh: 'Refresh', loading: 'Loading…',
    ovError: 'Could not load the effective routing ({what}). After a code update the server needs a restart.',
    ovResolved: 'renders on', ovNone: 'no backend', ovCheapest: 'cheapest', ovCharPos: 'character',
    mediaImage: 'image', mediaVideo: 'video', mediaMesh: 'mesh', charScoped: 'per character',
    magicPrompt: 'Magic Prompt',
    magicHub: 'hub default ({v})', magicOn: 'on', magicOff: 'off', magicMixed: 'differs per backend',
    magicHint: 'The AI hub rewrites the prompt for this model before it renders (an enhancer inside the hub '
             + 'workflow; it sees the reference images). Set per chain entry; "hub default" sends nothing. '
             + 'Shown only for entries whose backends offer it. Adds roughly 30-60 s per image.',
    ovMagic: 'Magic Prompt: {v}',
    poseCheck: 'Pose check before generating (LLM)',
    poseCheckHint: 'Before every render of this occasion an LLM (task "Image Pose Check", LLM Routing) repairs '
                 + 'the body logic of the prompt: two arms and two legs per person with one task each, framing '
                 + 'that fits the pose, a clear arrangement of several people. What the image shows stays the '
                 + 'same. Adds one LLM call per image; a failure renders the original prompt. The regenerate '
                 + 'and photo dialogs preset their own checkbox from this switch.',
};

let IR_OCCASIONS = null;   // catalog rows (GET …/occasions)
let IR_EFFECTIVE = null;   // saved explain rows for Rules page markers
let IR_BACKENDS = null;    // backend rows (GET …/backends)
let IR_OV_CHARACTER = '';
let IR_CHARACTERS = null;
let IR_SAVE_NOTICE = null; // {kind: 'error'|'warn', lines: [..]} of the last Save

function irFmt(tpl, vars) {
    return String(tpl).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? String(vars[k]) : m));
}

// A stored value as short JSON for a notice (it is shown, not edited).
function irRaw(v) {
    let t;
    try { t = JSON.stringify(v); } catch (e) { t = String(v); }
    if (t === undefined) t = String(v);
    return t.length > 160 ? t.slice(0, 157) + '…' : t;
}

async function irFetchJson(url) {
    const r = await fetch(url, { credentials: 'same-origin', cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
}

// The stored routing as loaded — read only, may be absent or malformed.
function irStored() {
    const ig = CONFIG.image_generation;
    return (ig && typeof ig === 'object') ? ig.routing : undefined;
}

// The routing object for an EDIT, or null when it cannot take one (absent
// or malformed — irEditable). Never creates or replaces the object.
function irRouting() {
    const r = irStored();
    return irEditable(r) ? r : null;
}

// Edit handlers call this first: null means "refused" (toast + re-render,
// which shows why).
function irRoutingForEdit() {
    let r = irRouting();
    if (irStored() === undefined) {
        touchPath('image_generation.routing');
        if (!CONFIG.image_generation) CONFIG.image_generation = {};
        CONFIG.image_generation.routing = {};
        r = CONFIG.image_generation.routing;
    }
    if (!r) { toast(IR_TEXT.notLoaded, 'error'); irRerender(); }
    return r;
}

async function irLoadCatalog() {
    if (IR_OCCASIONS === null) {
        try { IR_OCCASIONS = (await irFetchJson('/admin/settings/image-routing/occasions')).occasions || []; }
        catch (e) { IR_OCCASIONS = null; toast(IR_TEXT.catalogFailed + ' ' + e.message, 'error'); }
    }
    if (IR_BACKENDS === null) {
        try {
            const d = await irFetchJson('/admin/settings/image-routing/backends');
            IR_BACKENDS = Array.isArray(d) ? d : [];
        } catch (e) { IR_BACKENDS = []; }
    }
}

function irTitle(label, icon) {
    const sec = SCHEMA.image_generation || {};
    return '<h1 class="section-title">' + irEsc(sec.icon || '') + ' ' + irEsc(sec.label || 'Media Generation')
         + ' <span style="color:#8b949e;">›</span> ' + irEsc(icon) + ' ' + irEsc(label) + '</h1>';
}

function irMediaBadge(o) {
    const m = o.media === 'animation' ? 'Animation'
        : o.media === 'video' ? IR_TEXT.mediaVideo
        : o.media === 'mesh' ? IR_TEXT.mediaMesh : IR_TEXT.mediaImage;
    let t = m + (o.rig ? ' · ' + o.rig : '');
    if (o.character_scoped) t += ' · ' + IR_TEXT.charScoped;
    return '<span class="rt-taskchip">' + irEsc(t) + '</span>';
}

async function renderImageRoutingPage(pageId) {
    ACTIVE_PAGE = pageId;
    const content = document.getElementById('content');
    await irLoadCatalog();
    // The user may have navigated away while the catalog loaded.
    if (ACTIVE_SECTION !== 'image_generation' || ACTIVE_PAGE !== pageId) return;
    if (pageId === 'routing_overview') return renderImageRoutingOverview(content);
    try { IR_EFFECTIVE = await irFetchJson('/admin/settings/image-routing/effective'); }
    catch (e) { IR_EFFECTIVE = null; }
    if (ACTIVE_SECTION !== 'image_generation' || ACTIVE_PAGE !== pageId) return;
    return renderImageRoutingRules(content);
}

// Re-render the Rules page in place, keeping the scroll position.
function irRerender(msg) {
    const content = document.getElementById('content');
    const top = content ? content.scrollTop : 0;
    renderImageRoutingRules(content);
    if (content) content.scrollTop = top;
    if (msg) toast(msg, 'success');
}

// Called by saveConfig() in settings.js with every Save outcome. A refusal
// by the image routing validator (HTTP 400, "Image routing: …") and the
// save warnings stay on the Rules page until the next Save.
function imageRoutingSaveResult(ok, result) {
    const r = result || {};
    const detail = typeof r.detail === 'string' ? r.detail : '';
    const warnings = Array.isArray(r.warnings) ? r.warnings.filter(w => typeof w === 'string' && w) : [];
    if (!ok && (detail.startsWith('Image routing:') || detail.startsWith('Pose check:') || detail.startsWith('Magic Prompt:'))) IR_SAVE_NOTICE = { kind: 'error', lines: [detail] };
    else if (ok && warnings.length) IR_SAVE_NOTICE = { kind: 'warn', lines: warnings };
    else IR_SAVE_NOTICE = null;
    if (ACTIVE_SECTION === 'image_generation' && ACTIVE_PAGE === 'routing' && IR_OCCASIONS !== null) irRerender();
}

function irSaveNoticeHtml() {
    const n = IR_SAVE_NOTICE;
    if (!n) return '';
    const err = n.kind === 'error';
    let html = '<div class="rt-card problem" style="margin-bottom:12px;">'
             + '<div style="font-size:12px; font-weight:600; color:' + (err ? '#f85149' : '#d29922') + ';">'
             + (err ? '✖ ' : '⚠ ') + irEsc(err ? IR_TEXT.saveRefused : IR_TEXT.saveWarnings) + '</div>';
    for (const line of n.lines) html += '<div class="desc ' + (err ? 'rt-err' : 'rt-warn') + '">' + irEsc(line) + '</div>';
    return html + '</div>';
}

// ── Rules page ─────────────────────────────────────────────────────────
function renderImageRoutingRules(content) {
    const stored = irStored() === undefined ? {} : irStored();
    const occs = IR_OCCASIONS || [];
    const known = new Set(occs.map(o => o.id));
    const survey = irSurvey(stored, known);
    if (ONLY_OVERRIDES && originOf('image_generation.routing') !== 'instance'
            && originOf('image_generation.pose_check') !== 'instance'
            && originOf('image_generation.magic_prompt') !== 'instance') {
        content.innerHTML = '<div class="section active"><p>No overrides on this page.</p></div>';
        return;
    }
    let html = '<div class="section active">' + irTitle(IR_TEXT.rulesTitle, '🧭');
    html += '<div class="list-origin">' + originBadge('image_generation.routing') + '</div>';
    html += '<div class="desc" style="margin-bottom:12px;">' + irEsc(IR_TEXT.rulesIntro) + ' ' + irEsc(IR_TEXT.saveHint) + '</div>';
    html += irSaveNoticeHtml();
    if (IR_OCCASIONS === null) {
        html += '<div class="rt-err">' + irEsc(IR_TEXT.catalogFailed) + '</div></div>';
        content.innerHTML = html;
        return;
    }

    if (!survey.loaded) {
        html += '<div class="rt-card problem" style="margin-bottom:12px;"><div class="rt-err">'
             + irEsc(IR_TEXT.notLoaded) + '</div></div></div>';
        content.innerHTML = html;
        return;
    }

    if (!survey.root_ok) {
        html += '<div class="rt-card problem" style="margin-bottom:12px;">'
             + '<div class="rt-err">' + irEsc(irFmt(IR_TEXT.rootMalformed, { raw: irRaw(stored) })) + '</div>'
             + '<div style="margin-top:6px;"><button class="btn btn-sm" onclick="irResetRouting()">'
             + irEsc(IR_TEXT.rootReset) + '</button></div></div></div>';
        content.innerHTML = html;
        return;
    }
    const routing = stored || {};

    if (survey.unknown.length) {
        html += '<div class="rt-card problem" style="margin-bottom:12px;">';
        html += '<div style="font-size:12px; font-weight:600; color:#d29922;">⚠ ' + irEsc(IR_TEXT.unknownTitle) + '</div>';
        html += '<div class="desc">' + irEsc(IR_TEXT.unknownHint) + '</div>';
        for (const occ of survey.unknown) {
            html += '<div class="rt-chain-row"><span class="rt-err">' + irEsc(occ) + '</span>'
                 + '<span class="rt-muted">' + irEsc(irRaw(routing[occ])) + '</span>'
                 + '<span style="margin-left:auto;"><button class="btn btn-sm" title="' + irEsc(IR_TEXT.remove) + '" '
                 + 'onclick="irDropOccasion(\'' + sJs(occ) + '\')">✕</button></span></div>';
        }
        html += '</div>';
    }

    const malformed = new Set(survey.malformed);
    for (const o of occs) {
        html += '<div class="rt-card">';
        html += '<div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">'
             + '<span style="font-size:12px; color:#58a6ff; font-weight:600;" title="' + irEsc(o.covers || '') + '">'
             + irEsc(o.label) + '</span>' + irMediaBadge(o)
             + '<span class="rt-muted" style="font-size:11px;">— ' + irEsc(o.id) + '</span></div>';
        if (o.covers) html += '<div class="desc rt-muted">' + irEsc(o.covers) + '</div>';
        if (o.character_scoped) html += '<div class="desc rt-muted">' + irEsc(IR_TEXT.position0) + '</div>';
        if (o.hint) html += '<div class="desc">' + irEsc('Hint: ' + o.hint) + '</div>';
        if (o.pose_check) html += irPoseCheckHtml(o);
        if (malformed.has(o.id)) {
            html += '<div class="rt-chain-row"><span class="rt-err">'
                 + irEsc(irFmt(IR_TEXT.malformed, { raw: irRaw(routing[o.id]) })) + '</span>'
                 + '<span style="margin-left:auto;"><button class="btn btn-sm" '
                 + 'onclick="irDropOccasion(\'' + sJs(o.id) + '\')">' + irEsc(IR_TEXT.removeChain) + '</button></span></div>';
            html += '</div>';
            continue;
        }
        if (!Object.prototype.hasOwnProperty.call(routing, o.id) && (o.default_chain || []).length) {
            html += '<div class="desc rt-muted">(default chain): ' + o.default_chain.map(spec => irEsc(spec) + ' ' + irRulesOverflowMarker(o, spec)).join(' → ') + '</div>';
            html += '<button class="btn btn-sm" onclick="irCustomDefault(\'' + sJs(o.id) + '\', false)">Customize chain</button> '
                  + '<button class="btn btn-sm" onclick="irCustomDefault(\'' + sJs(o.id) + '\', true)">Use cheapest backend</button>';
        } else {
            html += irChainHtml(o, irChain(routing, o.id));
        }
        html += '</div>';
    }
    html += '</div>';
    content.innerHTML = html;
}

// LLM pose check before generating (app/imagegen/pose_check.py): one switch
// per occasion that renders people, stored apart from the chains as
// CONFIG.image_generation.pose_check = {occasion: true}. Off = key absent.
function irPoseFlags() {
    const ig = CONFIG.image_generation;
    const flags = ig && typeof ig === 'object' ? ig.pose_check : undefined;
    return flags && typeof flags === 'object' && !Array.isArray(flags) ? flags : {};
}

function irPoseCheckHtml(o) {
    const on = irPoseFlags()[o.id] === true;
    return '<label class="desc" style="display:flex; gap:6px; align-items:center; margin:4px 0;" '
         + 'title="' + irEsc(IR_TEXT.poseCheckHint) + '">'
         + '<input type="checkbox"' + (on ? ' checked' : '')
         + ' onchange="irSetPoseCheck(\'' + sJs(o.id) + '\', this.checked)">'
         + irEsc(IR_TEXT.poseCheck) + '</label>';
}

// Magic Prompt per chain entry (app/imagegen/magic_prompt.py), stored apart
// from the chains as CONFIG.image_generation.magic_prompt = {occasion: {spec: bool}}.
// "hub default" = key absent = nothing sent. Offered when at least one backend
// the entry matches declares use_magic_prompt (backend row magic_prompt !== null).
function irMagicTable() {
    const ig = CONFIG.image_generation;
    const t = ig && typeof ig === 'object' ? ig.magic_prompt : undefined;
    return t && typeof t === 'object' && !Array.isArray(t) ? t : {};
}

function irMagicPromptHtml(o, spec, backends) {
    if ((o.media || 'image') !== 'image') return '';
    const names = new Set(irMatches(spec, backends));
    const offering = backends.filter(b => names.has(b.name) && b.magic_prompt !== null && b.magic_prompt !== undefined);
    if (!offering.length) return '';
    const defaults = [...new Set(offering.map(b => !!b.magic_prompt))];
    const hubDefault = defaults.length === 1 ? (defaults[0] ? IR_TEXT.magicOn : IR_TEXT.magicOff) : IR_TEXT.magicMixed;
    const row = irMagicTable()[o.id];
    const stored = row && typeof row === 'object' ? row[irNormSpec(spec)] : undefined;
    const cur = stored === true ? 'on' : stored === false ? 'off' : '';
    const opt = (v, label) => '<option value="' + v + '"' + (cur === v ? ' selected' : '') + '>' + irEsc(label) + '</option>';
    return '<label class="rt-muted" style="display:inline-flex; gap:4px; align-items:center;" title="' + irEsc(IR_TEXT.magicHint) + '">'
         + irEsc(IR_TEXT.magicPrompt)
         + '<select onchange="irSetMagicPrompt(\'' + sJs(o.id) + '\', \'' + sJs(irNormSpec(spec)) + '\', this.value)">'
         + opt('', irFmt(IR_TEXT.magicHub, { v: hubDefault })) + opt('on', IR_TEXT.magicOn) + opt('off', IR_TEXT.magicOff)
         + '</select></label>';
}

function irSetMagicPrompt(occ, spec, value) {
    if (!CONFIG.image_generation || typeof CONFIG.image_generation !== 'object') CONFIG.image_generation = {};
    const ig = CONFIG.image_generation;
    if (!ig.magic_prompt || typeof ig.magic_prompt !== 'object' || Array.isArray(ig.magic_prompt)) ig.magic_prompt = {};
    const row = (ig.magic_prompt[occ] && typeof ig.magic_prompt[occ] === 'object') ? ig.magic_prompt[occ] : {};
    if (value === 'on') row[spec] = true;
    else if (value === 'off') row[spec] = false;
    else delete row[spec];
    if (Object.keys(row).length) ig.magic_prompt[occ] = row; else delete ig.magic_prompt[occ];
    touchPath('image_generation.magic_prompt');
    irRerender();
}

function irSetPoseCheck(occ, on) {
    if (!CONFIG.image_generation || typeof CONFIG.image_generation !== 'object') CONFIG.image_generation = {};
    const ig = CONFIG.image_generation;
    if (!ig.pose_check || typeof ig.pose_check !== 'object' || Array.isArray(ig.pose_check)) ig.pose_check = {};
    if (on) ig.pose_check[occ] = true; else delete ig.pose_check[occ];
    touchPath('image_generation.pose_check');
    irRerender();
}

function irCustomDefault(occ, cheapest) {
    const r = irRoutingForEdit();
    if (!r) return;
    const definition = (IR_OCCASIONS || []).find(o => o.id === occ);
    if (!definition) return;
    r[occ] = cheapest ? [] : [...(definition.default_chain || [])];
    touchPath('image_generation.routing');
    irRerender();
}

function irOverflowMarker(targets) {
    if (!targets || !targets.length) return '';
    return '<span class="rt-taskchip" title="' + irEsc(targets.join(', ')) + '">accepts overflow</span>';
}

function irRulesOverflowMarker(o, spec) {
    const occasion = ((IR_EFFECTIVE || {}).occasions || []).find(row => row.id === o.id);
    const row = occasion && (occasion.chain || []).find(row => row.position !== 0 && row.spec === spec);
    return irOverflowMarker(row && row.overflow_targets);
}

function irChainHtml(o, chain) {
    const backends = IR_BACKENDS || [];
    const fitting = backends.filter(b => irFits(o, b)).map(b => b.name);
    const dl = 'ir-dl-' + o.id;
    const notes = irEntryNotes(chain);
    let html = '<datalist id="' + irEsc(dl) + '">' + fitting.map(n => '<option value="' + irEsc(n) + '">').join('') + '</datalist>';
    if (!chain.length) html += '<div class="desc rt-muted">' + irEsc(o.category === 'mesh2rig' ? 'empty rig chain — configure a mesh2rig backend here' : IR_TEXT.emptyChain) + '</div>';
    chain.forEach((spec, i) => {
        html += '<div class="rt-chain-row">';
        html += '<span class="rt-muted" style="min-width:20px;">' + (i + 1) + '.</span>';
        html += '<input type="text" list="' + irEsc(dl) + '" value="' + irEsc(spec) + '" style="min-width:220px;" '
             + 'onchange="irSetEntry(\'' + sJs(o.id) + '\', ' + i + ', this.value)">';
        if (notes[i] === 'empty') html += '<span class="rt-warn">' + irEsc(IR_TEXT.entryEmpty) + '</span>';
        else if (notes[i] === 'duplicate') html += '<span class="rt-warn">' + irEsc(IR_TEXT.entryDuplicate) + '</span>';
        else {
            const verdict = irVerdict(o, spec, backends);
            if (verdict === 'no_match') html += '<span class="rt-warn">' + irEsc(IR_TEXT.noMatch) + '</span>';
            else if (verdict === 'wrong_kind') html += '<span class="rt-err">' + irEsc(IR_TEXT.wrongKind) + '</span>';
            else {
                const names = irMatches(spec, backends);
                const shown = names.slice(0, 4).join(', ') + (names.length > 4 ? ' ' + irFmt(IR_TEXT.more, { n: names.length - 4 }) : '');
                html += '<span class="rt-muted">' + irEsc(irFmt(IR_TEXT.matches, { names: shown })) + '</span>';
            }
        }
        html += irRulesOverflowMarker(o, spec);
        if (!notes[i]) html += irMagicPromptHtml(o, spec, backends);
        html += '<span style="margin-left:auto; display:inline-flex; gap:4px;">';
        html += '<button class="btn btn-sm" title="' + irEsc(IR_TEXT.moveUp) + '"' + (i === 0 ? ' disabled' : '')
             + ' onclick="irMoveEntry(\'' + sJs(o.id) + '\', ' + i + ', -1)">↑</button>';
        html += '<button class="btn btn-sm" title="' + irEsc(IR_TEXT.moveDown) + '"' + (i === chain.length - 1 ? ' disabled' : '')
             + ' onclick="irMoveEntry(\'' + sJs(o.id) + '\', ' + i + ', 1)">↓</button>';
        html += '<button class="btn btn-sm" title="' + irEsc(IR_TEXT.remove) + '"'
             + ' onclick="irRemoveEntry(\'' + sJs(o.id) + '\', ' + i + ')">✕</button>';
        html += '</span></div>';
    });
    html += '<div style="margin-top:6px; display:flex; gap:6px; align-items:center;">'
         + '<input type="text" id="ir-new-' + irEsc(o.id) + '" list="' + irEsc(dl) + '" placeholder="' + irEsc(IR_TEXT.addPlaceholder) + '" '
         + 'style="min-width:220px;" onkeydown="if (event.key === \'Enter\') irAddFromInput(\'' + sJs(o.id) + '\')">'
         + '<button class="btn btn-sm" onclick="irAddFromInput(\'' + sJs(o.id) + '\')">' + irEsc(IR_TEXT.add) + '</button></div>';
    return html;
}

function irAddFromInput(occ) {
    const el = document.getElementById('ir-new-' + occ);
    if (!el || !irNormSpec(el.value)) return;
    const r = irRoutingForEdit();
    if (!r) return;
    if (!irAdd(r, occ, el.value)) {
        if (irNormSpec(el.value)) toast(IR_TEXT.duplicate, 'error');
        return;
    }
    touchPath('image_generation.routing');
    irRerender();
}

function irSetEntry(occ, idx, value) {
    const r = irRoutingForEdit();
    if (!r) return;
    if (!irSet(r, occ, idx, value)) toast(IR_TEXT.duplicate, 'error');
    else touchPath('image_generation.routing');
    irRerender();
}

function irMoveEntry(occ, idx, delta) {
    const r = irRoutingForEdit();
    if (r && irMove(r, occ, idx, delta)) { touchPath('image_generation.routing'); irRerender(); }
}

function irRemoveEntry(occ, idx) {
    const r = irRoutingForEdit();
    if (r && irRemove(r, occ, idx)) { touchPath('image_generation.routing'); irRerender(); }
}

function irDropOccasion(occ) {
    const r = irRoutingForEdit();
    if (!r) return;
    touchPath('image_generation.routing');
    delete r[occ];
    irRerender();
}

// Only offered for a PRESENT but malformed routing (loaded, not an object).
function irResetRouting() {
    const ig = CONFIG.image_generation;
    if (!ig || typeof ig !== 'object' || ig.routing === undefined || ig.routing === null) {
        toast(IR_TEXT.notLoaded, 'error');
        irRerender();
        return;
    }
    touchPath('image_generation.routing');
    ig.routing = {};
    irRerender();
}

// ── Overview page ──────────────────────────────────────────────────────
async function renderImageRoutingOverview(content) {
    if (IR_CHARACTERS === null) {
        try { IR_CHARACTERS = ((await irFetchJson('/characters/list')).characters || []).map(c => c.name).filter(Boolean); }
        catch (e) { IR_CHARACTERS = []; }
    }
    let html = '<div class="section active">' + irTitle(IR_TEXT.overviewTitle, '📋');
    html += '<div class="desc" style="margin-bottom:4px;">' + irEsc(IR_TEXT.ovBanner) + '</div>';
    html += '<div class="desc" style="margin-bottom:8px;">' + irEsc(IR_TEXT.ovTie) + '</div>';
    html += '<div style="margin-bottom:12px; display:flex; gap:8px; align-items:center;">'
         + '<span class="desc">' + irEsc(IR_TEXT.ovCharacter) + '</span>'
         + '<select onchange="irOverviewCharacter(this.value)">'
         + '<option value="">' + irEsc(IR_TEXT.ovNoCharacter) + '</option>'
         + IR_CHARACTERS.map(n => '<option value="' + irEsc(n) + '"' + (n === IR_OV_CHARACTER ? ' selected' : '') + '>' + irEsc(n) + '</option>').join('')
         + '</select>'
         + '<button class="btn btn-sm" onclick="irOverviewRefresh()">' + irEsc(IR_TEXT.refresh) + '</button></div>';
    html += '<div id="ir-ov-body" class="desc">' + irEsc(IR_TEXT.loading) + '</div></div>';
    content.innerHTML = html;
    let data = null, what = '';
    try {
        data = await irFetchJson('/admin/settings/image-routing/effective?character=' + encodeURIComponent(IR_OV_CHARACTER));
    } catch (e) { what = e.message || String(e); }
    const body = document.getElementById('ir-ov-body');
    if (!body || ACTIVE_SECTION !== 'image_generation' || ACTIVE_PAGE !== 'routing_overview') return;
    if (what) { body.className = 'rt-err'; body.textContent = irFmt(IR_TEXT.ovError, { what: what }); return; }
    body.className = '';
    body.innerHTML = irOverviewBody(data || {});
}

function irOverviewCharacter(name) {
    IR_OV_CHARACTER = name || '';
    renderImageRoutingOverview(document.getElementById('content'));
}

function irOverviewRefresh() {
    IR_BACKENDS = null;
    renderImageRoutingPage('routing_overview');
}

// The Magic Prompt value a row's backend renders with (explain row magic_prompt:
// {supported: hub default|null, value: stored|null}); nothing for backends without it.
function irOverviewMagic(m) {
    if (!m || m.supported === null || m.supported === undefined) return '';
    const v = m.value === true ? IR_TEXT.magicOn : m.value === false ? IR_TEXT.magicOff
        : irFmt(IR_TEXT.magicHub, { v: m.supported ? IR_TEXT.magicOn : IR_TEXT.magicOff });
    return '<span class="rt-muted">' + irEsc(irFmt(IR_TEXT.ovMagic, { v: v })) + '</span>';
}

function irOverviewBody(data) {
    let html = '';
    // The world's master switch (image_generation.enabled) gates every render
    // at the one hand-off — the chains below still resolve, nothing runs.
    if (data.media_generation_enabled === false) {
        html += '<div class="rt-card problem" style="margin-bottom:8px;"><div class="rt-err">'
              + irEsc(IR_TEXT.ovMediaOff) + '</div></div>';
    }
    for (const o of (data.occasions || [])) {
        html += '<div class="rt-card" style="margin-bottom:4px;">';
        html += '<div style="font-size:12px; color:#58a6ff; font-weight:600;">' + irEsc(o.label) + ' ' + irMediaBadge(o)
             + ' <span class="rt-muted" style="font-weight:400;">— ' + irEsc(o.id) + '</span></div>';
        let status;
        if (o.via === 'none') status = '<span class="rt-warn">' + irEsc(IR_TEXT.ovNone) + '</span>';
        else status = '<span class="' + (o.via === 'cheapest' ? 'rt-muted' : 'rt-ok') + '">' + irEsc(IR_TEXT.ovResolved) + ' '
                    + irEsc(o.resolved || '') + (o.via === 'cheapest' ? ' (' + irEsc(IR_TEXT.ovCheapest) + ')' : '') + '</span>';
        html += '<div class="rt-chain-row">' + status + '</div>';
        if (o.reason) html += '<div class="desc rt-muted">' + irEsc(o.reason) + '</div>';
        for (const row of (o.chain || [])) {
            const cls = row.status === 'ok' ? 'rt-ok' : (row.status === 'wrong_kind' || row.status === 'no_match' ? 'rt-err' : 'rt-warn');
            const pos = row.position === 0 ? IR_TEXT.ovCharPos : String(row.position);
            html += '<div class="rt-chain-row">'
                 + '<span class="rt-muted" style="min-width:20px;">' + irEsc(pos) + '.</span>'
                 + '<span>' + irEsc(row.spec) + '</span>'
                 + irOverflowMarker(row.overflow_targets)
                 + '<span class="' + cls + '">' + irEsc(row.status_text || row.status) + '</span>'
                 + (row.backend ? '<span class="rt-muted">→ ' + irEsc(row.backend) + '</span>' : '')
                 + irOverviewMagic(row.magic_prompt)
                 + '</div>';
        }
        if (o.retry_entry && (o.chain || []).length) {
            const rp = o.retry_entry.position === 0 ? IR_TEXT.ovCharPos : String(o.retry_entry.position);
            html += '<div class="desc rt-muted">Gate retries (attempt 2+) start at entry ' + irEsc(rp) + '. '
                 + irEsc(o.retry_entry.spec) + ' — attempt N uses entry N, the last entry beyond the chain end.</div>';
        }
        const targets = [...new Set((o.chain || []).flatMap(row => row.overflow_targets || []))];
        if (targets.length) {
            const configured = (CONFIG.image_generation || {}).overflow_after_seconds;
            const after = configured == null ? 90 : Math.max(0, Number(configured));
            html += '<div class="desc rt-muted">Overflow after ' + irEsc(after === 0 ? 'off' : after + ' s')
                 + ' → ' + irEsc(targets.join(', ')) + '</div>';
        }
        html += '</div>';
    }
    return html;
}

function irEsc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
