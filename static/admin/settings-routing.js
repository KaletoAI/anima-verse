// ── LLM Routing: the task-centric editor ─────────────────────
// plan-llm-routing-ui.md. Loaded AFTER static/admin/settings.js, so
// every global of that file (CONFIG, SCHEMA, toast, loadLlmCatalog,
// renderRequirementBadges, ensureModelCaps, …) is available at run time.
//
// The section is a PAGED schema section (config_schema.py → llm_routing.pages):
//   tasks    — one row per catalog task with its ordered LLM chain
//   llms     — the per-LLM editor (provider/model/sampling), tasks read-only
//   overview — what the server would route right now (read-only)
//
// CONFIG.llm_routing is a list of LLM entries
// {name, enabled, preload_on_startup, provider, model, temperature, max_tokens,
//  extra_params, chat_template, tasks: [{task, order}]}. Only the Tasks page edits the
// `tasks` lists — a task's chain is its assignments across ALL entries, ordered.

// >>> harness-extract:routingModel
// Pure functions over CONFIG.llm_routing (a list of LLM entries, each with
// tasks: [{task, order}]). No DOM, no globals — scripts/check_routing_model.js
// runs this block on its own. Orders are per task: the chain of a task is its
// assignments across ALL entries sorted by order (ties by entry index), and
// every mutation renumbers that task's orders to 1..n by position.
function buildTaskChains(routing) {
    const chains = {};
    (routing || []).forEach((entry, idx) => {
        if (!entry || typeof entry !== 'object') return;
        for (const t of (entry.tasks || [])) {
            if (!t || !t.task) continue;
            (chains[t.task] = chains[t.task] || []).push({ entry: idx, order: Number(t.order) || 999 });
        }
    });
    for (const k in chains) chains[k].sort((a, b) => (a.order - b.order) || (a.entry - b.entry));
    return chains;
}
function renumberTask(routing, taskId) {
    const chain = buildTaskChains(routing)[taskId] || [];
    chain.forEach((row, i) => {
        const t = (routing[row.entry].tasks || []).find(x => x && x.task === taskId);
        if (t) t.order = i + 1;
    });
}
function assignTask(routing, taskId, entryIdx) {
    const entry = routing[entryIdx];
    if (!entry) return false;
    if (!Array.isArray(entry.tasks)) entry.tasks = [];
    if (entry.tasks.some(t => t && t.task === taskId)) return false;
    const chain = buildTaskChains(routing)[taskId] || [];
    const max = chain.reduce((m, r) => Math.max(m, r.order), 0);
    entry.tasks.push({ task: taskId, order: max + 1 });
    return true;
}
function unassignTask(routing, taskId, entryIdx) {
    const entry = routing[entryIdx];
    if (!entry || !Array.isArray(entry.tasks)) return false;
    const before = entry.tasks.length;
    const remaining = entry.tasks.filter(t => !(t && t.task === taskId));
    if (remaining.length === before) return false;
    entry.tasks = remaining;
    renumberTask(routing, taskId);
    return true;
}
function moveTask(routing, taskId, entryIdx, delta) {
    const chain = buildTaskChains(routing)[taskId] || [];
    const pos = chain.findIndex(r => r.entry === entryIdx);
    const target = pos + delta;
    if (pos < 0 || target < 0 || target >= chain.length) return false;
    const a = chain[pos], b = chain[target];
    const ta = routing[a.entry].tasks.find(t => t && t.task === taskId);
    const tb = routing[b.entry].tasks.find(t => t && t.task === taskId);
    // Give each a distinct provisional order in the swapped sequence, then renumber.
    ta.order = target + 1; tb.order = pos + 1;
    chain.forEach((r, i) => { if (i !== pos && i !== target) routing[r.entry].tasks.find(t => t && t.task === taskId).order = i + 1; });
    renumberTask(routing, taskId);
    return true;
}
function unknownAssignments(routing, knownIds) {
    const out = [];
    (routing || []).forEach((entry, idx) => {
        for (const t of ((entry && entry.tasks) || [])) {
            if (t && t.task && !knownIds.has(t.task)) out.push({ entry: idx, task: t.task });
        }
    });
    return out;
}
function entriesLosingLastAssignment(routing, entryIdx) {
    const chains = buildTaskChains(routing);
    const mine = ((routing[entryIdx] || {}).tasks || []).map(t => t && t.task).filter(Boolean);
    return mine.filter(tid => (chains[tid] || []).length === 1);
}
// Lanes belong to the MODEL: entries that name the same provider+model run on
// ONE lane pool (app/core/llm_lanes.py → configured_lane_count), so their
// `max_concurrent` is one shared number. These keep it one number in the
// config too, instead of several fields of which only the highest counts.
function poolKeyOf(entry) {
    const p = String((entry && entry.provider) || '').trim();
    const m = String((entry && entry.model) || '').trim();
    return (p && m) ? p + '/' + m : '';
}
function poolSiblings(routing, idx) {
    const key = poolKeyOf((routing || [])[idx]);
    if (!key) return [];
    const out = [];
    (routing || []).forEach((e, i) => { if (i !== idx && poolKeyOf(e) === key) out.push(i); });
    return out;
}
function _laneValue(entry) {
    return Math.max(1, parseInt(entry && entry.max_concurrent, 10) || 1);
}
// What the server runs the pool of `indices` with: the highest value among the
// ENABLED entries. A pool of disabled entries only has no running lanes; the
// highest value is what it would come up with.
function _lanesOf(routing, indices) {
    const rows = indices.map(i => routing[i]).filter(Boolean);
    const on = rows.filter(e => e.enabled !== false);
    return (on.length ? on : rows).reduce((m, e) => Math.max(m, _laneValue(e)), 1);
}
function lanesInForce(routing, idx) {
    return _lanesOf(routing, [idx].concat(poolSiblings(routing, idx)));
}
function setPoolLanes(routing, idx, value) {
    const v = Math.max(1, parseInt(value, 10) || 1);
    const touched = [idx].concat(poolSiblings(routing, idx)).filter(i => routing[i]);
    for (const i of touched) routing[i].max_concurrent = v;
    return touched;
}
// Entry `idx` just got a new provider/model: it takes the number of the pool
// it joined. Alone in its pool it keeps its own.
function adoptPoolLanes(routing, idx) {
    const sibs = poolSiblings(routing, idx);
    if (!sibs.length || !routing[idx]) return false;
    const v = _lanesOf(routing, sibs);
    if (_laneValue(routing[idx]) === v && routing[idx].max_concurrent) return false;
    routing[idx].max_concurrent = v;
    return true;
}
// Pools whose entries disagree get the value in force written into every one
// of them — no behaviour change, the server already ran them with it.
function normalizePoolLanes(routing) {
    const seen = new Set(), changed = [];
    (routing || []).forEach((entry, idx) => {
        const key = poolKeyOf(entry);
        if (!key || seen.has(key)) return;
        seen.add(key);
        const members = [idx].concat(poolSiblings(routing, idx));
        if (members.length < 2) return;
        const v = _lanesOf(routing, members);
        if (members.every(i => _laneValue(routing[i]) === v)) return;
        for (const i of members) routing[i].max_concurrent = v;
        changed.push({ pool: key, lanes: v });
    });
    return changed;
}
// <<< harness-extract:routingModel

// ── User-facing strings ────────────────────────────────────────────────
// Every string this page shows lives here, in ONE table instead of scattered
// through the DOM code. It is NOT a staging area for a translation pass: the
// Python-rendered admin pages are English-only by decision and get no t()
// layer — never add keys for them to shared/languages/*.json
// (guard: scripts/smoke_i18n_orphans.py).
const RT_DEFAULT_TEMP = { chat:0.8, tool:0.1, helper:0.5, image:0.3, embedding:0 };
const RT_TEXT = {
    title: 'LLM Routing', pageTasks: 'Tasks', pageLlms: 'LLMs', pageOverview: 'Overview',
    search: 'Search tasks…', catAll: 'all', thinking: 'thinking 🧠', onlyProblems: 'only problems',
    assignLlm: 'Assign LLM ▾', newLlm: '+ New LLM…', groupAssign: 'Assign LLM to all tasks in this group ▾',
    noLlm: 'no LLM assigned', fallsBack: '→ falls back to', gateOff: 'feature off ({gate}) — no LLM required',
    entryDisabled: '(entry disabled)', providerMissing: 'provider "{name}" does not exist',
    providerOff: 'provider "{name}" disabled',
    providerOffHint: 'The provider is switched off under LLM Providers — this LLM is skipped '
                   + 'until the provider is enabled again (the entry itself keeps its state).',
    notOnServer: '(not on server)', unknownTitle: 'Assignments to unknown tasks',
    unknownHint: 'These task ids are not in the catalog any more (removed or renamed). They have no effect — remove them.',
    active: 'active', preset: 'Runtime preset',
    presetApply: 'Apply preset now', presetHint: 'Acts at once and lasts until the server restarts. It is not part of Save.',
    presetNone: '— none (all tasks active) —',
    createAssign: 'Create & assign', cancel: 'Cancel', loadModels: 'Load Models', selectProvider: '— select provider —',
    selectModel: '— select —', needProviderModel: 'Provider and model are required',
    builtinEmbedding: 'built-in embedding — {model} (CPU, no LLM needed)', saveHint: 'Changes take effect after Save.',
    // Page furniture: headings, tooltips, counters.
    tasksIntro: 'One row per LLM task. A task runs on the FIRST enabled LLM of its chain; the '
              + 'others are fallbacks, in order. Tasks without an LLM are called out.',
    noMatch: 'No task matches the current filter.',
    allDisabled: 'every LLM of this chain is disabled',
    moveUp: 'Move up (earlier fallback)', moveDown: 'Move down (later fallback)',
    unassign: 'Remove this LLM from the task', remove: 'Remove',
    runtimeDisabled: 'runtime-disabled (preset)', tasksOff: 'tasks off',
    activeRuntime: 'Active: {n} tasks runtime-disabled',
    groupAssigned: '{n} task(s) got {llm}', groupNone: 'Every task in this group already has this LLM.',
    newLlmTitle: 'New LLM for this task', name: 'Name (optional)', temperature: 'Temperature',
    maxTokens: 'Max tokens (optional)',
    otherCategory: 'Other',
    // LLMs page: the per-entry accordion.
    llmsIntro: 'Model parameters per entry. Assign tasks on the Tasks page.',
    addLlm: '+ Add LLM', duplicateEntry: 'Duplicate as a new entry', deleteEntry: 'Delete this LLM',
    enabledToggle: 'enabled', disabledToggle: 'disabled',
    toggleHint: 'Click to enable/disable this LLM (task assignments stay)',
    tasksLabel: 'Tasks', noTaskAssigned: 'no task assigned',
    assignOnTasksPage: 'Assign tasks on the Tasks page.', unknownTask: 'unknown task',
    deleteAsk: 'Delete "{name}"?', deleteLosing: 'These tasks would lose their only LLM: {tasks}',
    deleteNoLoss: 'No task loses its only LLM.', deleteConfirm: 'Delete',
    // Lanes are one number per provider+model, shared by every entry on it.
    lanesOne: '{n} lane', lanesMany: '{n} lanes', lanesShared: 'shared',
    poolShared: 'Shared with {names} — same model ({pool}), ONE set of lanes. '
              + 'Changing this number changes it for all of them.',
    poolSharedOff: 'This entry is disabled; the running entries of {pool} use {n}.',
    poolSynced: 'Lanes set to {n} for {names} — they share {pool}.',
    poolAdopted: 'This entry now shares {pool} with {names} and took their lane count ({n}).',
    poolAligned: 'Entries on the same model share one set of lanes. The values currently in force are '
               + '{pools}. Edit Lanes to apply a shared value to every entry.',
    // Overview page: what the server resolves right now.
    ovBanner: 'Shows the SAVED configuration as the server resolves it right now — '
            + 'unsaved changes on the other pages are not included.',
    refresh: 'Refresh', loading: 'Loading…',
    ovError: 'Could not load the effective routing ({what}). After a code update the server needs a restart.',
    ovProviders: 'Providers', ovEntries: 'LLM entries', ovTasks: 'Tasks per category',
    colProvider: 'Provider', colType: 'Type', colEnabled: 'Enabled', colAvailable: 'Available',
    ovProviderMissing: 'provider missing', ovProviderOff: 'provider disabled', ovUnavailable: 'unavailable', ovCooldown: 'cooldown {n}s',
    ovNoTasks: 'no tasks', ovLanesShared: 'shared with {names}', ovSkipped: 'skipped: {why}', ovViaFallback: 'via fallback ({task})',
    ovNone: 'none', ovGatedOff: 'gated off', ovDisabled: 'disabled',
    ovNoProviders: 'No providers configured.', ovNoEntries: 'No LLM entries configured.',
    suitabilityMoved: 'The Tool/Helper suitability test lives under Model Capabilities.',
    capabilitiesLink: 'Model Capabilities',
};

// Category order and colours — the Tasks and Overview pages group by category,
// big chat models on top, small helpers at the bottom.
const _CAT_ORDER = { chat: 0, tool: 1, helper: 2, image: 3, embedding: 4 };
const _CAT_COLORS = {
    chat:   { bg: '#1f3a5f', fg: '#79c0ff', border: '#30547a' },
    tool:   { bg: '#3a2f5f', fg: '#d2a8ff', border: '#54497a' },
    helper: { bg: '#1c3a2c', fg: '#7ee787', border: '#2d553f' },
    image:  { bg: '#5a3a1f', fg: '#ffaa66', border: '#7a543d' },
    embedding: { bg: '#3a1f4f', fg: '#c879ff', border: '#54387a' },
    '':     { bg: '#21262d', fg: '#8b949e', border: '#30363d' },
};

let RT_FILTER = { q: '', cat: '', thinking: false, problems: false };
let RT_NEW_FORM = null;   // taskId while the inline "New LLM" form is open, else null
let RT_CATALOG = null;    // last catalog seen by the renderer (for the click handlers)
// Last /admin/settings/llm-task-state response. Cached because the page
// re-renders on every keystroke in the filter box, and only applyTaskPreset()
// changes that state server-side — a direct renderLlmRoutingPage() call (the
// preset/active-toggle path in settings.js) refetches, rtRerender() reuses.
let RT_TASK_STATE = null;
let RT_KEEP_STATE = false;
// Index of the LLM entry whose inline delete confirmation is open, or null.
// Only one at a time — the box sits under that entry's accordion header.
let RT_DELETE_ASK = null;
// Pools whose lane counts were aligned when the LLMs page was opened
// ([{pool, lanes}]), or null. Cleared by leaving the section's LLMs page.
let RT_POOL_ALIGNED = null;

// A value that ends up INSIDE an inline onclick="fn('…')": escaped for the
// single-quoted JS literal first, then for the HTML attribute. Task ids and
// categories come from the catalog, but an unknown task id comes straight out
// of the saved config — that one is genuinely user-supplied.
function rtJs(s) {
    return esc(String(s === undefined || s === null ? '' : s).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
}

// "{k}" placeholders — the strings above stay one readable sentence each.
function rtFmt(tpl, vars) {
    return String(tpl).replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? String(vars[k]) : m));
}

// How one LLM entry is named everywhere on this page (chain rows, dropdowns).
function rtEntryLabel(entry, idx) {
    const e = entry || {};
    return (e.provider || '?') + ' · ' + (e.name || e.model || ('#' + (idx + 1)));
}

// The user's Uncensored flag from /admin/models as a small coloured tag:
// green "uncensored", red "censored", nothing = not set. Tasks page reads it
// from the catalog (uncensored_models), the Overview from its chain rows.
function rtCensorIcon(flag) {
    if (flag === true) return ' <span class="rt-censor rt-censor-off" title="Marked Uncensored in /admin/models">uncensored</span>';
    if (flag === false) return ' <span class="rt-censor rt-censor-on" title="Marked censored in /admin/models">censored</span>';
    return '';
}
// Plain-text form for <option> labels, which cannot hold markup.
function rtCensorText(flag) {
    return flag === true ? ' (uncensored)' : flag === false ? ' (censored)' : '';
}
function rtModelUncensored(model) {
    const map = (RT_CATALOG && RT_CATALOG.uncensored_models) || {};
    return Object.prototype.hasOwnProperty.call(map, model) ? map[model] : null;
}

function rtRouting() {
    return Array.isArray(CONFIG.llm_routing) ? CONFIG.llm_routing : [];
}

// ── Page dispatch ──────────────────────────────────────────────────────
async function renderLlmRoutingPage(pageId) {
    const content = document.getElementById('content');
    if (RT_KEEP_STATE) RT_KEEP_STATE = false; else RT_TASK_STATE = null;
    const page = pageId || 'tasks';
    if (page !== 'llms') RT_POOL_ALIGNED = null;
    if (ONLY_OVERRIDES && !(page === 'tasks' ? sectionHasOverride('llm_routing') : originOf('llm_routing') === 'instance')) {
        content.innerHTML = '<div class="section active"><p>No overrides on this page.</p></div>';
        return;
    }
    if (page === 'llms') await renderLlmRoutingLlmsPage(content);
    else if (page === 'overview') await renderLlmRoutingOverviewPage(content);
    else await renderLlmRoutingTasksPage(content);
    const title = content.querySelector('.section-title');
    if (title) {
        let badges = originBadge('llm_routing');
        if (page === 'tasks') badges += ' <span>Active tasks</span> ' + originBadge('llm_task_state.disabled_tasks');
        title.insertAdjacentHTML('afterend', '<div class="list-origin">' + badges + '</div>');
    }
}

// Re-render the Tasks page in place. Scroll position and (for the search box)
// focus + caret survive, so typing into the filter does not fight the re-render.
async function rtRerender(msg) {
    const content = document.getElementById('content');
    const top = content ? content.scrollTop : 0;
    RT_KEEP_STATE = true;
    const act = document.activeElement;
    const focusId = act && act.id ? act.id : null;
    const caret = (act && typeof act.selectionStart === 'number') ? act.selectionStart : null;
    await renderLlmRoutingPage('tasks');
    if (content) content.scrollTop = top;
    if (focusId) {
        const el = document.getElementById(focusId);
        if (el) {
            el.focus();
            if (caret !== null && typeof el.setSelectionRange === 'function') {
                try { el.setSelectionRange(caret, caret); } catch (e) { /* not a text input */ }
            }
        }
    }
    if (msg) toast(msg, 'success');
}

// ── Tasks page ─────────────────────────────────────────────────────────
function rtHasAssignment(task, tasks, chains, embeddingBackend, seen = new Set()) {
    if ((chains[task.id] || []).length || task.gated_off || (task.id === 'pose_embedding' && embeddingBackend !== 'external')) return true;
    if (seen.has(task.id)) return false;
    seen.add(task.id);
    const parent = tasks.find(t => t.id === task.fallback);
    return !!parent && rtHasAssignment(parent, tasks, chains, embeddingBackend, seen);
}
function rtRefusalBadge(entry) {
    if (!entry || !(entry.count > 0)) return '';
    const tooltip = (entry.recent || []).slice(0, 3).map(r =>
        String(r.ts || '').slice(11, 16) + ' ' + r.model + ' — ' + r.excerpt).join('\n');
    return ' <span class="rt-warn" title="' + esc(tooltip) + '">'
        + esc(entry.count) + ' refusals / 48h</span>';
}

function rtGroupSummary(tasks, chains, embeddingBackend, category) {
    const missing = tasks.filter(t => (category === undefined || t.category === category) && !rtHasAssignment(t, tasks, chains, embeddingBackend));
    return missing.length ? missing.length + ' task(s) without LLM: ' + missing.map(t => t.label || t.id).join(', ') : 'all assigned';
}
// Groups start collapsed; the browser remembers which ones were OPENED.
function rtReadExpanded() {
    try { return new Set(JSON.parse(localStorage.getItem('rt-expanded') || '[]')); } catch (e) { return new Set(); }
}
function rtToggleCategory(category) {
    const expanded = rtReadExpanded();
    if (expanded.has(category)) expanded.delete(category); else expanded.add(category);
    try { localStorage.setItem('rt-expanded', JSON.stringify([...expanded])); } catch (e) { /* storage may be unavailable */ }
    rtRerender();
}

async function renderLlmRoutingTasksPage(content) {
    const catalog = await loadLlmCatalog();
    RT_CATALOG = catalog;
    const tasks = catalog.tasks || [];
    const routing = rtRouting();

    // Runtime/persistent task state (same endpoint the old per-task view used).
    if (RT_TASK_STATE === null) {
        RT_TASK_STATE = { disabled: [], runtime_disabled: [], presets: {} };
        try {
            const r = await fetch('/admin/settings/llm-task-state', { credentials: 'same-origin' });
            if (r.ok) RT_TASK_STATE = await r.json();
        } catch (e) { /* the page works without it; the toggles still edit CONFIG */ }
    }
    const state = RT_TASK_STATE;
    const persistentDisabled = new Set(((CONFIG.llm_task_state || {}).disabled_tasks || []));
    const runtimeDisabled = new Set(state.runtime_disabled || []);

    const chains = buildTaskChains(routing);
    const providerNames = new Set((CONFIG.providers || []).map(p => p && p.name).filter(Boolean));

    // One batched capability lookup for every model in any chain, BEFORE the
    // markup is built — otherwise the mismatch badges appear only on re-render.
    const capsKeys = [];
    for (const k in chains) {
        for (const row of chains[k]) {
            const e = routing[row.entry] || {};
            if (e.model) capsKeys.push(capsKeyFor(e.provider, e.model));
        }
    }
    await ensureModelCaps(capsKeys);

    // Per task: its chain rows plus everything the problem filter needs.
    const emb = CONFIG.embedding || {};
    const embBackend = emb.backend || 'auto';
    const info = {};
    for (const t of tasks) {
        const rows = (chains[t.id] || []).map(r => {
            const e = routing[r.entry] || {};
            const capsKey = e.model ? capsKeyFor(e.provider, e.model) : '';
            const match = capsKey ? evaluateRoutingMatch(t.requirements, MODEL_CAPS_CACHE[capsKey]) : { missing: [], unknown: false };
            // Only judge the model when the provider's model list is actually
            // loaded — an unloaded provider says nothing about its models.
            const known = PROVIDERS_CACHE[e.provider];
            return {
                entry: r.entry, order: r.order, cfg: e, capsKey: capsKey,
                off: e.enabled === false,
                providerOff: rtProviderOff(e.provider),
                providerMissing: !!(e.provider && !providerNames.has(e.provider)) || !e.provider,
                notOnServer: !!(known && known.length && e.model && !known.includes(e.model)),
                mismatch: (match.missing || []).length > 0,
            };
        });
        // "built-in embedding" is not a missing LLM: pose_embedding runs over
        // CONFIG.embedding (fastembed/ONNX on CPU) unless the backend is external.
        const builtinEmbedding = (t.id === 'pose_embedding' && embBackend !== 'external');
        const emptyProblem = !rtHasAssignment(t, tasks, chains, embBackend);
        const problem = emptyProblem
            || rows.some(r => r.providerMissing)
            || rows.some(r => r.mismatch)
            || (rows.length > 0 && rows.every(r => r.off || r.providerOff));
        info[t.id] = { rows: rows, problem: problem, builtinEmbedding: builtinEmbedding };
    }

    // ── Filters ──
    const q = (RT_FILTER.q || '').trim().toLowerCase();
    const visible = tasks.filter(t => {
        if (RT_FILTER.cat && t.category !== RT_FILTER.cat) return false;
        if (RT_FILTER.thinking && !t.thinking) return false;
        if (RT_FILTER.problems && !info[t.id].problem) return false;
        if (q && !((t.label || '').toLowerCase().includes(q) || (t.id || '').toLowerCase().includes(q))) return false;
        return true;
    });
    visible.sort((a, b) => {
        const ao = _CAT_ORDER[a.category] ?? 99, bo = _CAT_ORDER[b.category] ?? 99;
        if (ao !== bo) return ao - bo;
        return (a.label || '').localeCompare(b.label || '');
    });

    const problemCount = tasks.filter(t => info[t.id].problem).length;
    const catsPresent = [];
    for (const t of tasks) if (!catsPresent.some(c => c.key === t.category)) {
        catsPresent.push({ key: t.category, label: t.category_label || RT_TEXT.otherCategory });
    }
    catsPresent.sort((a, b) => (_CAT_ORDER[a.key] ?? 99) - (_CAT_ORDER[b.key] ?? 99));

    let html = '<div class="section active">';
    html += '<h1 class="section-title">🔧 ' + esc(RT_TEXT.title) + ' — ' + esc(RT_TEXT.pageTasks) + '</h1>';
    html += '<div class="desc" style="margin-bottom:12px;">' + esc(RT_TEXT.tasksIntro) + '</div>';

    // Toolbar: search, category chips, thinking, only problems
    html += '<div class="rt-toolbar">';
    html += '<input type="text" id="rt-search" placeholder="' + esc(RT_TEXT.search) + '" value="' + esc(RT_FILTER.q) + '" '
         + 'oninput="rtSetFilter(\'q\', this.value)" style="min-width:200px;">';
    html += '<span role="button" tabindex="0" class="rt-chip' + (RT_FILTER.cat ? '' : ' on') + '" onclick="rtSetFilter(\'cat\', \'\')">' + esc(RT_TEXT.catAll) + '</span>';
    for (const c of catsPresent) {
        const cc = _CAT_COLORS[c.key] || _CAT_COLORS[''];
        const on = RT_FILTER.cat === c.key;
        html += '<span role="button" tabindex="0" class="rt-chip' + (on ? ' on' : '') + '" style="color:' + cc.fg + ';'
             + (on ? ' background:' + cc.bg + '; border-color:' + cc.fg + ';' : '') + '" '
             + 'onclick="rtSetFilter(\'cat\', \'' + rtJs(c.key) + '\')">' + esc(c.label) + '</span>';
    }
    html += '<span role="button" tabindex="0" class="rt-chip' + (RT_FILTER.thinking ? ' on' : '') + '" onclick="rtSetFilter(\'thinking\', null)">' + esc(RT_TEXT.thinking) + '</span>';
    html += '<span role="button" tabindex="0" class="rt-chip' + (RT_FILTER.problems ? ' on' : '') + '" onclick="rtSetFilter(\'problems\', null)">⚠ '
         + esc(RT_TEXT.onlyProblems) + ' (' + problemCount + ')</span>';
    html += '</div>';

    // Runtime preset (server-side, not persistent): the choice does nothing, its button applies it.
    html += '<div style="margin:10px 0; padding:8px 10px; background:#161b22; border:1px solid #30363d; border-radius:6px;">';
    html += '<div style="font-size:12px; color:#8b949e; margin-bottom:6px;">' + esc(RT_TEXT.preset) + '</div>';
    html += '<div style="display:flex; gap:8px;"><select id="rt-preset" style="background:#0d1117; color:#c9d1d9; border:1px solid #30363d; padding:6px; border-radius:4px; flex:1; min-width:0;">';
    html += '<option value="none">' + esc(RT_TEXT.presetNone) + '</option>';
    for (const p of Object.keys(state.presets || {})) {
        html += '<option value="' + esc(p) + '">' + esc(p) + ' — ' + (state.presets[p] || []).length + ' ' + esc(RT_TEXT.tasksOff) + '</option>';
    }
    html += '</select><button class="btn btn-sm" onclick="applyTaskPreset(document.getElementById(\'rt-preset\').value)">'
         + esc(RT_TEXT.presetApply) + '</button></div>';
    html += '<div class="desc" style="margin-top:4px;">' + esc(RT_TEXT.presetHint) + '</div>';
    if (runtimeDisabled.size) {
        html += '<div class="rt-warn" style="font-size:11px; margin-top:4px;">' + esc(rtFmt(RT_TEXT.activeRuntime, { n: runtimeDisabled.size })) + '</div>';
    }
    html += '</div>';

    // Assignments to task ids the catalog does not know any more.
    const knownIds = new Set(tasks.map(t => t.id));
    const unknown = unknownAssignments(routing, knownIds);
    if (unknown.length) {
        html += '<div class="rt-card problem" style="margin-bottom:12px;">';
        html += '<div style="font-size:12px; font-weight:600; color:#d29922;">⚠ ' + esc(RT_TEXT.unknownTitle) + '</div>';
        html += '<div class="desc">' + esc(RT_TEXT.unknownHint) + '</div>';
        for (const u of unknown) {
            html += '<div class="rt-chain-row">';
            html += '<span class="rt-err">' + esc(u.task) + '</span>';
            html += '<span class="rt-muted">' + esc(rtEntryLabel(routing[u.entry], u.entry)) + '</span>';
            html += '<span style="margin-left:auto;"><button class="btn btn-sm" title="' + esc(RT_TEXT.remove) + '" '
                 + 'onclick="rtRemoveUnknown(' + u.entry + ', \'' + rtJs(u.task) + '\')">✕</button></span>';
            html += '</div>';
        }
        html += '</div>';
    }

    if (!visible.length) {
        html += '<div class="desc">' + esc(RT_TEXT.noMatch) + '</div>';
    }

    const labelById = {};
    for (const t of tasks) labelById[t.id] = t.label || t.id;

    const expanded = rtReadExpanded();
    let lastCat = null;
    for (const t of visible) {
        if (t.category !== lastCat) {
            lastCat = t.category;
            const cc = _CAT_COLORS[t.category] || _CAT_COLORS[''];
            html += '<div style="margin:16px 0 6px 0; display:flex; align-items:center; gap:8px; flex-wrap:wrap;">';
            html += '<div style="padding:4px 10px; background:' + cc.bg + '; color:' + cc.fg + '; '
                 + 'border-left:3px solid ' + cc.fg + '; border-radius:3px; font-size:11px; font-weight:600; '
                 + 'letter-spacing:0.3px; text-transform:uppercase;">'
                 + esc(t.category_label || RT_TEXT.otherCategory) + '</div>';
            const folded = !q && !expanded.has(t.category);
            html += '<button id="rt-category-' + esc(t.category) + '" type="button" class="btn btn-sm" aria-expanded="' + !folded + '" aria-label="Toggle ' + esc(t.category_label || t.category) + '" onclick="rtToggleCategory(\'' + rtJs(t.category) + '\')">' + (folded ? '▸' : '▾') + '</button>';
            if (folded) {
                const summary = rtGroupSummary(tasks, chains, embBackend, t.category);
                const missing = summary !== 'all assigned';
                html += '<span class="' + (missing ? 'rt-warn' : 'rt-ok') + '" style="opacity:0.8">' + esc(summary) + '</span>';
            }
            html += '<span title="Applies to all tasks in this category, including tasks hidden by search or filters.">';
            html += rtEntrySelect('rtGroupAssign(\'' + rtJs(t.category) + '\', this.value)', RT_TEXT.groupAssign, false);
            html += '</span></div>';
        }

        if (!q && !expanded.has(t.category)) continue;
        const nfo = info[t.id];
        const cc = _CAT_COLORS[t.category] || _CAT_COLORS[''];
        const persistOff = persistentDisabled.has(t.id);
        const runtimeOff = runtimeDisabled.has(t.id);
        // The category colour rides on an inline style; a problem card keeps the
        // warning colour from .rt-card.problem, so it must NOT be overridden here.
        const style = (nfo.problem ? '' : 'border-left-color:' + cc.fg + ';')
                    + ((persistOff || runtimeOff) ? ' opacity:0.55;' : '');
        html += '<div class="rt-card' + (nfo.problem ? ' problem' : '') + '" style="' + style + '">';

        html += '<div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">';
        html += '<div style="font-size:12px; color:#58a6ff; font-weight:600;">' + esc(t.label) + rtRefusalBadge(t.refusals_48h);
        if (t.category_label) {
            html += ' <span style="font-size:10px; color:' + cc.fg + '; font-weight:400; background:' + cc.bg
                 + '; padding:1px 6px; border-radius:8px; margin-left:4px;">' + esc(t.category_label) + '</span>';
        }
        if (t.thinking) html += ' <span title="runs with thinking">🧠</span>';
        html += ' <span class="rt-muted" style="font-weight:400;">— ' + esc(t.id) + '</span>';
        html += '</div>';
        html += '<label style="display:inline-flex; align-items:center; gap:4px; font-size:11px; color:#8b949e; cursor:pointer; white-space:nowrap;">';
        html += '<input type="checkbox" ' + (persistOff ? '' : 'checked') + ' onchange="toggleTaskPersistent(\'' + rtJs(t.id) + '\', !this.checked)"> '
             + esc(RT_TEXT.active) + '</label>';
        html += '</div>';

        html += renderRequirementBadges(t.requirements, catalog);
        if (runtimeOff) html += '<div class="rt-warn" style="font-size:11px;">' + esc(RT_TEXT.runtimeDisabled) + '</div>';
        if (t.gated_off) {
            html += '<div class="desc rt-muted">' + esc(rtFmt(RT_TEXT.gateOff, { gate: t.gate || '' })) + '</div>';
        }

        if (!nfo.rows.length) {
            if (nfo.builtinEmbedding) {
                html += '<div class="desc rt-ok">' + esc(rtFmt(RT_TEXT.builtinEmbedding,
                    { model: emb.internal_model || 'bge-small-en' })) + '</div>';
            } else if (!t.gated_off) {
                let line = '<div class="desc ' + (rtHasAssignment(t, tasks, chains, embBackend) ? 'rt-muted' : 'rt-warn') + '">' + (rtHasAssignment(t, tasks, chains, embBackend) ? '' : esc(RT_TEXT.noLlm));
                if (t.fallback) {
                    line += ' <span class="rt-muted">' + esc(RT_TEXT.fallsBack) + ' '
                         + esc(labelById[t.fallback] || t.fallback) + '</span>';
                }
                html += line + '</div>';
            }
        } else {
            html += '<div style="margin-top:4px;">';
            nfo.rows.forEach((r, i) => {
                html += '<div class="rt-chain-row' + (r.off || r.providerOff ? ' off' : '') + '">';
                html += '<span class="rt-muted" style="min-width:20px;">' + r.order + '.</span>';
                html += '<span>' + esc(rtEntryLabel(r.cfg, r.entry)) + rtCensorIcon(rtModelUncensored((r.cfg || {}).model)) + '</span>';
                if (r.off) html += '<span class="rt-warn" style="text-decoration:none;">' + esc(RT_TEXT.entryDisabled) + '</span>';
                if (r.providerOff) {
                    html += '<span class="rt-warn" style="text-decoration:none;" title="' + esc(RT_TEXT.providerOffHint) + '">'
                         + esc(rtFmt(RT_TEXT.providerOff, { name: r.cfg.provider })) + '</span>';
                }
                if (r.providerMissing) {
                    html += '<span class="rt-err" style="text-decoration:none;">'
                         + esc(rtFmt(RT_TEXT.providerMissing, { name: r.cfg.provider || '?' })) + '</span>';
                }
                if (r.notOnServer) html += '<span class="rt-muted">' + esc(RT_TEXT.notOnServer) + '</span>';
                if (r.capsKey) html += renderMatchBadges(t.requirements, r.capsKey);
                html += '<span style="margin-left:auto; display:inline-flex; gap:4px;">';
                html += '<button class="btn btn-sm" title="' + esc(RT_TEXT.moveUp) + '"' + (i === 0 ? ' disabled' : '')
                     + ' onclick="rtMove(\'' + rtJs(t.id) + '\', ' + r.entry + ', -1)">↑</button>';
                html += '<button class="btn btn-sm" title="' + esc(RT_TEXT.moveDown) + '"' + (i === nfo.rows.length - 1 ? ' disabled' : '')
                     + ' onclick="rtMove(\'' + rtJs(t.id) + '\', ' + r.entry + ', 1)">↓</button>';
                html += '<button class="btn btn-sm" title="' + esc(RT_TEXT.unassign) + '"'
                     + ' onclick="rtUnassign(\'' + rtJs(t.id) + '\', ' + r.entry + ')">✕</button>';
                html += '</span>';
                html += '</div>';
            });
            if (nfo.rows.every(r => r.off || r.providerOff)) {
                html += '<div class="desc rt-warn">' + esc(RT_TEXT.allDisabled) + '</div>';
            }
            html += '</div>';
        }

        // Assign row: pick an existing LLM or open the inline "new LLM" form.
        html += '<div style="margin-top:6px; display:flex; gap:6px; flex-wrap:wrap; align-items:center;">';
        html += rtEntrySelect('rtAssign(\'' + rtJs(t.id) + '\', this.value)', RT_TEXT.assignLlm, true,
            new Set(nfo.rows.map(r => r.entry)));
        html += '</div>';
        if (RT_NEW_FORM === t.id) html += rtNewLlmForm(t);
        html += '</div>';
    }

    // Where the capability data behind the mismatch badges is maintained.
    html += '<div class="desc" style="margin-top:16px;">🧪 ' + esc(RT_TEXT.suitabilityMoved)
         + ' <a href="/admin/models" target="_blank" style="color:#58a6ff;">' + esc(RT_TEXT.capabilitiesLink) + '</a></div>';

    html += '</div>';
    content.innerHTML = html;
    rtAttachNewModel();
}

// One <select> over CONFIG.llm_routing. `withNew` adds the "+ New LLM…" option
// (the per-task assign dropdown); the group dropdown only assigns existing ones.
// `excludeIdx` (a Set of entry indices) hides entries that are already in the
// chain of this task — picking one could only be a no-op.
function rtEntrySelect(onchangeJs, placeholder, withNew, excludeIdx) {
    const routing = rtRouting();
    let html = '<select onchange="' + onchangeJs + '" style="background:#0d1117; color:#c9d1d9; border:1px solid #30363d; padding:4px 6px; border-radius:4px; font-size:12px;">';
    html += '<option value="">' + esc(placeholder) + '</option>';
    // Same order as the LLMs page: provider, then LLM name.
    rtLlmsOrder(routing, { item_label_field: ['name', 'model'] }).forEach(i => {
        const e = routing[i];
        if (excludeIdx && excludeIdx.has(i)) return;
        html += '<option value="' + i + '">' + esc(rtEntryLabel(e, i) + rtCensorText(rtModelUncensored((e || {}).model))) + (e && e.enabled === false ? ' ' + esc(RT_TEXT.entryDisabled) : '') + '</option>';
    });
    if (withNew) html += '<option value="__new__">' + esc(RT_TEXT.newLlm) + '</option>';
    html += '</select>';
    return html;
}

// Inline form for a brand-new LLM entry that is assigned to `task` right away.
function rtNewLlmForm(task) {
    const providers = CONFIG.providers || [];
    const temp = RT_DEFAULT_TEMP[task.category];
    let html = '<div class="rt-newform">';
    html += '<div style="grid-column:1 / -1; font-size:12px; color:#8b949e; font-weight:600;">' + esc(RT_TEXT.newLlmTitle) + '</div>';
    html += '<label style="font-size:11px; color:#8b949e;">' + esc(RT_TEXT.name) + '</label>';
    html += '<input type="text" id="rt-new-name">';
    html += '<label style="font-size:11px; color:#8b949e;">Provider</label>';
    html += '<select id="rt-new-provider">';
    html += '<option value="">' + esc(RT_TEXT.selectProvider) + '</option>';
    for (const p of providers) html += '<option value="' + esc(p.name) + '">' + esc(p.name) + ' (' + esc(p.type || '') + ')'
         + (p.enabled === false ? ' — disabled' : '') + '</option>';
    html += '</select>';
    html += '<label style="font-size:11px; color:#8b949e;">Model</label>';
    html += ModelCombobox.render({id: 'rt-new-model', value: '', ariaLabel: 'Model'});
    html += '<label style="font-size:11px; color:#8b949e;">' + esc(RT_TEXT.temperature) + '</label>';
    html += '<input type="number" step="0.05" id="rt-new-temp" value="' + (temp === undefined ? 0.5 : temp) + '">';
    html += '<label style="font-size:11px; color:#8b949e;">' + esc(RT_TEXT.maxTokens) + '</label>';
    html += '<input type="number" id="rt-new-maxtok">';
    html += '<div style="grid-column:1 / -1; display:flex; gap:6px;">';
    html += '<button class="btn btn-sm" onclick="rtNewLlmCreate(\'' + rtJs(task.id) + '\')">' + esc(RT_TEXT.createAssign) + '</button>';
    html += '<button class="btn btn-sm" onclick="rtNewLlmCancel()">' + esc(RT_TEXT.cancel) + '</button>';
    html += '</div>';
    html += '</div>';
    return html;
}

// ── Click handlers (called from the inline onclick/onchange above) ──────
function rtSetFilter(kind, value) {
    if (kind === 'q') RT_FILTER.q = value || '';
    else if (kind === 'cat') RT_FILTER.cat = value || '';
    else if (kind === 'thinking') RT_FILTER.thinking = !RT_FILTER.thinking;
    else if (kind === 'problems') RT_FILTER.problems = !RT_FILTER.problems;
    rtRerender();   // no toast: a filter changes nothing that needs saving
}

function rtAssign(taskId, entryIdxOrNew) {
    if (entryIdxOrNew === '' || entryIdxOrNew === null || entryIdxOrNew === undefined) return;
    if (entryIdxOrNew === '__new__') { rtNewLlmOpen(taskId); return; }
    const idx = parseInt(entryIdxOrNew, 10);
    if (isNaN(idx)) return;
    const changed = assignTask(rtRouting(), taskId, idx);
    RT_NEW_FORM = null;
    if (changed) touchPath('llm_routing');
    rtRerender(changed ? RT_TEXT.saveHint : '');
}

function rtUnassign(taskId, entryIdx) {
    const changed = unassignTask(rtRouting(), taskId, entryIdx);
    if (changed) touchPath('llm_routing');
    rtRerender(changed ? RT_TEXT.saveHint : '');
}

function rtMove(taskId, entryIdx, delta) {
    if (!moveTask(rtRouting(), taskId, entryIdx, delta)) return;
    touchPath('llm_routing');
    rtRerender(RT_TEXT.saveHint);
}

// Append to every catalog task in the category, regardless of filters.
function rtGroupAssign(category, entryIdx) {
    if (entryIdx === '' || entryIdx === null || entryIdx === undefined) return;
    const idx = parseInt(entryIdx, 10);
    if (isNaN(idx)) return;
    const routing = rtRouting();
    const catalog = RT_CATALOG || { tasks: [] };
    let n = 0;
    for (const t of (catalog.tasks || [])) {
        if (t.category !== category) continue;
        if (assignTask(routing, t.id, idx)) { renumberTask(routing, t.id); n++; }
    }
    if (!n) { rtRerender(); toast(RT_TEXT.groupNone, 'error'); return; }
    touchPath('llm_routing');
    rtRerender(rtFmt(RT_TEXT.groupAssigned, { n: n, llm: rtEntryLabel(routing[idx], idx) }) + ' — ' + RT_TEXT.saveHint);
}

function rtNewLlmOpen(taskId) {
    RT_NEW_FORM = taskId;
    rtRerender();
}

function rtNewLlmCancel() {
    RT_NEW_FORM = null;
    rtRerender();
}

function rtNewLlmCreate(taskId) {
    const name = (document.getElementById('rt-new-name') || {}).value || '';
    const provider = (document.getElementById('rt-new-provider') || {}).value || '';
    const model = (document.getElementById('rt-new-model') || {}).value || '';
    const tempRaw = (document.getElementById('rt-new-temp') || {}).value;
    const maxRaw = (document.getElementById('rt-new-maxtok') || {}).value;
    if (!provider || !model) { toast(RT_TEXT.needProviderModel, 'error'); return; }
    // Unparsable numbers fall back instead of writing NaN into the config:
    // the temperature to the category default, max_tokens to "not set".
    const task = ((RT_CATALOG || {}).tasks || []).find(x => x && x.id === taskId);
    const defTemp = RT_DEFAULT_TEMP[task ? task.category : ''];
    const temp = parseFloat(tempRaw);
    const maxTok = parseInt(maxRaw, 10);
    const entry = {
        name: name.trim(),
        enabled: true,
        preload_on_startup: false,
        provider: provider,
        model: model,
        temperature: isNaN(temp) ? (defTemp === undefined ? 0.5 : defTemp) : temp,
        tasks: [],
    };
    if (!isNaN(maxTok)) entry.max_tokens = maxTok;
    const routing = rtRouting();
    touchPath('llm_routing');
    if (!Array.isArray(CONFIG.llm_routing)) CONFIG.llm_routing = routing;
    routing.push(entry);
    // A second sampling profile of a model that already has an entry runs on
    // that model's lanes — it starts with their number, not with 1.
    adoptPoolLanes(routing, routing.length - 1);
    assignTask(routing, taskId, routing.length - 1);
    RT_NEW_FORM = null;
    rtRerender(RT_TEXT.saveHint);
}

function rtRemoveUnknown(entryIdx, taskId) {
    const changed = unassignTask(rtRouting(), taskId, entryIdx);
    if (changed) touchPath('llm_routing');
    rtRerender(changed ? RT_TEXT.saveHint : '');
}

function rtAttachNewModel() {
    if (!document.getElementById('rt-new-model')) return;
    ModelCombobox.attach('rt-new-model', {
        loadModels: () => providerModelNames((document.getElementById('rt-new-provider') || {}).value),
        onChange: () => {}
    });
}

// ── LLMs page ──────────────────────────────────────────────────────────
// The per-entry accordion of CONFIG.llm_routing. Same markup as the generic
// renderArrayItem() in settings.js, with two differences: the ✕ opens an
// inline confirmation that names the tasks losing their only LLM (no
// confirm() dialog), and the `tasks` field renders as read-only chips —
// assignment happens on the Tasks page.
async function renderLlmRoutingLlmsPage(content) {
    // Awaited so the chips can show task LABELS instead of raw ids; the
    // catalog is cached after the first page view.
    await loadLlmCatalog();
    const def = SCHEMA.llm_routing || { fields: {} };
    const routing = rtRouting();

    const fields = rtEntryFields(def);
    // A config from before the lane count was kept in step may hold several
    // values for one model. The notice stays up until the page is left, so a
    // re-render (delete confirmation, …) does not make it vanish unread.
    // Survey a copy: rendering must never normalize the stored entries.
    const aligned = normalizePoolLanes(JSON.parse(JSON.stringify(routing)));
    if (aligned.length) RT_POOL_ALIGNED = aligned;

    let html = '<div class="section active">';
    html += '<h1 class="section-title">🧠 ' + esc(RT_TEXT.title) + ' › ' + esc(RT_TEXT.pageLlms) + '</h1>';
    html += '<div class="desc" style="margin-bottom:12px;">' + esc(RT_TEXT.llmsIntro) + '</div>';
    if (RT_POOL_ALIGNED) {
        const pools = RT_POOL_ALIGNED.map(a => a.pool + ' → ' + a.lanes).join(', ');
        html += '<div class="rt-confirm" style="margin-bottom:12px;"><div class="rt-warn" style="font-size:12px;">'
             + esc(rtFmt(RT_TEXT.poolAligned, { pools: pools })) + '</div></div>';
    }
    html += '<div style="margin-bottom:12px;">';
    html += '<button class="btn btn-sm" onclick="addArrayItem(\'llm_routing\', \'array\')">' + esc(RT_TEXT.addLlm) + '</button>';
    html += '</div>';
    html += '<div id="arr-llm_routing">';
    // Listed by provider, then LLM name; the paths keep the real array index.
    rtLlmsOrder(routing, def).forEach(idx => {
        html += rtRenderEntryItem(def, fields, routing[idx] || {}, 'llm_routing[' + idx + ']', idx);
    });
    html += '</div>';
    if (!routing.length) html += '<div class="desc rt-muted">' + esc(RT_TEXT.ovNoEntries) + '</div>';
    html += '</div>';
    content.innerHTML = html;
    // Temperature/max_tokens are meaningless on an embedding entry — the
    // post-pass hides them (the fields carry data-embedhide-entry).
    applyEmbedVisibility();
}

// The fields of ONE entry, in the order the LLMs page declares them
// (schema: llm_routing.pages[id=llms].fields). A field the page forgot is
// appended instead of disappearing — the same safety net resolvePages() gives
// the generic paged sections; scripts/smoke_admin_pages.py makes sure it never
// has to catch anything. The page's `header_fields` (enabled) are left out:
// they render as the click toggle in the entry header (rtRenderEntryItem).
function rtEntryFields(def) {
    const all = def.fields || {};
    const page = ((def.pages || []).find(p => p && p.id === 'llms') || {});
    const listed = Array.isArray(page.fields) ? page.fields : [];
    const inHeader = new Set(Array.isArray(page.header_fields) ? page.header_fields : []);
    const out = {};
    for (const key of listed) if (all[key]) out[key] = all[key];
    for (const key of Object.keys(all)) if (!out[key] && !inHeader.has(key)) out[key] = all[key];
    return out;
}

// One accordion item. Mirrors renderArrayItem() (settings.js) — kept separate
// because the delete button must not reach removeItem() — an llm_routing
// entry's removal has to renumber its tasks' chains (rtDeleteEntryConfirm).
// Array indices of the LLM entries, sorted by provider, then LLM name
// (name, else model); equal pairs keep their stored order.
function rtLlmsOrder(routing, def) {
    const cmp = (a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' });
    return routing
        .map((item, idx) => ({ idx,
            provider: String((item || {}).provider || ''),
            name: _itemLabel(item || {}, def.item_label_field, 'Item ' + idx) }))
        .sort((a, b) => cmp(a.provider, b.provider) || cmp(a.name, b.name) || a.idx - b.idx)
        .map(o => o.idx);
}

function rtRenderEntryItem(def, fields, item, path, idx) {
    const name = _itemLabel(item, def.item_label_field, 'Item ' + idx);
    const label = item.provider ? item.provider + ' · ' + name : name;
    const openClass = OPEN_ITEMS.has(path) ? ' open' : '';
    const on = item.enabled !== false;
    const provOff = rtProviderOff(item.provider);
    let html = '<div class="array-item rt-entry ' + (on ? 'rt-on' : 'rt-off') + (provOff ? ' rt-prov-off' : '')
             + openClass + '" id="item-' + path + '">';
    html += '<div role="button" tabindex="0" class="array-item-header" onclick="toggleArrayItem(this, \'' + path + '\')">';
    html += '<span class="chevron">▶</span> ';
    html += '<span class="title" style="margin-left:6px;">' + esc(label) + '</span>';
    html += '<button class="rt-toggle" title="' + esc(RT_TEXT.toggleHint) + '"'
         + ' onclick="event.stopPropagation(); rtToggleEntry(' + idx + ')">'
         + esc(on ? RT_TEXT.enabledToggle : RT_TEXT.disabledToggle) + '</button>';
    // Always in the DOM (hidden while the provider is on), so a provider
    // change in the accordion can show it without a re-render.
    html += '<span class="rt-prov-badge" data-prov-off="' + idx + '" title="' + esc(RT_TEXT.providerOffHint) + '"'
         + (provOff ? '' : ' hidden') + '>' + esc(rtFmt(RT_TEXT.providerOff, { name: item.provider || '' })) + '</span>';
    html += '<span class="rt-muted" style="margin-left:8px; font-size:11px;" data-pool-head="' + idx + '">'
         + esc(rtPoolHeadText(idx)) + '</span>';
    html += '<button class="btn btn-sm" style="margin-left:8px;" title="' + esc(RT_TEXT.duplicateEntry)
         + '" onclick="event.stopPropagation(); duplicateItem(\'' + path + '\')">⧉</button>';
    html += '<button class="btn btn-sm btn-danger" style="margin-left:4px;" title="' + esc(RT_TEXT.deleteEntry)
         + '" onclick="event.stopPropagation(); rtDeleteEntryAsk(' + idx + ')">✕</button>';
    html += '</div>';
    // Outside the body, so the question stays visible on a collapsed item.
    if (RT_DELETE_ASK === idx) html += rtDeleteConfirmBox(item, idx);
    html += '<div class="array-item-body">';
    html += renderFields(fields, item, path, true);
    html += '</div></div>';
    return html;
}

// Click on the header toggle: flips `enabled` in place — a re-render would
// collapse the accordion and lose the scroll position. The lane texts follow,
// because a disabled entry no longer counts toward its pool's lanes in force.
function rtToggleEntry(idx) {
    const entry = rtRouting()[idx];
    if (!entry) return;
    entry.enabled = entry.enabled === false;
    touchPath('llm_routing');
    const el = document.getElementById('item-llm_routing[' + idx + ']');
    if (el) {
        el.classList.toggle('rt-on', entry.enabled);
        el.classList.toggle('rt-off', !entry.enabled);
        const btn = el.querySelector('.rt-toggle');
        if (btn) btn.textContent = entry.enabled ? RT_TEXT.enabledToggle : RT_TEXT.disabledToggle;
    }
    rtRefreshPools();
}

// True when `name` is a provider switched off under LLM Providers — its
// entries are skipped by the routing exactly like disabled entries
// (llm_router.disabled_providers).
function rtProviderOff(name) {
    if (!name) return false;
    return (CONFIG.providers || []).some(p => p && p.name === name && p.enabled === false);
}

// The provider of entry `path` changed: the header marker follows in place.
function rtProviderStateChanged(path) {
    const m = /^llm_routing\[(\d+)\]\./.exec(path || '');
    if (!m) return;
    const idx = parseInt(m[1], 10);
    const entry = rtRouting()[idx] || {};
    const off = rtProviderOff(entry.provider);
    const el = document.getElementById('item-llm_routing[' + idx + ']');
    if (el) el.classList.toggle('rt-prov-off', off);
    const badge = document.querySelector('[data-prov-off="' + idx + '"]');
    if (badge) {
        badge.hidden = !off;
        badge.textContent = rtFmt(RT_TEXT.providerOff, { name: entry.provider || '' });
    }
}

// ── Lanes: one number per provider+model ───────────────────────────────
function rtLanesText(n) {
    return rtFmt(n === 1 ? RT_TEXT.lanesOne : RT_TEXT.lanesMany, { n: n });
}

function rtEntryName(idx) {
    const e = rtRouting()[idx] || {};
    return e.name || e.model || ('#' + (idx + 1));
}

// Collapsed accordion header: the lane count in force, and whether it is shared.
function rtPoolHeadText(idx) {
    const routing = rtRouting();
    if (!poolKeyOf(routing[idx])) return '';
    const shared = poolSiblings(routing, idx).length > 0;
    return rtLanesText(lanesInForce(routing, idx)) + (shared ? ' · ' + RT_TEXT.lanesShared : '');
}

// The line under the Lanes field of an entry that shares its model. Called
// from renderFields() in settings.js for a schema field with `pool_shared`.
function rtPoolNote(entryPath) {
    const m = /^llm_routing\[(\d+)\]$/.exec(entryPath || '');
    if (!m) return '';
    // Always in the DOM (hidden while the entry is alone on its model), so
    // rtRefreshPools() can show it the moment a second entry joins.
    const text = rtPoolNoteText(parseInt(m[1], 10));
    return '<div class="desc rt-warn" style="text-decoration:none;" data-pool-note="' + m[1] + '"'
         + (text ? '' : ' hidden') + '>' + text + '</div>';
}

function rtPoolNoteText(idx) {
    const routing = rtRouting();
    const sibs = poolSiblings(routing, idx);
    if (!sibs.length) return '';
    const pool = poolKeyOf(routing[idx]);
    let text = rtFmt(RT_TEXT.poolShared, { names: sibs.map(rtEntryName).join(', '), pool: pool });
    if (routing[idx].enabled === false) {
        text += ' ' + rtFmt(RT_TEXT.poolSharedOff, { pool: pool, n: lanesInForce(routing, idx) });
    }
    return esc(text);
}

// Notes, header texts and Lanes inputs follow CONFIG without a re-render — a
// re-render would collapse the accordion the admin is typing in.
function rtRefreshPools() {
    const routing = rtRouting();
    document.querySelectorAll('[data-pool-note]').forEach(el => {
        const text = rtPoolNoteText(parseInt(el.getAttribute('data-pool-note'), 10));
        el.innerHTML = text;
        el.hidden = !text;
    });
    document.querySelectorAll('[data-pool-head]').forEach(el => {
        el.textContent = rtPoolHeadText(parseInt(el.getAttribute('data-pool-head'), 10));
    });
    routing.forEach((entry, i) => {
        const input = document.getElementById('f-llm_routing[' + i + '].max_concurrent');
        if (input && entry && entry.max_concurrent) input.value = entry.max_concurrent;
    });
}

// onchange of the Lanes field (renderInput() in settings.js, `pool_shared`):
// the number goes to every entry of the same provider+model.
function rtSetLanes(path, value) {
    const m = /^llm_routing\[(\d+)\]\.max_concurrent$/.exec(path || '');
    if (!m) { setVal(path, value); return; }
    const routing = rtRouting();
    const idx = parseInt(m[1], 10);
    touchPath('llm_routing');
    const touched = setPoolLanes(routing, idx, value);
    rtRefreshPools();
    if (touched.length > 1) {
        toast(rtFmt(RT_TEXT.poolSynced, { n: routing[idx].max_concurrent,
            names: touched.map(rtEntryName).join(', '), pool: poolKeyOf(routing[idx]) }), 'success');
    }
}

// Provider/model of an entry changed on the LLMs page (onRoutingModelChanged()
// in settings.js): the entry may have joined another model's pool.
function rtPoolMembershipChanged(path) {
    const m = /^llm_routing\[(\d+)\]\./.exec(path || '');
    if (!m) return;
    const routing = rtRouting();
    const idx = parseInt(m[1], 10);
    touchPath('llm_routing');
    const adopted = adoptPoolLanes(routing, idx);
    rtRefreshPools();
    if (adopted) {
        toast(rtFmt(RT_TEXT.poolAdopted, { pool: poolKeyOf(routing[idx]), n: routing[idx].max_concurrent,
            names: poolSiblings(routing, idx).map(rtEntryName).join(', ') }), 'success');
    }
}

// The inline confirmation: which tasks would be left without any LLM.
function rtDeleteConfirmBox(item, idx) {
    const losing = entriesLosingLastAssignment(rtRouting(), idx);
    let html = '<div class="rt-confirm">';
    html += '<div style="font-size:12px; color:#c9d1d9;">'
         + esc(rtFmt(RT_TEXT.deleteAsk, { name: rtEntryLabel(item, idx) })) + '</div>';
    html += losing.length
        ? '<div class="rt-warn" style="font-size:12px; margin-top:2px;">'
            + esc(rtFmt(RT_TEXT.deleteLosing, { tasks: losing.map(rtTaskLabel).join(', ') })) + '</div>'
        : '<div class="rt-muted" style="font-size:12px; margin-top:2px;">' + esc(RT_TEXT.deleteNoLoss) + '</div>';
    html += '<div style="display:flex; gap:6px; margin-top:6px;">';
    html += '<button class="btn btn-sm btn-danger" onclick="rtDeleteEntryConfirm(' + idx + ')">'
         + esc(RT_TEXT.deleteConfirm) + '</button>';
    html += '<button class="btn btn-sm" onclick="rtDeleteEntryCancel()">' + esc(RT_TEXT.cancel) + '</button>';
    html += '</div></div>';
    return html;
}

// Catalog label of a task id (the raw id while the catalog is not loaded).
function rtTaskLabel(taskId) {
    const cat = LLM_CATALOG_CACHE || EMPTY_LLM_CATALOG;
    const t = (cat.tasks || []).find(x => x && x.id === taskId);
    return (t && t.label) || taskId;
}

// The three handlers return the render promise so a caller can await the
// finished page (the inline onclick ignores it).
function rtDeleteEntryAsk(idx) {
    RT_DELETE_ASK = idx;
    return renderLlmRoutingPage('llms');
}

function rtDeleteEntryCancel() {
    RT_DELETE_ASK = null;
    return renderLlmRoutingPage('llms');
}

async function rtDeleteEntryConfirm(idx) {
    const routing = rtRouting();
    const entry = routing[idx];
    RT_DELETE_ASK = null;
    if (!entry) { await renderLlmRoutingPage('llms'); return; }
    const tasks = (entry.tasks || []).map(t => t && t.task).filter(Boolean);
    touchPath('llm_routing');
    routing.splice(idx, 1);
    remapRoutingJsonDrafts(idx, true);
    // The removed entry left holes in its tasks' chains — close them.
    for (const tid of tasks) renumberTask(routing, tid);
    // Every remembered accordion path above the removed index now points at
    // the wrong entry, so the open state of this array is dropped entirely.
    for (const key of Array.from(OPEN_ITEMS)) {
        if (key.indexOf('llm_routing[') === 0) OPEN_ITEMS.delete(key);
    }
    await renderLlmRoutingPage('llms');
    toast(RT_TEXT.saveHint, 'success');
}

// Read-only render of an entry's `tasks` field (schema type task_order_list),
// called from renderFields() in settings.js. Editing happens on the Tasks page.
function renderTaskChips(items, path, f) {
    const cat = LLM_CATALOG_CACHE || EMPTY_LLM_CATALOG;
    const labels = {};
    for (const t of (cat.tasks || [])) if (t && t.id) labels[t.id] = t.label || t.id;
    // Without a loaded catalog nothing is "unknown" — the ids are simply
    // unlabelled, and painting them all red would be a lie.
    const loaded = Object.keys(labels).length > 0;
    const rows = (items || []).filter(it => it && it.task).slice()
        .sort((a, b) => (Number(a.order) || 999) - (Number(b.order) || 999));

    let html = '<div class="field"><label>' + esc((f && f.label) || RT_TEXT.tasksLabel) + '</label>';
    html += '<div class="input-wrap">';
    if (!rows.length) {
        html += '<span class="rt-muted" style="font-size:11px;">' + esc(RT_TEXT.noTaskAssigned) + '</span>';
    }
    for (const it of rows) {
        const id = String(it.task);
        const unknown = loaded && labels[id] === undefined;
        html += '<span class="rt-taskchip' + (unknown ? ' rt-err' : '') + '"'
             + (unknown ? ' title="' + esc(RT_TEXT.unknownTask) + '"' : '') + '>'
             + esc(labels[id] || id) + ' · ' + esc(it.order === undefined || it.order === null ? '?' : it.order)
             + '</span>';
    }
    html += '<div class="desc">' + esc(RT_TEXT.assignOnTasksPage) + '</div>';
    html += '</div></div>';
    return html;
}

// ── Overview page ──────────────────────────────────────────────────────
// Read-only mirror of GET /admin/settings/llm-routing/effective: what the
// SAVED config resolves to right now, including provider availability and
// model cooldowns. Always fetched fresh — the whole point is live state.
async function renderLlmRoutingOverviewPage(content) {
    let html = '<div class="section active">';
    html += '<h1 class="section-title">📋 ' + esc(RT_TEXT.title) + ' › ' + esc(RT_TEXT.pageOverview) + '</h1>';
    html += '<div class="desc" style="margin-bottom:8px;">' + esc(RT_TEXT.ovBanner) + '</div>';
    html += '<div style="margin-bottom:12px;">';
    html += '<button class="btn btn-sm" onclick="rtOverviewRefresh()">' + esc(RT_TEXT.refresh) + '</button>';
    html += '</div>';
    html += '<div id="rt-ov-body" class="desc">' + esc(RT_TEXT.loading) + '</div>';
    html += '</div>';
    content.innerHTML = html;

    let data = null, what = '';
    try {
        const r = await fetch('/admin/settings/llm-routing/effective',
            { credentials: 'same-origin', cache: 'no-store' });
        if (!r.ok) what = 'HTTP ' + r.status;
        else data = await r.json();
    } catch (e) {
        what = e.message || String(e);
    }
    const body = document.getElementById('rt-ov-body');
    if (!body) return;   // the user navigated away while the fetch was running
    if (what) {
        body.className = 'rt-err';
        body.textContent = rtFmt(RT_TEXT.ovError, { what: what });
        return;
    }
    body.className = '';
    body.innerHTML = rtOverviewBody(data || {});
}

function rtOverviewRefresh() {
    renderLlmRoutingPage('overview');
}

// Sections A (providers), B (entries + their tasks), C (tasks per category).
function rtOverviewBody(data) {
    let html = '';

    // A — providers as the server sees them.
    html += '<div class="subsection-title" style="margin-top:4px;">' + esc(RT_TEXT.ovProviders) + '</div>';
    const provs = data.providers || [];
    if (!provs.length) {
        html += '<div class="desc rt-muted">' + esc(RT_TEXT.ovNoProviders) + '</div>';
    } else {
        html += '<table class="rt-ov-table"><tr><th>' + esc(RT_TEXT.colProvider) + '</th><th>'
             + esc(RT_TEXT.colType) + '</th><th>' + esc(RT_TEXT.colEnabled) + '</th><th>'
             + esc(RT_TEXT.colAvailable) + '</th></tr>';
        for (const p of provs) {
            html += '<tr><td>' + esc(p.name) + '</td><td class="rt-muted">' + esc(p.type || '') + '</td>';
            html += '<td class="' + (p.enabled ? 'rt-ok' : 'rt-muted') + '">' + (p.enabled ? '✓' : '✕') + '</td>';
            html += '<td class="' + (p.available ? 'rt-ok' : 'rt-warn') + '">' + (p.available ? '✓' : '✕') + '</td></tr>';
        }
        html += '</table>';
    }

    // B — one row per configured LLM entry with its task assignments.
    html += '<div class="subsection-title" style="margin-top:16px;">' + esc(RT_TEXT.ovEntries) + '</div>';
    const entries = data.entries || [];
    if (!entries.length) {
        html += '<div class="desc rt-muted">' + esc(RT_TEXT.ovNoEntries) + '</div>';
    }
    for (const e of entries) {
        const name = e.name || rtEntryLabel({ name: e.name, model: e.model, provider: e.provider }, e.index);
        html += '<div class="rt-chain-row' + (e.enabled === false || e.provider_enabled === false ? ' off' : '') + '">';
        html += '<span class="rt-muted" style="min-width:20px;">' + ((Number(e.index) || 0) + 1) + '.</span>';
        html += '<span>' + esc(name) + '</span>';
        html += '<span class="rt-muted">' + esc(e.provider || '?') + ' / ' + esc(e.model || '?') + '</span>';
        if (e.lanes) {
            // Same provider+model = one lane pool; name who shares it.
            const mates = entries.filter(o => o !== e && o.enabled !== false && e.enabled !== false
                && o.provider === e.provider && o.model === e.model)
                .map(o => o.name || o.model || ('#' + ((Number(o.index) || 0) + 1)));
            html += '<span class="rt-muted">' + esc(rtLanesText(e.lanes))
                 + (mates.length ? ' · ' + esc(rtFmt(RT_TEXT.ovLanesShared, { names: mates.join(', ') })) : '')
                 + '</span>';
        }
        if (!e.provider_exists) {
            html += '<span class="rt-err" style="text-decoration:none;">' + esc(RT_TEXT.ovProviderMissing) + '</span>';
        } else if (e.provider_enabled === false) {
            html += '<span class="rt-warn" style="text-decoration:none;">' + esc(RT_TEXT.ovProviderOff) + '</span>';
        } else if (!e.provider_available) {
            html += '<span class="rt-warn" style="text-decoration:none;">' + esc(RT_TEXT.ovUnavailable) + '</span>';
        }
        if (e.model_cooldown_s !== null && e.model_cooldown_s !== undefined) {
            html += '<span class="rt-warn" style="text-decoration:none;">'
                 + esc(rtFmt(RT_TEXT.ovCooldown, { n: e.model_cooldown_s })) + '</span>';
        }
        const tasks = e.tasks || [];
        if (!tasks.length) html += '<span class="rt-muted">' + esc(RT_TEXT.ovNoTasks) + '</span>';
        for (const t of tasks) {
            html += '<span class="rt-taskchip">' + esc(t.task) + '@' + esc(t.order) + '</span>';
        }
        html += '</div>';
    }

    // C — per task: what would be picked right now, why, and the chain.
    html += '<div class="subsection-title" style="margin-top:16px;">' + esc(RT_TEXT.ovTasks) + '</div>';
    const tasks = (data.tasks || []).slice();
    tasks.sort((a, b) => {
        const ao = _CAT_ORDER[a.category] ?? 99, bo = _CAT_ORDER[b.category] ?? 99;
        if (ao !== bo) return ao - bo;
        return (a.label || '').localeCompare(b.label || '');
    });
    let lastCat = null;
    for (const t of tasks) {
        if (t.category !== lastCat) {
            lastCat = t.category;
            const cc = _CAT_COLORS[t.category] || _CAT_COLORS[''];
            html += '<div style="margin:12px 0 4px 0; padding:4px 10px; display:inline-block; background:' + cc.bg
                 + '; color:' + cc.fg + '; border-left:3px solid ' + cc.fg + '; border-radius:3px; font-size:11px; '
                 + 'font-weight:600; letter-spacing:0.3px; text-transform:uppercase;">'
                 + esc(t.category_label || RT_TEXT.otherCategory) + '</div>';
        }
        html += '<div class="rt-card" style="margin-bottom:4px;">';
        html += '<div style="font-size:12px; color:#58a6ff; font-weight:600;">' + esc(t.label)
             + ' <span class="rt-muted" style="font-weight:400;">— ' + esc(t.task) + '</span></div>';
        // A fallback borrows its parent's chain; its own card just names the
        // parent. The parent's card shows that chain and its selected row.
        const chain = t.via === 'fallback' ? [] : (t.chain || []);
        if (!chain.some(row => t.resolved && row.index === t.resolved.index)) html += '<div class="rt-chain-row">' + rtOverviewStatus(t) + '</div>';
        for (const row of chain) html += rtOverviewChainRow(row, t.resolved);
        html += '</div>';
    }
    return html;
}

function rtOverviewChainRow(row, resolved) {
    const picked = !!resolved && row.index === resolved.index;
    // Rows after the selected one have not been tried yet.
    const skipped = row.skipped && (!resolved || (row.order < resolved.order || (row.order === resolved.order && row.index < resolved.index)));
    return '<div class="rt-chain-row' + (picked ? ' rt-ok' : skipped ? ' rt-muted' : '') + '"' + (skipped ? ' style="opacity:0.55"' : '') + '>'
        + esc(row.order) + '. ' + esc(row.provider || '?') + ' / ' + esc(row.model || '?') + rtCensorIcon(row.uncensored)
        + (picked ? ' ← now' : skipped ? ' (' + esc(row.skipped) + ')' : '') + '</div>';
}

// The one line that says what this task runs on. Colours per `via`:
// direct green, fallback blue, gated_off/disabled grey, none amber.
function rtOverviewStatus(t) {
    const res = t.resolved || null;
    const model = res ? (esc(res.provider || '?') + ' / ' + esc(res.model || '?')) : '';
    if (t.via === 'direct') {
        // pose_embedding on the built-in model resolves to no LLM at all —
        // the reason line IS the answer there.
        return '<span class="rt-ok">' + (res ? model : esc(t.reason)) + '</span>';
    }
    if (t.via === 'fallback') {
        return '<span style="color:#58a6ff;">via ' + esc((res && res.via_task) || t.fallback || '?') + ': ' + model + '</span>';
    }
    if (t.via === 'gated_off') return '<span class="rt-muted">' + esc(RT_TEXT.ovGatedOff) + '</span>';
    if (t.via === 'disabled') return '<span class="rt-muted">' + esc(RT_TEXT.ovDisabled) + '</span>';
    return '<span class="rt-warn">' + esc(RT_TEXT.ovNone)
         + (t.reason ? ' — ' + esc(t.reason) : '') + '</span>';
}

function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
