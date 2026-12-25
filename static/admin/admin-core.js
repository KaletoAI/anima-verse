// Shared server-admin UI helpers (HTML/JS escaping, URL guard, 401 redirect,
// debounce, and accessible modal dialog).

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

/** The question before unsaved work goes; true = it may. */
function askDiscard(message) {
    return askDialog((box, close) => {
        const text = document.createElement('p');
        text.textContent = message;
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;gap:8px;justify-content:flex-end;';
        for (const [label, value] of [['Cancel', false], ['Discard', true]]) {
            const button = document.createElement('button');
            button.type = 'button';
            button.textContent = label;
            button.addEventListener('click', () => close(value));
            row.appendChild(button);
        }
        box.appendChild(text);
        box.appendChild(row);
        setTimeout(() => row.firstChild.focus(), 0);
    }, false);
}

if (typeof window !== 'undefined') {
    window.AdminCore = {
        escapeHtml,
        escapeJsAttr,
        safeUrl,
        handleUnauthorized,
        debounce,
        askDialog,
        askDiscard,
    };
}
