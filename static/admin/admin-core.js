// Shared server-admin UI helpers (HTML/JS escaping, URL guard, 401 redirect,
// debounce, messages, accessible modal dialog, and the draft of a record with its Save bar).

function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function escapeJsAttr(s) {
    return escapeHtml(String(s == null ? '' : s).replace(/\\/g, '\\\\').replace(/'/g, "\\'"));
}

function safeUrl(raw, allowDataImage) {
    const u = String(raw == null ? '' : raw).replace(/[\u0000-\u0020\u007f]+/g, '');
    if (!u || u.startsWith('//')) return '';
    const m = /^([a-z][a-z0-9+.-]*):/i.exec(u);
    if (!m) return u;
    const scheme = m[1].toLowerCase();
    if (scheme === 'http' || scheme === 'https') return u;
    if (allowDataImage && scheme === 'data' && /^data:image\/(png|jpe?g|webp|gif);base64,[a-z0-9+/=\s]+$/i.test(u)) return u;
    return '';
}

function handleUnauthorized(res) {
    if (res && res.status === 401 && typeof window !== 'undefined' && window.location) {
        const next = window.location.pathname + window.location.search + window.location.hash;
        window.location.href = '/auth/login?next=' + encodeURIComponent(next);
        return true;
    }
    return false;
}

function debounce(fn, delayMs) {
    let timer = null;
    return function (...args) {
        if (timer !== null) clearTimeout(timer);
        timer = setTimeout(() => { timer = null; fn.apply(this, args); }, delayMs);
    };
}

const TOASTS_VISIBLE = 4;
const NOTE_MS = 3000;
const TOAST_LOOKS = {
    error: 'background:#da3633;border:1px solid #f85149;color:#fff;',
    success: 'background:#238636;border:1px solid #2ea043;color:#fff;',
    info: 'background:#161b22;border:1px solid #30363d;color:#e6edf3;',
};
let toasts = []; // { message, kind, count, box }, the newest last

function toastBox(text, kind, label, onClose) {
    const box = document.createElement('div');
    box.style.cssText = 'display:flex;gap:10px;align-items:flex-start;max-width:100%;box-sizing:border-box;padding:10px 14px;'
        + 'border-radius:6px;pointer-events:auto;box-shadow:0 6px 18px rgba(0,0,0,0.4);' + TOAST_LOOKS[kind];
    const words = document.createElement('span');
    words.textContent = text;
    words.style.cssText = 'min-width:0;max-height:30vh;overflow-y:auto;overflow-wrap:anywhere;';
    box.appendChild(words);
    if (label) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = label;
        if (label === '×') button.setAttribute('aria-label', 'Close');
        button.style.cssText = 'flex:none;border:0;background:none;color:inherit;font:inherit;cursor:pointer;padding:0 4px;';
        button.addEventListener('click', onClose);
        box.appendChild(button);
    }
    return box;
}

function showToasts(next) {
    toasts = next;
    let stack = document.getElementById('admin-toasts');
    if (!stack) {
        stack = document.createElement('div');
        stack.id = 'admin-toasts';
        stack.style.cssText = 'position:fixed;bottom:20px;right:20px;z-index:2000;display:flex;flex-direction:column;'
            + 'align-items:flex-end;gap:8px;max-width:min(460px,calc(100vw - 40px));pointer-events:none;font-size:13px;';
        document.body.appendChild(stack);
    }
    const boxes = toasts.slice(-TOASTS_VISIBLE).map(entry => entry.box);
    const waiting = toasts.length - TOASTS_VISIBLE;
    if (waiting > 0) boxes.unshift(toastBox(waiting + ' more', 'info', 'Close all', () => showToasts([])));
    stack.replaceChildren(...boxes);
}

/** A message at the bottom right, by the rules of packages/player-ui/src/toastStack.ts: they stack (4 are shown, equal
 *  ones counted), an error stays until it is closed, a note goes after 3 s. `kind`: 'info' | 'success' | 'error'. */
function toast(message, kind = 'info') {
    const same = toasts.find(entry => entry.message === message && entry.kind === kind);
    const entry = { message, kind, count: (same ? same.count : 0) + 1 };
    const close = () => showToasts(toasts.filter(other => other !== entry));
    entry.box = toastBox(message + (entry.count > 1 ? ' ×' + entry.count : ''), kind, kind === 'error' ? '×' : '', close);
    entry.box.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    showToasts([...toasts.filter(other => other !== same), entry]);
    if (kind !== 'error') setTimeout(close, NOTE_MS);
}

function askDialog(build, cancelValue = null) {
    return new Promise(resolve => {
        const prevFocus = document.activeElement;
        const bg = document.createElement('div');
        bg.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.6);'
            + 'display:flex;align-items:center;justify-content:center;z-index:1000;';
        const box = document.createElement('div');
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        box.style.cssText = 'background:#161b22;border:1px solid #30363d;'
            + 'border-radius:8px;padding:20px;width:420px;max-width:92vw;color:#e6edf3;';
        bg.appendChild(box);
        let done = false;
        const close = value => {
            if (done) return;
            done = true;
            document.removeEventListener('keydown', onKey);
            bg.remove();
            if (prevFocus && typeof prevFocus.focus === 'function') {
                try { prevFocus.focus(); } catch (_) {}
            }
            resolve(value);
        };
        const onKey = ev => {
            if (ev.key === 'Escape') { ev.preventDefault(); close(cancelValue); }
        };
        document.addEventListener('keydown', onKey);
        bg.addEventListener('mousedown', ev => { if (ev.target === bg) close(cancelValue); });
        build(box, close);
        document.body.appendChild(bg);
    });
}

function dialogText(box, tag, message) {
    const text = document.createElement(tag);
    text.style.cssText = 'display:block;margin:0;font-size:14px;line-height:1.5;';
    text.textContent = message;
    box.appendChild(text);
    return text;
}

/** The buttons at the end of a dialog, [label, class, action] each; returns them. */
function dialogButtons(box, ...wanted) {
    const row = document.createElement('div');
    row.style.cssText = 'display:flex;gap:8px;justify-content:flex-end;margin-top:16px;';
    const buttons = wanted.map(([label, className, run]) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = className;
        button.textContent = label;
        button.addEventListener('click', run);
        row.appendChild(button);
        return button;
    });
    box.appendChild(row);
    return buttons;
}

/** Says something the page has no place for any more; stays until it is read. */
function tell(message) {
    return askDialog((box, close) => {
        dialogText(box, 'p', message);
        const [button] = dialogButtons(box, ['Close', 'btn', () => close(null)]);
        setTimeout(() => button.focus(), 0);
    });
}

/** Yes or no; true only when the user confirms. Cancel holds the focus: Enter must not destroy anything. */
function askConfirm(message, okLabel = 'OK') {
    return askDialog((box, close) => {
        dialogText(box, 'p', message);
        const [cancel] = dialogButtons(box, ['Cancel', 'btn', () => close(false)], [okLabel, 'btn btn-danger', () => close(true)]);
        setTimeout(() => cancel.focus(), 0);
    }, false);
}

/** The question before unsaved work goes; true = it may. */
function askDiscard(message = 'The open entry has changes that were never saved. Continuing discards them.') {
    return askConfirm(message, 'Discard');
}

/** One line of text; null when the user cancels. */
function askText(message, value = '') {
    return askDialog((box, close) => {
        const label = dialogText(box, 'label', message);
        const input = document.createElement('input');
        input.type = 'text';
        input.value = value;
        input.style.cssText = 'display:block;width:100%;box-sizing:border-box;margin-top:8px;background:#0d1117;color:#c9d1d9;'
            + 'border:1px solid #30363d;border-radius:6px;padding:6px 10px;font-size:13px;';
        input.addEventListener('keydown', ev => {
            if (ev.key === 'Enter') { ev.preventDefault(); close(input.value); }
        });
        label.appendChild(input);
        dialogButtons(box, ['Cancel', 'btn', () => close(null)], ['OK', 'btn btn-primary', () => close(input.value)]);
        setTimeout(() => { input.focus(); input.select(); }, 0);
    });
}

/** Equal as a value: a missing key equals undefined, null ("use the default") equals only null. */
function sameValue(a, b) {
    if (Object.is(a, b)) return true;
    if (typeof a !== 'object' || typeof b !== 'object' || !a || !b || Array.isArray(a) !== Array.isArray(b)) return false;
    if (Array.isArray(a) && a.length !== b.length) return false;
    return Object.keys({ ...a, ...b }).every(key => sameValue(a[key], b[key]));
}

/** The drafts on the page; a reload of the page asks while one of them is unsaved. */
const recordDrafts = new Set();

function warnBeforeUnload(ev) {
    if (![...recordDrafts].some(record => record.dirty)) return;
    ev.preventDefault();
    ev.returnValue = '';
}

/**
 * The draft of ONE stored record with its one Save: the server pages' form of the hook `useRecordDraft`
 * (frontend/src/lib/useDraft.tsx). The rules are those of frontend/src/lib/recordDraft.ts, and
 * scripts/smoke_record_draft.mjs runs one table of cases against both: change them together.
 *
 *   const record = AdminCore.recordDraft({
 *       id: model.id, stored: model,                       // the fields that can be edited
 *       save: async changed => { await post(url, changed); return { message: 'Saved' }; },
 *       onChange: () => paint(record.draft),               // after every edit, load, save and discard
 *   });
 *   row.appendChild(record.bar);                           // Save · ● Unsaved changes · Discard changes
 *   input.addEventListener('input', () => record.set({ notes: input.value }));
 *   record.load(model.id, fresh);                          // read again: edited fields stay, clean ones follow
 *   if (await record.guard()) openAnother();               // asks first while something is unsaved
 *   record.close();                                        // the row is gone: it no longer asks
 *
 * `save(changed, draft)` throws when nothing was stored; when a part was refused it answers {failed: [field, …]}, and
 * exactly those stay unsaved. The bar shows its message ('' = none) or the error; a failure that ends after another record
 * was opened (or this one closed) is still reported, under the id it belongs to. For a record saved under a revision pass what it was read from as `source`; `loaded` is the source a save may name.
 */
function recordDraft({ id, stored, source = stored, save, onChange }) {
    let state, opened, saving = false, bar = null, note = '', failed = false;

    const open = (nextId, nextStored, nextSource) => {
        id = nextId;
        opened = {};
        state = { stored: nextStored, source: nextSource, base: nextStored, draft: nextStored, clash: [], loaded: nextSource };
    };
    const changes = () => {
        const { base, draft } = state;
        const keys = Object.keys({ ...base, ...draft }).filter(key => !sameValue(base[key], draft[key]));
        return Object.fromEntries(keys.map(key => [key, draft[key]]));
    };
    const loaded = () => {
        const changed = changes();
        return state.clash.some(key => key in changed) ? state.loaded : state.source;
    };
    const say = (text, bad = false) => { note = text; failed = bad; };
    const paint = () => {
        if (bar) {
            const dirty = record.dirty;
            const [saveButton, mark, discardButton, status] = bar.children;
            saveButton.disabled = discardButton.disabled = saving || !dirty;
            saveButton.textContent = saving ? 'Saving…' : 'Save';
            mark.hidden = !dirty;
            status.textContent = note;
            status.style.color = failed ? '#f85149' : '';
        }
        if (onChange) onChange(record);
    };

    const record = {
        get id() { return id; },
        get draft() { return state.draft; },
        get dirty() { return Object.keys(changes()).length > 0; },
        get saving() { return saving; },
        get loaded() { return loaded(); },
        get bar() {
            if (!bar) {
                bar = document.createElement('div');
                bar.className = 'draft-bar';
                bar.style.cssText = 'display:flex;flex-wrap:wrap;gap:8px;align-items:center;';
                for (const [tag, text, run] of [['button', 'Save', () => record.save()], ['span', '● Unsaved changes'],
                    ['button', 'Discard changes', () => record.discard()], ['span', '']]) {
                    const node = document.createElement(tag);
                    node.textContent = text;
                    if (run) { node.type = 'button'; node.addEventListener('click', run); }
                    else node.setAttribute('role', 'status');
                    bar.appendChild(node);
                }
                bar.children[1].style.color = '#d29922';
                paint();
            }
            return bar;
        },
        set(patch) {
            state = { ...state, draft: { ...state.draft, ...patch } };
            say('');
            paint();
        },
        load(nextId, nextStored, nextSource = nextStored) {
            if (nextId !== id) {
                open(nextId, nextStored, nextSource);
                say('');
            } else if (nextStored !== state.stored || nextSource !== state.source) {
                const edits = changes();
                const clash = Object.keys(edits)
                    .filter(key => state.clash.includes(key) || !sameValue(nextStored[key], state.base[key]));
                state = { stored: nextStored, source: nextSource, base: nextStored, draft: { ...nextStored, ...edits },
                    clash, loaded: loaded() };
            }
            paint();
        },
        /** true = everything is stored. */
        async save() {
            if (saving) return false;
            const sent = changes();
            if (!Object.keys(sent).length) return true;
            const from = opened, name = id;
            /** The record is no longer the open one: its edits are gone, so the failure must not pass in silence. */
            const report = text => {
                if (from === opened && recordDrafts.has(record)) return say(text, true);
                const named = name + ': ' + text;
                return recordDrafts.has(record) ? say(named, true) : void tell(named);
            };
            saving = true;
            say('');
            paint();
            let whole = false;
            try {
                const { failed: refused = [], message } = await save(sent, state.draft) || {};
                whole = !refused.length;
                if (from === opened) {
                    const done = Object.fromEntries(Object.entries(sent).filter(([key]) => !refused.includes(key)));
                    state = { ...state, base: { ...state.base, ...done }, clash: state.clash.filter(key => !(key in done)) };
                    say(message ?? (whole ? 'Saved' : 'Not everything was saved — the rest is still marked as unsaved'), !whole);
                } else if (!whole) report(message || 'Not everything was saved');
            } catch (e) {
                report('Error: ' + e.message);
            } finally {
                saving = false;
                paint();
            }
            return whole;
        },
        discard() {
            state = { ...state, draft: state.base, clash: [], loaded: state.source };
            say('');
            paint();
        },
        /** Resolves to whether the draft may be left. */
        async guard(message) { return !record.dirty || askDiscard(message); },
        close() {
            recordDrafts.delete(record);
            if (!recordDrafts.size) window.removeEventListener('beforeunload', warnBeforeUnload);
        },
    };
    open(id, stored, source);
    if (!recordDrafts.size) window.addEventListener('beforeunload', warnBeforeUnload);
    recordDrafts.add(record);
    return record;
}

if (typeof window !== 'undefined') {
    window.AdminCore = {
        escapeHtml,
        escapeJsAttr,
        safeUrl,
        handleUnauthorized,
        debounce,
        askDialog,
        askConfirm,
        askDiscard,
        askText,
        tell,
        toast,
        recordDraft,
    };
}
