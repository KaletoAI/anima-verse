
let allModels = [];
let unmatchedEntries = [];
let defaultToolInstruction = '';
let suitEntries = [];
let suitGroupTasks = {};
let sortField = '';
let sortDir = 0; // 0=none, 1=asc, -1=desc

function insertDefault(btn) {
    const td = btn.closest('td');
    const ta = td ? td.querySelector('.instruction-textarea') : null;
    if (ta && defaultToolInstruction) {
        ta.value = defaultToolInstruction;
        ta.dispatchEvent(new Event('input'));
    }
}

async function loadData() {
    const resp = await fetch('/admin/models/data');
    const data = await resp.json();
    allModels = data.models || [];
    unmatchedEntries = data.unmatched_entries || [];
    defaultToolInstruction = data.default_tool_instruction || '';
    suitEntries = data.routing_entries || [];
    suitGroupTasks = data.suitability_group_tasks || {};
    capDrafts.forEach((record, pattern) => {
        if (capEntries(pattern).length) record.load(pattern, capStored(pattern));
        else dropCapDraft(pattern);
    });
    suitRenderEntries();

    // Populate the provider filter.
    const providers = [...new Set(allModels.map(m => m.provider))].sort();
    const provSel = document.getElementById('filterProvider');
    provSel.innerHTML = '<option value="">All providers</option>';
    providers.forEach(p => { provSel.add(new Option(p, p)); });

    renderAll();
}

function filterTable() {
    renderAll();
}

// ── Tabs: "Tools & Helpers" | "Roleplay" — the queue above them is shared ──
function modelsTab(name, remember = true) {
    const tab = name === 'rp' ? 'rp' : 'tools';
    [['tools', 'tabTools', 'tabBtnTools'], ['rp', 'tabRp', 'tabBtnRp']].forEach(([key, panel, button]) => {
        document.getElementById(panel).hidden = key !== tab;
        document.getElementById(button).setAttribute('aria-selected', String(key === tab));
    });
    if (!remember) return;
    try { localStorage.setItem('models-tab', tab); } catch (e) { /* Storage may be unavailable. */ }
    if (location.hash !== '#' + (tab === 'rp' ? 'roleplay' : 'tools')) history.replaceState(null, '', '#' + (tab === 'rp' ? 'roleplay' : 'tools'));
}
function modelsTabInit() {
    let saved = null;
    try { saved = localStorage.getItem('models-tab'); } catch (e) { /* Storage may be unavailable. */ }
    const hash = location.hash.replace('#', '');
    modelsTab(hash === 'roleplay' ? 'rp' : hash === 'tools' ? 'tools' : saved || 'tools', false);
}

function sortBy(field) {
    if (sortField === field) {
        // Same column: ascending -> descending -> unsorted.
        if (sortDir === 1) sortDir = -1;
        else if (sortDir === -1) { sortDir = 0; sortField = ''; }
        else sortDir = 1;
    } else {
        sortField = field;
        sortDir = 1;
    }
    updateSortArrows();
    renderAll();
}

function updateSortArrows() {
    document.querySelectorAll('.sort-arrow').forEach(el => el.textContent = '');
    if (sortField && sortDir !== 0) {
        const arrow = document.getElementById('arrow-' + sortField);
        if (arrow) arrow.textContent = sortDir === 1 ? ' ▲' : ' ▼';
    }
}

function getSortValue(m, field) {
    if (field === 'tool_calling' || field === 'vision' || field === 'uncensored') {
        const v = (m.capabilities || {})[field];
        if (v === true) return 2;
        if (v === false) return 1;
        return 0; // null/unknown
    }
    if (field === 'tested_score') {
        const s = (m.capabilities || {}).tested_score || '';
        const parts = s.split('/');
        return parts.length === 2 ? parseInt(parts[0]) || 0 : -1;
    }
    if (field === 'speed') {
        // Untested models sort after every measured one.
        const t = ((m.capabilities || {}).tested_suitability || {}).projected_turn_s;
        return t == null ? Number.MAX_VALUE : Number(t);
    }
    if (field === 'notes_de') return ((m.capabilities || {}).notes_de || '').toLowerCase();
    if (field === 'size_gb') return m.size_gb || 0;
    return (m[field] || '').toLowerCase();
}

function renderAll() {
    const search = document.getElementById('searchInput').value.toLowerCase();
    const provFilter = document.getElementById('filterProvider').value;
    const statusFilter = document.getElementById('filterStatus').value;

    // Filter the models. Default: only the ones we actually know something
    // about — a suitability test or a capability somebody filled in. Without
    // this the table lists every model every provider offers. A row with
    // unsaved changes stays in view whatever the filter says.
    const wanted = m => (!search || m.name.toLowerCase().includes(search) || m.provider.toLowerCase().includes(search))
        && (!provFilter || m.provider === provFilter)
        && (statusFilter !== 'results' || m.has_result)
        && (statusFilter !== 'unknown' || !m.has_result);
    const filtered = allModels.filter(m => wanted(m) || capDrafts.get(m.name)?.dirty);

    // Sort models
    if (sortField && sortDir !== 0) {
        filtered.sort((a, b) => {
            const va = getSortValue(a, sortField);
            const vb = getSortValue(b, sortField);
            let cmp = 0;
            if (typeof va === 'number' && typeof vb === 'number') cmp = va - vb;
            else if (typeof va === 'string' && typeof vb === 'string') cmp = va.localeCompare(vb);
            else cmp = String(va).localeCompare(String(vb));
            return cmp * sortDir;
        });
    }

    renderModels(filtered);
    renderUnmatched(unmatchedEntries);
    // The rows are new: the open drafts go back into theirs, the finished ones are over.
    capDrafts.forEach((record, pattern) => {
        if (!record.dirty && !record.saving) { dropCapDraft(pattern); return; }
        placeCapBar(record, document.querySelector(`.cap-bar[data-model="${CSS.escape(pattern)}"]`));
        paintCaps(record);
    });
    // The Roleplay tab lists the same models (models-rp.js, loaded after this file).
    if (typeof rpRenderTable === 'function') rpRenderTable(search, provFilter);
    const withResult = allModels.filter(m => m.has_result).length;
    document.getElementById('countLabel').textContent =
        filtered.length + ' / ' + allModels.length + ' models · ' + withResult + ' with result';
}

function refusalBadge(entry) {
    if (!entry || !(entry.count > 0)) return '';
    const tooltip = (entry.recent || []).slice(0, 3).map(r =>
        String(r.ts || '').slice(11, 16) + ' ' + r.task + ' — ' + r.excerpt).join('\n');
    return ' <span class="badge-provider" title="' + esc(tooltip) + '">'
        + esc(entry.count) + ' refusals / 48h</span>';
}

function renderModels(models) {
    const body = document.getElementById('modelsBody');
    body.innerHTML = '';
    models.forEach(m => {
        const row = document.createElement('tr');
        row.className = m.has_result ? 'row-documented' : 'row-unknown';
        const caps = m.capabilities || {};
        const sizeStr = [m.size_gb ? m.size_gb + ' GB' : '', m.parameter_size, m.quantization]
            .filter(Boolean).map(esc).join(' · ');
        const reported = m.reported || {};
        const hasInstr = caps.tool_instruction ? ' has-instruction' : '';
        const instrId = 'instr-' + cssId(m.name);

        row.innerHTML = `
            <td><span class="badge-provider">${esc(m.provider)}</span>${m.listed === false ? ' <span class="info-text" title="The provider is disabled or not reachable right now; this row comes from the saved test result.">not loaded</span>' : ''}</td>
            <td><strong>${esc(m.name)}</strong></td>
            <td><span class="badge-size">${sizeStr}</span></td>
            <td>${capToggle(m.name, 'tool_calling', caps.tool_calling, reported.tool_calling, m.provider)}</td>
            <td>${capToggle(m.name, 'vision', caps.vision, reported.vision, m.provider)}</td>
            <td>${capToggle(m.name, 'uncensored', caps.uncensored, '', m.provider)}${refusalBadge(m.refusals_48h)}</td>
            <td>${testBadge(caps, m.name)}</td>
            <td>${speedCell(caps)}</td>
            <td><input class="notes-input" data-model="${esc(m.name)}" value="${esc(caps.notes_de || '')}"
                oninput="editCap(this, {notes_de: this.value})" /><div class="cap-bar" data-model="${esc(m.name)}"></div></td>
            <td>
                <button class="btn-instr${hasInstr}" data-model="${esc(m.name)}" title="Tool Instruction" onclick="toggleInstruction('${instrId}')">&#9881;</button>
            </td>
        `;
        body.appendChild(row);

        // Collapsible detail row for tool_instruction
        const detailRow = document.createElement('tr');
        detailRow.className = 'instruction-row';
        detailRow.id = instrId;
        detailRow.innerHTML = `
            <td colspan="10">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                    <label style="font-size:11px;color:#8b949e;">Tool Instruction (empty = default):</label>
                    <button class="btn-insert-default" onclick="insertDefault(this)" title="Insert default text">Insert default</button>
                </div>
                <textarea class="instruction-textarea" data-model="${esc(m.name)}"
                    oninput="editCap(this, {tool_instruction: this.value})"
                    placeholder="Custom tool instruction for this model...">${esc(caps.tool_instruction || '')}</textarea>
            </td>
        `;
        body.appendChild(detailRow);
    });
}

function toggleInstruction(instrId) {
    const row = document.getElementById(instrId);
    if (row) row.classList.toggle('open');
}

function renderUnmatched(entries) {
    const show = entries.length > 0;
    document.getElementById('unmatchedHeader').style.display = show ? '' : 'none';
    document.getElementById('unmatchedInfo').style.display = show ? '' : 'none';
    document.getElementById('unmatchedTable').style.display = show ? '' : 'none';

    const body = document.getElementById('unmatchedBody');
    body.innerHTML = '';
    entries.forEach(e => {
        const caps = e.capabilities || {};
        const hasInstr = caps.tool_instruction ? ' has-instruction' : '';
        const instrId = 'instr-' + cssId(e.pattern);
        const row = document.createElement('tr');
        row.innerHTML = `
            <td><strong>${esc(e.pattern)}</strong></td>
            <td>${capToggle(e.pattern, 'tool_calling', caps.tool_calling)}</td>
            <td>${capToggle(e.pattern, 'vision', caps.vision)}</td>
            <td>${capToggle(e.pattern, 'uncensored', caps.uncensored)}${refusalBadge(e.refusals_48h)}</td>
            <td><input class="notes-input" data-model="${esc(e.pattern)}" value="${esc(caps.notes_de || '')}"
                oninput="editCap(this, {notes_de: this.value})" /><div class="cap-bar" data-model="${esc(e.pattern)}"></div></td>
            <td>
                <button class="btn-instr${hasInstr}" data-model="${esc(e.pattern)}" title="Tool Instruction" onclick="toggleInstruction('${instrId}')">&#9881;</button>
                <button class="btn btn-danger" style="font-size:11px;padding:2px 8px;margin-left:4px;" title="Delete pattern" onclick="armDeletePattern(this, '${escJs(e.pattern)}')">X</button>
            </td>
        `;
        body.appendChild(row);

        const detailRow = document.createElement('tr');
        detailRow.className = 'instruction-row';
        detailRow.id = instrId;
        detailRow.innerHTML = `
            <td colspan="6">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                    <label style="font-size:11px;color:#8b949e;">Tool Instruction (empty = default):</label>
                    <button class="btn-insert-default" onclick="insertDefault(this)" title="Insert default text">Insert default</button>
                </div>
                <textarea class="instruction-textarea" data-model="${esc(e.pattern)}"
                    oninput="editCap(this, {tool_instruction: this.value})"
                    placeholder="Custom tool instruction for this model...">${esc(caps.tool_instruction || '')}</textarea>
            </td>
        `;
        body.appendChild(detailRow);
    });
}

function suitCutoffStats(result) {
    const checks = result.checks || [];
    const count = check => check.truncated_runs ?? (check.run_checks || []).filter(r => r.truncated).length;
    return {
        total: result.total_runs ?? checks.reduce((n, c) => n + (c.run_checks || c.runs || []).length, 0),
        cut: result.truncated_runs ?? checks.reduce((n, c) => n + count(c), 0),
        failed: result.failed_by_truncation ?? checks.filter(c => {
            const failing = (c.run_checks || []).filter(r => r.ok === false);
            return c.ok === false && failing.length && failing.every(r => r.truncated);
        }).map(c => c.id),
    };
}
function suitThinkingLeaks(result) {
    return result.thinking_leak_runs ?? ((result.settings || {}).thinking === false ? (result.thinking_runs || 0) : 0);
}
function suitThinkingText(result) {
    return suitThinkingLeaks(result) > 0
        ? 'The model produced reasoning although thinking was off (median '
            + (result.reasoning_tokens_median ?? 'unknown') + ' reasoning tokens).' : '';
}
function suitWarning(result, settings) {
    const stats = suitCutoffStats(result);
    if (!stats.cut) return '';
    // Name the limit the cut-off requests were SENT with (recorded per run);
    // "Thinking up to" caps only the thinking of the escalation stages.
    const sent = (result.truncated_limits || []).length ? result.truncated_limits.join(' / ') : null;
    const budgets = Object.values((settings || {}).thinking_max || {}).filter(v => v > 0);
    return '<div class="suit-warn">⚠ ' + stats.cut + ' of ' + stats.total
        + ' answers were cut off at the token limit (' + (sent ? 'sent with max_tokens ' + esc(sent)
            : 'Max tokens ' + esc((settings || {}).max_tokens ?? 'unknown')) + ').'
        + (budgets.length ? '<div>Max tokens limits every answer; "Thinking up to" ' + esc(Math.max(...budgets))
            + ' caps only the thinking of the escalation stages, not the answer.</div>' : '')
        + '<div>Failed only because of this: ' + esc(stats.failed.join(', ') || 'none')
        + '</div>' + (suitThinkingText(result) ? '<div>' + esc(suitThinkingText(result)) + '</div>' : '') + '</div>';
}
function suitDiagnosticBadges(result) {
    const stats = suitCutoffStats(result);
    const tooltip = stats.cut + ' of ' + stats.total + ' answers hit the token limit (finish_reason=length). Cases that failed only because of this: '
        + stats.failed.length + '. Usually thinking that was not switched off or a too small Max tokens - the score then says little about the model.';
    return (stats.cut ? ' <span class="test-badge amber" title="' + esc(tooltip) + '">✂ ' + stats.cut + '/' + stats.total + ' cut off</span>' : '')
        + (suitThinkingText(result) ? ' <span class="test-badge amber" title="' + esc(suitThinkingText(result)) + '">🧠 thinks (' + suitThinkingLeaks(result) + ' runs)</span>' : '');
}

function testBadge(caps) {
    const result = caps.tested_suitability;
    if (!suitCurrent(result)) return '<span class="test-badge none">-</span>';
    const verdict = caps.tested_verdict || result.verdict || '';
    const vision = result.vision || {};
    const speed = result.speed || {};
    const visionText = result.vision === 'not_supported' ? 'no image input' : vision.rate == null ? 'not tested' : Math.round(vision.rate * 100) + '%';
    const tooltip = 'Tools ' + (result.tool || '-') + ' · Helpers ' + (result.helper || '-')
        + ' · Vision ' + visionText + '\n'
        + ['tools', 'helpers', 'vision'].map(g => g + ' median ' + ((speed[g] || {}).median_latency_s ?? '-') + ' s, reasoning median ' + ((speed[g] || {}).reasoning_tokens_median ?? '-') + ' tokens').join(' · ')
        + '\n' + suitSettingsText(result.settings) + (result.settings ? '\n' + JSON.stringify(result.settings) : '') + '\n' + (caps.tested_date || '') + ' · ' + result.scorer_version + ' · click for details';
    const key = result.model || '';
    return '<span class="test-badge ' + (verdict === 'yes' ? 'ok' : 'fail') + '" style="cursor:pointer;"'
        + ' title="' + esc(tooltip) + '"'
        + (key ? ' role="button" tabindex="0" onclick="suitShowSaved(\'' + escJs(key) + '\')"' : '') + '>'
        + esc((caps.tested_score || result.score || '') + ' · ' + verdict) + '</span>' + suitDiagnosticBadges(result)
        + (key && result.thinking && !result.infra
            ? ' <button type="button" class="btn btn-apply" title="Apply the tested settings to LLM routing entries" onclick="suitApplyOpen(\'' + escJs(key) + '\')">Apply…</button>'
            : '');
}

// Speed of the last current test: projected seconds per thought turn, big,
// red when the verdict failed on speed; the median per group below it.
function speedCell(caps) {
    const result = caps.tested_suitability;
    if (!suitCurrent(result) || result.projected_turn_s == null) return '<span class="test-badge none">-</span>';
    const slow = result.speed_ok === false
        || (result.speed_ok == null && String(result.verdict || '').includes('speed'));
    const limit = result.max_turn_seconds == null ? '' : ' (limit ' + result.max_turn_seconds + ' s)';
    const speed = result.speed || {};
    const groups = ['tools', 'helpers', 'vision']
        .filter(g => (speed[g] || {}).median_latency_s != null)
        .map(g => g + ' ' + speed[g].median_latency_s + ' s');
    return '<span class="speed-turn ' + (slow ? 'slow' : 'fast') + '" title="Projected non-RP time per thought turn' + esc(limit) + '">'
        + esc(Number(result.projected_turn_s).toFixed(1)) + ' s/turn</span>'
        + (groups.length ? '<div class="speed-groups">' + esc(groups.join(' · ')) + '</div>' : '');
}

// Open a saved result (model table badge) in the test detail view.
function suitShowSaved(model) {
    suitSelectJob('saved:' + model);
    const target = document.getElementById('suitDetail');
    if (target) target.scrollIntoView({behavior: 'smooth', block: 'start'});
}

function suitCurrent(result) {
    const match = /^suitability-(\d+)$/.exec(result && result.scorer_version || '');
    return !!match && Number(match[1]) >= 5;
}

// reported = where an unstored value comes from ('provider' = its model
// list, 'test' = the last test answered images): shown dimmed with a
// tooltip; the first click takes it over as this page's own value.
function capToggle(modelName, field, value, reported = '', provider = '') {
    let cls, label;
    if (value === true) { cls = 'cap-yes'; label = 'Yes'; }
    else if (value === false) { cls = 'cap-no'; label = 'No'; }
    else { cls = 'cap-unknown'; label = '?'; }
    const source = reported ? ' cap-reported" title="' + (reported === 'test' ? 'From the last test' : 'Reported by the provider')
        + ' — click to set a value' : '';
    return `<span role="button" tabindex="0" class="cap-toggle ${cls}${source}" data-model="${esc(modelName)}" data-provider="${esc(provider)}" data-field="${field}" onclick="toggleCap(this)">${label}</span>`;
}

// ── Drafts: one per pattern, from its first edit until its row is painted clean again ──
// The switches, the notes and the instruction of a pattern are one record with one Save. The same model can stand
// in the table once per provider; every row of it shows the one draft.
const capDrafts = new Map();

function capEntries(pattern) {
    return [...allModels.filter(m => m.name === pattern), ...unmatchedEntries.filter(e => e.pattern === pattern)];
}

// The entry of one row: what a provider reports is its own.
function capRowEntry(el) {
    const entries = capEntries(el.getAttribute('data-model'));
    return entries.find(e => e.provider === el.getAttribute('data-provider')) || entries[0] || {};
}

// What is stored. A reported value is only shown, it is not stored: null.
function capStored(pattern) {
    const { capabilities: caps = {}, reported = {} } = capEntries(pattern)[0] || {};
    const flag = field => (reported[field] ? null : caps[field] ?? null);
    return { tool_calling: flag('tool_calling'), vision: flag('vision'), uncensored: flag('uncensored'),
        notes_de: caps.notes_de || '', tool_instruction: caps.tool_instruction || '' };
}

function dropCapDraft(pattern) {
    capDrafts.get(pattern).close();
    capDrafts.delete(pattern);
}

function editCap(el, patch) {
    const pattern = el.getAttribute('data-model');
    let record = capDrafts.get(pattern);
    if (!record) {
        record = window.AdminCore.recordDraft({
            id: pattern, stored: capStored(pattern), save: (changed, draft) => saveCaps(pattern, draft), onChange: paintCaps,
        });
        capDrafts.set(pattern, record);
    }
    const row = el.closest('tr');
    placeCapBar(record, (row.classList.contains('instruction-row') ? row.previousElementSibling : row).querySelector('.cap-bar'));
    record.set(patch);
}

function placeCapBar(record, place) {
    if (place && record.bar.parentElement !== place) place.appendChild(record.bar);
}

// The cycle is ? -> Yes -> No -> ?; it starts with the reported value where there is one, so that the first click
// sets exactly what is shown.
function toggleCap(el) {
    const pattern = el.getAttribute('data-model');
    const field = el.getAttribute('data-field');
    const { capabilities: caps = {}, reported = {} } = capRowEntry(el);
    const first = reported[field] ? caps[field] : true;
    const now = (capDrafts.get(pattern)?.draft || capStored(pattern))[field];
    editCap(el, { [field]: now === null ? first : now === first ? !first : null });
}

// Shows the draft in every row of its pattern; the field being typed in is left alone.
function paintCaps(record) {
    document.querySelectorAll('[data-model="' + CSS.escape(record.id) + '"]').forEach(el => {
        const field = el.getAttribute('data-field');
        if (el.classList.contains('cap-toggle')) {
            const { capabilities: caps = {}, reported = {}, provider = '' } = capRowEntry(el);
            const own = record.draft[field];
            const from = own === null && reported[field] || '';
            el.outerHTML = capToggle(record.id, field, from ? caps[field] : own, from, provider);
        } else if (el.classList.contains('btn-instr')) {
            el.classList.toggle('has-instruction', !!record.draft.tool_instruction);
        } else if (el !== document.activeElement && !el.classList.contains('cap-bar')) {
            const text = record.draft[el.classList.contains('notes-input') ? 'notes_de' : 'tool_instruction'];
            if (el.value !== text) el.value = text;
        }
    });
}

// The entry is stored as a whole: the server replaces all five fields.
async function saveCaps(pattern, draft) {
    const refused = await sendCapability('POST', { pattern, ...draft });
    if (refused) throw new Error(refused);
    capEntries(pattern).forEach(entry => {
        const reported = { ...entry.reported };
        const caps = { ...entry.capabilities, notes_de: draft.notes_de, tool_instruction: draft.tool_instruction };
        ['tool_calling', 'vision', 'uncensored'].forEach(field => {
            if (draft[field] === null && reported[field]) return; // still shown, still not stored
            caps[field] = draft[field];
            delete reported[field];
        });
        Object.assign(entry, { has_custom_entry: true, capabilities: caps, reported });
    });
}

// Sends one change of the capability store: '' = done, otherwise why not
// (the server's message, or that there was no answer).
async function sendCapability(method, body) {
    try {
        const resp = await fetch('/admin/models/capabilities', {
            method,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        if (resp.ok) return '';
        const said = (await resp.json().catch(() => ({}))).detail;
        const text = Array.isArray(said) ? said.map(d => d.msg || '').filter(Boolean).join('; ') : said;
        return text || 'HTTP ' + resp.status;
    } catch (error) {
        return error.message || 'no answer from the server';
    }
}

// One line above the page's content; '' takes it away. textContent only: the
// message names patterns, which are arbitrary text.
function showCapError(message) {
    let line = document.getElementById('capError');
    if (!line) {
        line = document.createElement('div');
        line.id = 'capError';
        line.setAttribute('role', 'alert');
        line.className = 'message-error';
        document.querySelector('.toolbar').after(line);
    }
    line.textContent = message;
    line.hidden = !message;
}

async function addPattern() {
    const input = document.getElementById('newPattern');
    const pattern = input.value.trim();
    if (!pattern) return;

    const refused = await sendCapability('POST', { pattern, tool_calling: null, vision: null, uncensored: null, notes_de: '' });
    showCapError(refused && pattern + ' was not added: ' + refused);
    if (refused) return;
    input.value = '';
    loadData();
}

// Inline confirmation instead of a browser confirm(): the X turns into
// "Delete <pattern>? [Delete] [Cancel]" inside the row it belongs to
// (CLAUDE.md, "Frontend"; scripts/smoke_no_native_dialogs.py).
// Built as DOM nodes with real listeners, not as an HTML string: the pattern
// is arbitrary user text and never has to cross an attribute grammar this way.
function armDeletePattern(btn, pattern) {
    const strip = document.createElement('span');
    const question = document.createElement('span');
    question.style.cssText = 'font-size:11px;color:#c9d1d9;margin-left:4px;';
    question.textContent = 'Delete ' + pattern + '?';
    const yes = _smallButton('Delete', 'btn btn-danger');
    yes.onclick = () => deletePattern(pattern);
    const no = _smallButton('Cancel', 'btn');
    no.onclick = () => cancelDeletePattern(no, pattern);
    strip.appendChild(question);
    strip.appendChild(yes);
    strip.appendChild(no);
    btn.replaceWith(strip);
}

// Puts the row's X button back, without refetching the whole table.
function cancelDeletePattern(btn, pattern) {
    const strip = btn.parentElement;
    const x = _smallButton('X', 'btn btn-danger');
    x.onclick = () => armDeletePattern(x, pattern);
    strip.replaceWith(x);
}

function _smallButton(label, cls) {
    const b = document.createElement('button');
    b.className = cls;
    b.style.cssText = 'font-size:11px;padding:2px 8px;margin-left:4px;';
    b.textContent = label;
    return b;
}

// Only reachable from the armed strip above, so the question has been answered.
async function deletePattern(pattern) {
    const refused = await sendCapability('DELETE', { pattern });
    showCapError(refused && pattern + ' was not deleted: ' + refused);
    if (refused) return;
    loadData();
}

function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
// A value that ends up INSIDE an inline onclick="fn('…')" crosses two
// grammars: escape it for the single-quoted JS literal first, then for the
// double-quoted HTML attribute. Same shape as rtJs() in settings-routing.js.
function escJs(s) {
    return esc(String(s == null ? '' : s).replace(/\\/g,'\\\\').replace(/'/g,"\\'"));
}
function cssId(s) {
    return String(s).replace(/[^a-zA-Z0-9_-]/g, '_');
}

// ── Tool/Helper Suitability Test (runs in the background) ──
let suitPollTimer = null;
let suitCur = { provider: '', model: '' };
let suitCombobox = null;
let suitJobsTimer = null;
let suitQueuePreference = null;

async function suitInit() {
    modelsTabInit();
    document.getElementById('suitModelPicker').innerHTML = ModelCombobox.render({id: 'suitModel'});
    suitCombobox = ModelCombobox.attach('suitModel', {loadModels: suitFetchModels, onChange: () => {}});
    try { suitQueuePreference = localStorage.getItem('suit-queue-open'); } catch (e) { /* Storage may be unavailable. */ }
    const queue = document.getElementById('suitQueueBox');
    if (suitQueuePreference !== null) queue.open = suitQueuePreference === 'true';
    queue.addEventListener('toggle', () => {
        // Programmatic default changes do not create a persistent preference.
        if (queue.open === suitQueueDefaultOpen && suitQueuePreference === null) return;
        suitQueuePreference = String(queue.open);
        try { localStorage.setItem('suit-queue-open', suitQueuePreference); } catch (e) { /* Storage may be unavailable. */ }
    });
    try {
        const r = await fetch('/admin/settings/providers-list');
        const d = await r.json();
        document.getElementById('suitProvider').innerHTML = '<option value="">Provider…</option>' +
            (d.providers || []).map(p => `<option value="${esc(p)}">${esc(p)}${(d.disabled || []).includes(p) ? ' (disabled in game)' : ''}</option>`).join('');
    } catch (e) { /* ignore */ }
    suitCasesInfo();
    suitJobsRefresh();  // starts its own polling loop
}

let suitDiscardArmed = false;
function suitInterruptedNotice(jobs) {
    const count = jobs.filter(j => j.status === 'interrupted').length;
    const notice = document.getElementById('suitInterruptedNotice');
    notice.hidden = count === 0;
    if (!count) { suitDiscardArmed = false; notice.innerHTML = ''; return; }
    notice.innerHTML = '<span>' + count + ' tests were interrupted by a server restart</span> '
        + '<button type="button" class="btn" onclick="event.preventDefault();event.stopPropagation();suitInterruptedAction(\'resume\')">Resume</button> '
        + (suitDiscardArmed
            ? '<span>Discard interrupted tests?</span> <button type="button" class="btn btn-danger" onclick="event.preventDefault();event.stopPropagation();suitInterruptedAction(\'discard-interrupted\')">Discard</button> '
                + '<button type="button" class="btn" onclick="event.preventDefault();event.stopPropagation();suitDiscardArmed=false;suitJobsRefresh()">Cancel</button>'
            : '<button type="button" class="btn" onclick="event.preventDefault();event.stopPropagation();suitDiscardArmed=true;suitJobsRefresh()">Discard</button>');
}
async function suitInterruptedAction(action) {
    const notice = document.getElementById('suitInterruptedNotice');
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/' + action, {method: 'POST'});
        if (!response.ok) throw new Error('HTTP ' + response.status);
        suitDiscardArmed = false;
        await suitJobsRefresh();
    } catch (error) {
        notice.textContent = 'Could not update interrupted tests: ' + error.message;
    }
}
let suitQueueDefaultOpen = false;
function suitQueueGroups(jobs, paused = []) {
    const groups = new Map();
    jobs.forEach(job => {
        const provider = job.provider || job.model.split('::')[0];
        if (!groups.has(provider)) groups.set(provider, []);
        groups.get(provider).push(job);
    });
    (paused || []).forEach(provider => {
        if (provider && !groups.has(provider)) groups.set(provider, []);
    });
    return groups;
}
function suitQueueSummary(jobs, paused = []) {
    const pausedSet = new Set(paused || []);
    const groups = suitQueueGroups(jobs, paused);
    if (!groups.size) return 'Queue empty';
    return Array.from(groups, ([provider, group]) => {
        const running = group.filter(j => j.status === 'running').length;
        const waiting = group.filter(j => j.status === 'queued').length;
        return provider + ': ' + ([pausedSet.has(provider) ? 'paused' : '', running ? running + ' running' : '', waiting ? waiting + ' waiting' : ''].filter(Boolean).join(', ') || 'idle');
    }).join(' · ');
}
function suitKindLabel(kind) {
    return {tools: 'Tools', rp: 'Roleplay', rp_judge: 'RP re-judge'}[kind] || kind;
}
function suitSettingsText(settings) {
    if (!settings) return 'Settings not recorded (older test)';
    const temps = settings.temperature || {};
    return 'Temperatures: tools ' + (temps.tools ?? '—') + ' / helpers ' + (temps.helpers ?? '—')
        + ' / vision ' + (temps.vision ?? '—') + ' · Max tokens: ' + (settings.max_tokens ?? '—')
        + ' · Thinking: ' + (settings.thinking_max ? ['tools', 'helpers', 'vision'].map(group => group + ' ' + (settings.thinking_max[group] ? 'thinking up to ' + settings.thinking_max[group] : 'off')).join(', ') : typeof settings.thinking === 'boolean' ? (settings.thinking ? 'on' : 'off')
            : ['tools', 'helpers', 'vision'].map(group => group + ' ' + (settings.thinking?.[group]
                ? 'on' + (settings.thinking_budget?.[group] != null ? ' (budget ' + settings.thinking_budget[group] + ')' : '')
                : 'off')).join(', '));
}
async function suitJobsRefresh() {
    if (suitJobsTimer) { clearTimeout(suitJobsTimer); suitJobsTimer = null; }
    if (document.hidden) {
        suitJobsTimer = setTimeout(suitJobsRefresh, 3000);
        return;
    }
    let jobs;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/jobs');
        if (!response.ok) throw new Error('HTTP ' + response.status);
        const data = await response.json();
        jobs = data.jobs || [];
        const paused = data.paused || [];
        const pausedSet = new Set(paused);
        document.getElementById('suitQueueSummary').textContent = suitQueueSummary(jobs, paused);
        suitInterruptedNotice(jobs);
        const queue = document.getElementById('suitQueueBox');
        suitQueueDefaultOpen = jobs.some(j => ['queued', 'running'].includes(j.status)) || paused.length > 0;
        if (suitQueuePreference === null) queue.open = suitQueueDefaultOpen;
        document.getElementById('suitQueue').innerHTML = Array.from(suitQueueGroups(jobs, paused), ([provider, group]) => {
            const isPaused = pausedSet.has(provider);
            return '<h3>' + esc(provider) + (isPaused ? ' · <span class="suit-outcome-warn">paused</span>' : '')
                + ' <button type="button" class="btn" onclick="suitPause(\'' + escJs(provider) + '\',' + !isPaused + ',this)">'
                + (isPaused ? 'Resume' : 'Pause') + '</button></h3>' + group.map(j => {
                const kind = j.kind || 'tools';
                const rp = kind !== 'tools' && typeof rpSettingsText === 'function';
                return '<div class="suit-job"><span class="kind-badge kind-' + esc(kind) + '">' + esc(suitKindLabel(kind)) + '</span> '
                + '<button type="button" class="btn" onclick="' + (rp ? 'rpSelectJob' : 'suitSelectJob') + '(\'' + escJs(j.job_id) + '\')">'
                + esc(j.model) + '</button> · ' + suitStatusLabel(j) + ' · ' + esc(j.done || 0) + '/' + esc(j.total || '?') + (j.phase ? ' · ' + esc(j.phase) : '')
                + (j.status === 'queued' ? ' · position ' + esc(j.position) : '')
                + (j.status === 'done' && j.score ? ' · score ' + esc(j.score) + (j.verdict ? ' (' + esc(j.verdict) + ')' : '') : '')
                + (j.finished_at ? ' · ended ' + esc(suitWhen(j.finished_at)) : '')
                + (j.outcome ? '<div class="suit-outcome suit-outcome-' + esc(suitOutcomeKind(j)) + '">' + esc(j.outcome) + '</div>' : '')
                + '<div class="info-text">' + esc(rp ? rpSettingsText(j.settings) : suitSettingsText(j.settings)) + '</div>'
                + (['queued', 'running', 'interrupted'].includes(j.status) ? '<button type="button" class="btn" onclick="suitCancel(\''
                    + escJs(j.job_id) + '\',this)">Cancel</button>' : '')
                + (['done', 'error', 'cancelled'].includes(j.status) ? '<button type="button" class="btn" onclick="suitDismiss(\''
                    + escJs(j.job_id) + '\',this)">Dismiss</button>' : '') + '</div>';
            }).join('');
        }).join('');
    } catch (error) {
        document.getElementById('suitQueueSummary').textContent = 'Could not load queue';
    }
    suitJobsTimer = setTimeout(suitJobsRefresh, 2000);
}

// An ended test stays in the queue with how it ended until it is dismissed.
function suitStatusLabel(job) {
    if (job.status === 'interrupted') return '<span class="suit-interrupted">Interrupted</span>';
    return esc({done: 'finished', error: 'failed', cancelled: 'cancelled'}[job.status] || job.status);
}
function suitOutcomeKind(job) {
    if (job.status === 'error') return 'bad';
    if (job.status === 'done') return job.saved ? 'good' : 'warn';
    return 'muted';
}
function suitWhen(iso) {
    const date = new Date(iso);
    return isNaN(date) ? iso : date.toLocaleString();
}
async function suitPause(provider, pause, button) {
    if (button) button.disabled = true;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/' + (pause ? 'pause' : 'unpause'), {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({provider}),
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
        await suitJobsRefresh();
    } catch (error) {
        document.getElementById('suitStatus').textContent = (pause ? 'Pause' : 'Resume') + ' failed: ' + error.message;
        if (button) button.disabled = false;
    }
}
async function suitDismiss(jobId, button) {
    button.disabled = true;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/dismiss', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({job_id: jobId}),
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
        suitJobsRefresh();
    } catch (error) {
        document.getElementById('suitStatus').textContent = 'Dismiss failed: ' + error.message;
        button.disabled = false;
    }
}

// Show a selected job in the detail view.
function suitSelectJob(jobId) {
    suitCur = { job_id: jobId };
    suitDeleteArmed = false;
    suitPoll();
}

async function suitCasesInfo() {
    const el = document.getElementById('suitCases');
    if (!el) return;
    try {
        const r = await fetch('/admin/settings/llm-suitability-cases');
        const i = await r.json();
        const groups = i.by_group || {};
        const parts = ['tools', 'helpers', 'vision'].filter(g => groups[g]).map(g => groups[g] + ' ' + g);
        el.textContent = (i.total || 0) + ' test cases' + (parts.length ? ': ' + parts.join(', ') : '');
    } catch (e) { el.textContent = 'Could not load test cases'; }
}
async function suitFetchModels() {
    const provider = document.getElementById('suitProvider').value;
    if (!provider) return [];
    const response = await fetch('/admin/settings/providers/' + encodeURIComponent(provider) + '/models');
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const data = await response.json();
    if (data.error && !(data.models || []).length) throw new Error(data.error);
    return data.models || [];
}
function suitLoadModels() {
    document.getElementById('suitModel').value = '';
    return suitCombobox.reload();
}
function suitRenderEntries() {
    const select = document.getElementById('suitPrefill');
    if (!select) return;
    const previous = select.value;
    select.innerHTML = '<option value="">Choose an entry…</option>' + suitEntries.map(e =>
        '<option value="' + esc(e.index) + '">' + esc(e.name + ' · ' + e.provider + '::' + e.model) + '</option>').join('');
    select.value = previous;
}
function suitPrefillTemperatures(chosen, entries, tasks, current) {
    const result = {...current};
    const serves = (entry, group) => (tasks[group] || []).some(task => (entry.tasks || []).some(assignment => assignment.task === task));
    ['tools', 'helpers', 'vision'].forEach(group => {
        const matching = entries.find(e => e.enabled !== false && e.provider === chosen.provider
            && e.model === chosen.model && serves(e, group));
        const source = matching || (serves(chosen, group) ? chosen : null);
        if (source && typeof source.temperature === 'number') result[group] = source.temperature;
    });
    return result;
}
function suitPrefill() {
    const chosen = suitEntries.find(e => String(e.index) === document.getElementById('suitPrefill').value);
    if (!chosen) return;
    const providerSelect = document.getElementById('suitProvider');
    providerSelect.value = chosen.provider;
    if (providerSelect.value !== chosen.provider) {
        document.getElementById('suitStatus').textContent =
            'Provider ' + chosen.provider + ' no longer exists — values copied, pick another provider.';
    }
    document.getElementById('suitModel').value = chosen.model;
    suitCombobox.reload();
    const ids = {tools: 'suitTempTools', helpers: 'suitTempHelpers', vision: 'suitTempVision'};
    const current = Object.fromEntries(Object.entries(ids).map(([group, id]) => [group, Number(document.getElementById(id).value)]));
    const temps = suitPrefillTemperatures(chosen, suitEntries, suitGroupTasks, current);
    Object.entries(ids).forEach(([group, id]) => { document.getElementById(id).value = temps[group]; });
    document.getElementById('suitPenalty').value = chosen.repetition_penalty ?? '';
    document.getElementById('suitMaxTokens').value = chosen.max_tokens ?? 900;
    document.getElementById('suitChatTemplate').value = chosen.chat_template || '';
    ['Tools', 'Helpers', 'Vision'].forEach(group => {
        document.getElementById('suitThinkingMax' + group).value = chosen.thinking === 'on' && chosen.thinking_budget > 0
            ? Math.min(3000, Math.ceil(chosen.thinking_budget / 300) * 300) : 0;
    });
    document.getElementById('suitExtraParams').value = JSON.stringify(chosen.extra_params || {}, null, 2);
    suitValidateExtraParams();
    // Selection is a one-time copy and is never sent with a test request.
    document.getElementById('suitPrefill').value = '';
}
function suitFinite(value) {
    if (typeof value === 'number') return Number.isFinite(value);
    if (Array.isArray(value)) return value.every(suitFinite);
    if (value && typeof value === 'object') return Object.values(value).every(suitFinite);
    return true;
}
function suitVeniceTemplate() {
    document.getElementById('suitExtraParams').value =
        JSON.stringify({venice_parameters: {disable_thinking: true}}, null, 2);
    suitValidateExtraParams();
}
function suitValidateExtraParams() {
    const input = document.getElementById('suitExtraParams');
    const error = document.getElementById('suitExtraError');
    try {
        const value = input.value.trim() ? JSON.parse(input.value) : {};
        if (!value || typeof value !== 'object' || Array.isArray(value))
            throw new Error('Enter a JSON object (not an array or scalar).');
        if (!suitFinite(value))
            throw new Error('Request parameters must contain only finite numbers.');
        error.textContent = '';
        return value;
    } catch (e) {
        error.textContent = e instanceof SyntaxError ? 'Invalid JSON: ' + e.message : e.message;
        return null;
    }
}
async function suitStart() {
    const provider = document.getElementById('suitProvider').value;
    const model = document.getElementById('suitModel').value;
    const status = document.getElementById('suitStatus');
    if (!model) { status.textContent = 'Please pick a model'; return; }
    const concurrency = Number(document.getElementById('suitConcurrency').value);
    if (!Number.isInteger(concurrency) || concurrency < 1) {
        status.textContent = 'Parallel requests must be a positive integer'; return;
    }
    const extraParams = suitValidateExtraParams();
    if (extraParams === null) { status.textContent = 'Fix extra params before starting.'; return; }
    const penalty = document.getElementById('suitPenalty').value;
    const settings = {
        temperature: {tools: Number(document.getElementById('suitTempTools').value),
            helpers: Number(document.getElementById('suitTempHelpers').value),
            vision: Number(document.getElementById('suitTempVision').value)},
        repetition_penalty: penalty === '' ? null : Number(penalty),
        max_tokens: Number(document.getElementById('suitMaxTokens').value),
        chat_template: document.getElementById('suitChatTemplate').value,
        thinking_max: Object.fromEntries(['Tools', 'Helpers', 'Vision'].map(group =>
            [group.toLowerCase(), Number(document.getElementById('suitThinkingMax' + group).value)])), extra_params: extraParams,
    };
    document.getElementById('suitStartBtn').disabled = true;
    status.textContent = 'Starting…';
    document.getElementById('suitProgress').innerHTML = '';
    suitCur = { provider, model };
    try {
        const r = await fetch('/admin/settings/llm-suitability-test/start', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({provider, model, settings, concurrency}),
        });
        if (!r.ok) {
            const data = await r.json().catch(() => ({}));
            throw new Error(typeof data.detail === 'string' ? data.detail : 'HTTP ' + r.status);
        }
        suitCur = await r.json();
        status.textContent = 'Test queued';
        suitPoll();
        suitJobsRefresh();
    } catch (e) {
        status.textContent = 'Error: ' + e.message;
        document.getElementById('suitStartBtn').disabled = false;
    }
}
async function suitCancel(jobId, button) {
    button.disabled = true;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/cancel', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({job_id: jobId}),
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
        document.getElementById('suitStatus').textContent = 'Cancellation requested';
        suitJobsRefresh();
    } catch (error) {
        document.getElementById('suitStatus').textContent = 'Cancel failed: ' + error.message;
        button.disabled = false;
    }
}

// "Delete result" of the stored tools-test result shown in the detail view,
// confirmed in place (two steps, like the roleplay report).
let suitDeleteArmed = false;
function suitDeleteControls(model, saved) {
    if (!model || !saved) return '';
    return '<div class="suit-delete">' + (suitDeleteArmed
        ? '<span>Delete the stored tools-test result of ' + esc(model) + '?</span> '
            + '<button type="button" class="btn btn-danger" onclick="suitDeleteResult(\'' + escJs(model) + '\',this)">Delete</button> '
            + '<button type="button" class="btn" onclick="suitDeleteArmed=false;suitPoll()">Cancel</button>'
        : '<button type="button" class="btn" onclick="suitDeleteArmed=true;suitPoll()">Delete result</button>') + '</div>';
}
async function suitDeleteResult(model, button) {
    button.disabled = true;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/delete', {
            method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({model})});
        if (!response.ok) throw new Error('HTTP ' + response.status);
        suitDeleteArmed = false;
        suitCur = { provider: '', model: '' };
        document.getElementById('suitDetail').hidden = true;
        document.getElementById('suitStatus').textContent = 'Deleted the tools-test result of ' + model;
        loadData();
    } catch (error) {
        document.getElementById('suitDetailStatus').insertAdjacentText('beforeend', ' · Could not delete: ' + error.message);
        button.disabled = false;
    }
}
async function suitDeleteOld(button) {
    button.disabled = true;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/delete-old', {method: 'POST'});
        if (!response.ok) throw new Error('HTTP ' + response.status);
        const result = await response.json();
        document.getElementById('suitStatus').textContent = 'Deleted old test results: ' + result.deleted;
        await loadData();
        suitJobsRefresh();
    } catch (error) {
        document.getElementById('suitStatus').textContent = 'Delete failed: ' + error.message;
    } finally { button.disabled = false; }
}

let suitApplyModel = '';
let suitApplyData = null;
function suitRecommendedText(recommended) {
    return recommended?.thinking ? 'thinking on · budget ' + recommended.thinking_budget : 'thinking off';
}
function suitThinkingSummary(summary) {
    const notices = {
        thinking_ineffective: 'thinking had no effect — the server may not enable it for this model',
        budget_unenforceable: 'the model keeps thinking after the budget; budgeted thinking falls back to off',
    };
    return Object.entries(summary.thinking || {}).map(([group, result]) => '<div>' + esc(group)
        + ': Off ' + esc(result.score_off) + (result.score_at_budget != null ? ' · at ' + esc(result.candidate_budget) + ' ' + esc(result.score_at_budget) : '')
        + ' → recommended: ' + esc(suitRecommendedText(result.recommended)) + '</div>'
        + (notices[result.stopped] ? '<div class="suit-warn">' + esc(notices[result.stopped]) + '</div>' : '')).join('')
        + (summary.vision === 'not_supported' ? '<div class="suit-warn">Vision: no image input</div>' : '');
}
function suitApplySetting(group) {
    const options = suitApplyData.options?.[group];
    return ['off', 'budget'].find(setting => options?.[setting] && document.getElementById('suitApplySetting' + group + setting)?.checked)
        || options?.recommended;
}
function suitApplyOptions(group, available) {
    const options = suitApplyData.options?.[group];
    if (!available || !options?.off) return '';
    return '<div class="suit-apply-options">' + ['off', 'budget'].filter(setting => options[setting]).map(setting => {
        const option = options[setting];
        const label = (setting === 'off' ? 'Without thinking' : 'Thinking budget ' + option.thinking_budget)
            + ' - ' + option.score + ' · ' + (option.median_latency_s == null ? 'unknown' : Number(option.median_latency_s).toFixed(1) + ' s')
            + (options.recommended === setting ? ' (recommended)' : '');
        return '<label><input type="radio" name="suitApplySetting' + esc(group) + '" id="suitApplySetting' + esc(group + setting)
            + '" value="' + esc(setting) + '"' + (options.recommended === setting ? ' checked' : '')
            + ' onchange="suitApplyTurnTime()"> ' + esc(label) + '</label>';
    }).join('') + '</div>';
}
function suitApplyTurnTime() {
    const options = suitApplyData?.options;
    if (!options) return;
    const timings = options.turn_tasks.map(task => {
        const group = task === 'thought' ? 'tools' : 'helpers';
        return options[group]?.[suitApplySetting(group)]?.task_medians?.[task];
    });
    const known = timings.every(value => typeof value === 'number' && Number.isFinite(value));
    const total = known ? timings.reduce((sum, value) => sum + value, 0) : null;
    const line = document.getElementById('suitApplyTurnTime');
    line.textContent = 'Projected time per thought turn: ' + (known ? total.toFixed(1) + ' s' : 'unknown - a task has no timing')
        + ' / maximum ' + options.max_turn_seconds + ' s';
    line.className = !known || total > options.max_turn_seconds ? 'suit-warn' : '';
}
document.addEventListener?.('keydown', event => {
    if (event.key === 'Escape' && !document.getElementById('suitApplyDialog').hidden) suitApplyClose();
});
function suitApplyClose() {
    document.getElementById('suitApplyDialog').hidden = true;
    suitApplyData = null;
}
async function suitApplyOpen(model = suitApplyModel) {
    suitApplyModel = model;
    const dialog = document.getElementById('suitApplyDialog');
    dialog.hidden = false;
    dialog.textContent = 'Loading settings…';
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/apply?model=' + encodeURIComponent(suitApplyModel));
        if (!response.ok) throw new Error(await response.text());
        suitApplyData = await response.json();
        dialog.innerHTML = '<h3>Apply to game — ' + esc(suitApplyData.model || model) + '</h3><p>Choose routing entries for the tested settings. New entries have no tasks; assign them on the Tasks page.</p>'
            + ['tools', 'helpers', 'vision'].map(group => {
                const result = suitApplyData.thinking?.[group];
                const available = !!result && result.score_off !== '0/0' && !(group === 'vision' && suitApplyData.vision === 'not_supported');
                const settings = suitApplyData.settings || {};
                return '<section><h4>' + esc(group[0].toUpperCase() + group.slice(1)) + '</h4><p>'
                    + esc(available ? suitRecommendedText(result.recommended) : 'No result') + '</p>' + suitApplyOptions(group, available) + '<pre>'
                    + esc(JSON.stringify({temperature: settings.temperature?.[group], max_tokens: settings.max_tokens,
                        repetition_penalty: settings.repetition_penalty, chat_template: settings.chat_template, extra_params: settings.extra_params}, null, 2))
                    + '</pre><label>Target<select id="suitApplyTarget' + group + '" onchange="suitApplyWarning(\'' + group + '\')">'
                    + '<option value="skip"' + (!available ? ' selected' : '') + '>Skip</option>'
                    + (available ? '<option value="new" selected>New entry</option>' + suitApplyData.entries.map(entry => '<option value="' + esc(entry.index) + '">'
                        + esc(entry.name + ' · ' + ((entry.groups || []).join(', ') || 'no tasks')) + '</option>').join('') : '')
                    + '</select></label><div class="suit-warn" id="suitApplyWarning' + group + '"></div></section>';
            }).join('') + '<p id="suitApplyTurnTime" role="status"></p><p id="suitApplyStatus" role="status"></p><button type="button" class="btn" onclick="suitApplySave(this)">Apply settings</button> '
            + '<button type="button" class="btn" onclick="suitApplyClose()">Cancel</button>';
        suitApplyTurnTime();
    } catch (error) {
        dialog.innerHTML = '<p>' + esc(error.message) + '</p><button type="button" class="btn" onclick="suitApplyClose()">Close</button>';
    }
}
function suitApplyWarning(group) {
    const selected = document.getElementById('suitApplyTarget' + group).value;
    const entry = suitApplyData.entries.find(item => String(item.index) === selected);
    document.getElementById('suitApplyWarning' + group).textContent = entry?.warnings?.[group] || '';
}
async function suitApplySave(button) {
    const status = document.getElementById('suitApplyStatus');
    const groups = Object.fromEntries(['tools', 'helpers', 'vision'].map(group => {
        const target = document.getElementById('suitApplyTarget' + group).value;
        const choice = ['skip', 'new'].includes(target) ? {target} : {target: 'entry', index: Number(target)};
        const setting = suitApplySetting(group);
        if (target !== 'skip' && setting) choice.setting = setting;
        return [group, choice];
    }));
    button.disabled = true;
    try {
        const response = await fetch('/admin/settings/llm-suitability-test/apply', {method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({model: suitApplyData.model, base_revision: suitApplyData.revision, groups})});
        if (response.status === 409) throw new Error('Settings changed meanwhile — reload');
        if (!response.ok) throw new Error(await response.text());
        const result = await response.json();
        suitApplyData.revision = result.revision;
        status.textContent = 'Applied to ' + result.entries.length + ' routing entries. Assign tasks on the Tasks page as needed.';
        loadData();
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
}

function suitRenderJob(job) {
    const status = document.getElementById('suitDetailStatus');
    document.getElementById('suitDetail').hidden = false;
    const settings = job.settings || (job.summary || {}).settings;
    document.getElementById('suitSettings').innerHTML = '<p>' + esc(suitSettingsText(settings)) + '</p>'
        + (settings ? '<pre>' + esc(JSON.stringify(settings, null, 2)) + '</pre>' : '');
    const prog = document.getElementById('suitProgress');
    // Starting another model is allowed while the current job waits or runs.
    document.getElementById('suitStartBtn').disabled = false;
    const summary = job.summary || {};
    let checks = summary.checks || job.checks || [];
    if (job.status === 'done') {
        if (!suitCurrent(summary)) {
            // Restored after a restart: only how it ended is kept.
            status.innerHTML = '<b>' + esc(job.model || '') + '</b> · Finished'
                + (job.outcome ? '<div class="suit-outcome suit-outcome-' + esc(suitOutcomeKind(job)) + '">' + esc(job.outcome) + '</div>' : '')
                + (job.saved ? '<div>The saved result opens from the model table.</div>' : '');
            prog.innerHTML = '';
            return;
        }
        const speed = summary.speed || {};
        const vision = summary.vision || {};
        const limit = job.max_turn_seconds == null ? 20 : job.max_turn_seconds;
        const number = value => value == null ? 'not tested' : String(value);
        // Whether the result was saved comes first: a cut-off warning below it
        // must not read as the reason a run is missing from the table.
        status.innerHTML = '<b>' + esc(job.model || summary.model || '') + '</b> · Finished'
            + (summary.saved === false || summary.infra ? '<div class="suit-outcome suit-outcome-warn">Not saved: '
                + esc(summary.not_saved_reason || 'a request failed at the provider; inspect the diagnostics below.') + '</div>' : '')
            + suitWarning({...summary, settings}, settings) + suitThinkingSummary(summary)
            + (summary.warmup_s != null ? '<div>Model load (warm-up request, not timed into speed): ' + esc(summary.warmup_s) + ' s'
                + (summary.warmup_error ? ' — failed: ' + esc(summary.warmup_error) : '') + '</div>' : '')
            + '<div>Tools: ' + esc(summary.tool || 'not tested')
            + ' · Helpers: ' + esc(summary.helper || 'not tested')
            + ' · Vision: ' + esc(summary.vision === 'not_supported' ? 'no image input' : vision.verdict === 'not_tested' || vision.rate == null ? 'not tested' : (vision.rate * 100).toFixed(1) + '%')
            + (summary.unbudgeted_runs > 0 ? ' (thought without budget in ' + esc(summary.unbudgeted_runs) + ' image requests: the server cannot continue a capped thought)' : '') + '</div>'
            + '<div>Concurrency: ' + esc(number(summary.concurrency))
            + (summary.live_play ? ' · measured under live play' : '') + '</div>'
            + '<div>' + ['tools', 'helpers', 'vision'].map(group => {
                const measured = speed[group] || {};
                return esc(group) + ': median ' + esc(number(measured.median_latency_s)) + ' s · '
                    + esc(number(measured.tok_s)) + ' tok/s · reasoning median ' + esc(number(measured.reasoning_tokens_median)) + ' tokens' + (measured.reasoning_tokens_estimated ? ' (includes estimates)' : '');
            }).join(' | ') + '</div>'
            + '<div>Projected non-RP time per thought turn: ' + esc(number(summary.projected_turn_s))
            + ' s / maximum ' + esc(limit) + ' s</div>'
            + '<div>Suitable as the single helper model: <b>' + esc(summary.verdict || 'not tested') + '</b></div>'
            + (summary.timed_out_runs ? '<div>' + esc(summary.timed_out_runs) + ' request(s) got no answer in time and failed their case.</div>' : '')
            + (summary.curated_only ? '<div>Curated cases only; no logged cases.</div>' : '')
            + suitDeleteControls(job.model || summary.model || '', job.result_saved);
        if (!summary.thinking) checks = checks.filter(check => check.ok === false);
        if (!checks.length) { prog.innerHTML = '<div>No failing cases.</div>'; return; }
    } else if (job.status === 'running') {
        status.textContent = 'Running ' + (job.model || '')
            + ' (' + (job.done || 0) + '/' + (job.total || '?') + (job.phase ? ' · ' + job.phase : '') + ')';
    } else if (job.status === 'queued') {
        status.textContent = 'Queued · position ' + job.position;
    } else if (job.status === 'error') {
        status.innerHTML = '<b>' + esc(job.model || '') + '</b> · Failed'
            + '<div class="suit-outcome suit-outcome-bad">' + esc(job.error || job.outcome || 'unknown error') + '</div>'
            + (checks.length ? '<div>Cases finished before the failure (not saved):</div>' : '');
    } else {
        status.textContent = job.status === 'cancelled' ? (job.outcome || 'Cancelled') : job.status;
    }
    prog.innerHTML = checks.map(check => {
        const prompt = check.prompt || {};
        const runs = check.runs || [];
        const cut = check.truncated_runs ?? (check.run_checks || []).filter(r => r.truncated).length;
        const hasRecommendation = Object.prototype.hasOwnProperty.call(check, 'recommended_ok');
        const outcome = hasRecommendation ? check.recommended_ok : check.ok;
        const recommended = summary.thinking?.[check.group]?.recommended;
        const recommendedSetting = recommended?.thinking ? 'budget ' + recommended.thinking_budget : 'off';
        return '<div class="suit-case"><b>' + esc(check.ok === false ? 'Failed' : check.ok ? 'Passed' : 'Excluded')
            + (cut ? ' · cut off ' + cut + '/' + (check.run_checks || runs).length : '')
            + (check.budget_hits > 0 ? ' · budget hit ' + check.budget_hits + '/' + (check.run_checks || runs).length : '')
            + (check.budget_overruns > 0 ? ' · kept writing after the budget ' + check.budget_overruns + '/' + (check.run_checks || runs).length : '')
            + (check.continuation_failures > 0 ? ' · continuation failed ' + check.continuation_failures + '/' + (check.run_checks || runs).length : '')
            + (check.unbudgeted_runs > 0 ? ' · thought without budget ' + check.unbudgeted_runs + '/' + (check.run_checks || runs).length : '')
            + ' · ' + esc(check.group || '') + ' · ' + esc(check.task || check.label || check.id || '') + '</b>'
            + '<div>' + esc(check.detail || '') + '</div>'
            + (Array.isArray(check.stages) ? '<div>' + esc(check.stage === 0 ? 'passed without thinking' : check.stage != null ? 'passed at ' + check.stage : 'failed up to ' + Math.max(0, ...check.stages.map(stage => stage.budget))) + '</div>' : '')
            + (hasRecommendation ? '<div>At recommended setting (' + esc(recommendedSetting) + '): ' + (outcome === false ? 'failed' : outcome ? 'passed' : 'excluded') + '</div>' : '')
            + (check.verification ? '<div>Verification at ' + esc(check.verification.budget) + ': ' + (check.verification.ok ? 'passed' : 'failed') + '</div>' : '')
            + (check.ok === false || outcome === false ? '<details><summary>Prompt (system + user)</summary><h4>System</h4><pre>'
                + esc(prompt.system || 'Prompt unavailable') + '</pre><h4>User</h4><pre>' + esc(prompt.user || '')
                + '</pre></details><details open><summary>' + (hasRecommendation ? 'Deciding-stage answer(s)' : 'Model answer(s)') + '</summary>'
                + (runs.length ? runs.map((run, index) => '<h4>Run ' + (index + 1) + '</h4><pre>'
                    + esc(run.content || run.error || (run.continuation_failed ? '(continuation of the capped thought failed' + ': ' + (run.continuation_reason || run.continuation_error || 'empty answer') + ')' : run.finish_reason === 'length' ? '' : '(empty answer)'))
                    + esc(run.finish_reason === 'length' ? (run.content ? '\n' : '') + '(cut off at the token limit'
                        + ((run.usage || {}).reasoning_tokens != null ? ' - ' + run.usage.reasoning_tokens + ' reasoning tokens' : '') + ')'
                        : (run.usage || {}).reasoning_tokens > 0 ? ' (' + run.usage.reasoning_tokens + ' reasoning tokens)' : '') + (run.budget_hit ? (run.budget_overrun ? ' (thinking capped at the budget; the answer then ran on to the token limit)' : ' (thinking capped at the budget, answer continued)') : '') + (run.reasoning_tokens_estimated ? ' (reasoning tokens estimated)' : '') + '</pre>').join('') : '<p>Raw answer unavailable.</p>')
                + '</details>' : '')
            + (hasRecommendation && outcome !== check.ok ? '<details open><summary>Recommended-setting answer(s)</summary>'
                + ((check.recommended_runs || []).length ? check.recommended_runs.map((run, index) => '<h4>Run ' + (index + 1) + '</h4><pre>'
                    + esc(run.content || run.error || '(empty answer)') + '</pre>').join('') : '<p>Raw answer unavailable.</p>') + '</details>' : '') + '</div>';
    }).join('');
}
async function suitPoll() {
    if (suitPollTimer) { clearTimeout(suitPollTimer); suitPollTimer = null; }
    if (!suitCur.job_id) return;
    if (document.hidden) {
        suitPollTimer = setTimeout(suitPoll, 3000);
        return;
    }
    const selectedJob = suitCur.job_id;
    try {
        const q = 'job_id=' + encodeURIComponent(selectedJob);
        const r = await fetch('/admin/settings/llm-suitability-test/status?' + q);
        if (selectedJob !== suitCur.job_id) return;
        if (r.status === 404) {  // No saved result for this model yet.
            document.getElementById('suitDetailStatus').textContent = 'Result no longer available';
            document.getElementById('suitProgress').innerHTML = '';
            return;
        }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const job = await r.json();
        if (selectedJob !== suitCur.job_id) return;
        suitRenderJob(job);
        if (job.status === 'running' || job.status === 'queued') {
            suitPollTimer = setTimeout(suitPoll, 1500);
        } else {
            document.getElementById('suitStartBtn').disabled = false;
            if (job.status === 'done') loadData();  // Refresh table and badges.
        }
    } catch (e) {
        if (selectedJob === suitCur.job_id) suitPollTimer = setTimeout(suitPoll, 2500);
    }
}

loadData();
suitInit();
