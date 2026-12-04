'use strict';
const helper = '/usr/local/libexec/cockpit-iptables/firewallctl';
const editor = document.querySelector('#script');
const updateHighlight = attachHighlight(editor, document.querySelector('#highlight'));
const apply = document.querySelector('#apply');
const confirm = document.querySelector('#confirm');
const status = document.querySelector('#status');
const error = document.querySelector('#error');
const pending = new Set(['queued', 'applying', 'awaiting', 'rolling_back']);
let revision = null, state = { phase: 'idle' }, loaded = false;
let activeRequest = false, polling = false, reachable = false;
let own = null, baseline = '', stale = false, generation = 0;

async function call(args, input) {
    const proc = cockpit.spawn([helper, ...args], { superuser: 'require', err: 'message' });
    if (input !== undefined) proc.input(JSON.stringify(input));
    return new Promise((resolve, reject) => {
        proc.then(data => {
            try { resolve(JSON.parse(data)); } catch (e) { reject(e); }
        }, (e, data) => reject(new Error(e.message || data || String(e))));
    });
}
function showError(message) {
    error.textContent = message || '';
    error.hidden = !message;
}
function render() {
    updateHighlight();
    const busy = pending.has(state.phase);
    const blocked = state.phase === 'rollback_failed';
    const firstRun = loaded && revision === null;
    editor.disabled = !loaded || activeRequest || busy || blocked;
    apply.textContent = firstRun ? 'Create script' : 'Apply';
    apply.disabled = editor.disabled || !reachable || stale || !editor.value.trim();
    confirm.hidden = state.phase !== 'awaiting';
    confirm.disabled = activeRequest || !reachable || state.remaining <= 0;
    status.textContent = state.phase === 'awaiting'
        ? `Rollback in ${state.remaining}s unless confirmed.`
        : (state.message || (loaded ? 'Ready' : 'Loading…'));
    if (firstRun && !busy && !blocked)
        status.textContent = 'Paste a known-good firewall script to create the rollback baseline. It will be saved, not executed.';
    if (!reachable) status.textContent += ' (Server unavailable; rollback is server-side.)';
}
function ingest(next) {
    if (own && next.id !== own.id && !pending.has(next.phase)) own = null;
    if (own && next.id === own.id && !pending.has(next.phase)) {
        if (next.phase === 'confirmed' && next.revision === next.candidate_revision) {
            revision = next.revision;
            baseline = own.script;
        } else if (next.phase === 'rolled_back' && next.revision === own.revision) {
            revision = next.revision; // Retain the rejected draft for editing.
            showError(next.message);
        }
        own = null;
    }
    if (!pending.has(next.phase) && next.revision !== revision) {
        if (editor.value === baseline && !own && next.phase !== 'rollback_failed') {
            loaded = false; // Reload a clean editor after another admin changes it.
        } else {
            stale = true;
            showError('Script changed on the server. Copy your draft and reload this page.');
        }
    }
    state = next;
    if (next.phase === 'rollback_failed') showError(next.message);
    render();
}
async function refresh() {
    if (activeRequest || polling) return;
    polling = true;
    const epoch = generation;
    try {
        const next = await call([loaded ? 'status' : 'get']);
        if (activeRequest || epoch !== generation) return; // Discard older status.
        reachable = true;
        if (!loaded) {
            editor.value = next.script || '';
            baseline = editor.value;
            revision = next.revision;
            stale = false;
            loaded = true;
        }
        ingest(next);
    } catch (e) {
        if (!activeRequest && epoch === generation) {
            reachable = false;
            showError(e.message);
        }
    } finally { polling = false; render(); }
}
async function action(kind) {
    if (activeRequest) return;
    generation++;
    activeRequest = true;
    showError('');
    render();
    try {
        if (kind === 'apply' && revision === null) {
            const next = await call(['create'], { script: editor.value, revision });
            revision = next.revision;
            baseline = next.script;
            editor.value = baseline;
            ingest(next);
        } else if (kind === 'apply') {
            const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                                  v => v.toString(16).padStart(2, '0')).join('');
            own = { id, script: editor.value, revision };
            ingest(await call(['apply'], own));
        } else {
            ingest(await call(['confirm', state.id]));
        }
        reachable = true;
    } catch (e) {
        showError(e.message);
        // The request may have reached systemd before the connection failed.
    } finally { activeRequest = false; render(); }
}
editor.addEventListener('input', render);
apply.addEventListener('click', () => action('apply'));
confirm.addEventListener('click', () => action('confirm'));
refresh();
async function tick() { await refresh(); window.setTimeout(tick, 1000); }
window.setTimeout(tick, 1000);
