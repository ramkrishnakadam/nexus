'use strict';
/* Nexus web UI: no build step, no dependencies. All text is inserted with textContent (no innerHTML). */

// ---------- helpers ----------
const $ = (s, r = document) => r.querySelector(s);
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'selected') el[k] = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k.nodeType ? k : document.createTextNode(String(k)));
  return el;
}
async function api(path, opts = {}) {
  const o = { method: opts.method || 'GET', headers: {} };
  if (opts.body !== undefined) { o.body = JSON.stringify(opts.body); o.headers['Content-Type'] = 'application/json'; }
  const r = await fetch('/api' + path, o);
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); } catch {}
    throw new Error(msg);
  }
  return r.json();
}
function toast(msg) {
  const t = h('div', { class: 'toast' }, msg);
  document.body.append(t);
  setTimeout(() => t.remove(), 3500);
}
const fmtTime = ts => new Date(ts * 1000).toLocaleString();
const clear = el => { while (el.firstChild) el.removeChild(el.firstChild); };

// ---------- markdown (DOM-building, safe) ----------
function inline(text) {
  const frag = document.createDocumentFragment();
  const re = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) frag.append(text.slice(last, m.index));
    const tok = m[0];
    if (tok[0] === '`') frag.append(h('code', {}, tok.slice(1, -1)));
    else if (tok.startsWith('**')) frag.append(h('strong', {}, tok.slice(2, -2)));
    else frag.append(h('em', {}, tok.slice(1, -1)));
    last = m.index + tok.length;
  }
  if (last < text.length) frag.append(text.slice(last));
  return frag;
}
function markdown(src) {
  const root = document.createDocumentFragment();
  const parts = src.split(/```/);
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      const nl = part.indexOf('\n');
      root.append(h('pre', {}, h('code', {}, nl >= 0 ? part.slice(nl + 1).replace(/\n$/, '') : part)));
      return;
    }
    let list = null, para = [];
    const flushPara = () => { if (para.length) { root.append(h('p', {}, inline(para.join(' ')))); para = []; } };
    for (const line of part.split('\n')) {
      let m;
      if ((m = /^(#{1,3})\s+(.*)/.exec(line))) { flushPara(); list = null; root.append(h('h' + m[1].length, {}, inline(m[2]))); }
      else if ((m = /^\s*([-*]|\d+\.)\s+(.*)/.exec(line))) {
        flushPara();
        const ord = /\d/.test(m[1]);
        if (!list || list.tagName !== (ord ? 'OL' : 'UL')) { list = h(ord ? 'ol' : 'ul'); root.append(list); }
        list.append(h('li', {}, inline(m[2])));
      } else if (!line.trim()) { flushPara(); list = null; }
      else { list = null; para.push(line.trim()); }
    }
    flushPara();
  });
  return root;
}

// ---------- state ----------
const state = {
  convs: [], projects: [], models: [], modelErrors: {}, providers: [],
  convId: null, selected: JSON.parse(localStorage.getItem('nexus.models') || '[]'),
  compare: localStorage.getItem('nexus.compare') === '1',
  section: null, busy: false, expandedActivity: localStorage.getItem('nexus.activity') === '1',
};

const SECTIONS = [
  ['models', '🧠', 'Models'], ['connections', '🔌', 'Connections'], ['files', '📄', 'Files'],
  ['terminal', '⌨️', 'Terminal'], ['memory', '💾', 'Memory'], ['skills', '✨', 'Skills'],
  ['audit', '🛡️', 'Audit'], ['tools', '🧰', 'Tools'],
];

// ---------- activity bar & pane ----------
function renderActivity() {
  const bar = $('#activity');
  clear(bar);
  bar.classList.toggle('expanded', state.expandedActivity);
  const mk = (id, icon, label) => h('button', {
    class: state.section === id ? 'active' : '', title: label,
    onclick: () => openSection(state.section === id ? null : id),
  }, icon, h('span', { class: 'lbl' }, label));
  bar.append(mk(null, '💬', 'Chat'));
  for (const [id, icon, label] of SECTIONS) bar.append(mk(id, icon, label));
  bar.append(h('div', { class: 'spacer' }));
  bar.append(h('button', {
    title: 'Show / hide names', onclick: () => {
      state.expandedActivity = !state.expandedActivity;
      localStorage.setItem('nexus.activity', state.expandedActivity ? '1' : '0'); renderActivity();
    },
  }, state.expandedActivity ? '«' : '»'));
}
const PANES = {};
async function openSection(id) {
  state.section = id;
  renderActivity();
  const pane = $('#pane');
  if (!id) { pane.classList.add('hidden'); return; }
  pane.classList.remove('hidden');
  pane.classList.toggle('wide', id === 'audit' || id === 'skills');
  await refreshPane();
}
async function refreshPane() {
  if (!state.section) return;
  const pane = $('#pane');
  const scroll = pane.scrollTop;
  try { const content = await PANES[state.section](); clear(pane); pane.append(content); pane.scrollTop = scroll; }
  catch (e) { clear(pane); pane.append(h('p', { class: 'err' }, 'Error: ' + e.message)); }
}
const act = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };

// ---------- models pane ----------
PANES.models = async () => {
  const [kinds, providers] = await Promise.all([api('/provider-kinds'), api('/providers')]);
  state.providers = providers;
  const root = h('div', {}, h('h3', {}, 'Models'),
    h('p', { class: 'muted' }, 'Connect any provider, as many as you like. Keys go straight to your OS keychain and are never shown again. Pick one model per chat, or compare several side by side.'));
  for (const p of providers) {
    const keyIn = h('input', { type: 'password', placeholder: 'Paste a new API key', autocomplete: 'off' });
    root.append(h('div', { class: 'panel-card' },
      h('div', { class: 'top' }, h('b', {}, p.name), h('span', { class: 'badge ' + (p.has_key || p.kind === 'openai_compatible' ? 'ok' : 'warn') },
        p.has_key ? 'key ' + p.masked_key : (p.kind === 'openai_compatible' ? 'no key' : 'needs key'))),
      h('div', { class: 'muted' }, p.label + ' · ' + p.base_url),
      state.modelErrors[p.id] ? h('div', { class: 'err muted' }, state.modelErrors[p.id]) : null,
      h('div', { class: 'field' }, h('div', { class: 'inline' }, keyIn, h('button', {
        onclick: act(async () => { if (!keyIn.value) return; await api(`/providers/${p.id}/key`, { method: 'PUT', body: { value: keyIn.value } }); toast('Key replaced'); await loadModels(); refreshPane(); }),
      }, 'Replace'))),
      h('div', { class: 'row' },
        h('button', { onclick: act(async () => { const r = await api(`/providers/${p.id}/test`, { method: 'POST' }); toast(r.ok ? `Connected · ${r.models} models` : r.error); }) }, 'Test'),
        h('button', { class: 'danger', onclick: act(async () => { if (!confirm(`Remove ${p.name} and its key?`)) return; await api('/providers/' + p.id, { method: 'DELETE' }); await loadModels(); refreshPane(); }) }, 'Remove'))));
  }
  const kind = h('select', {}, kinds.map(k => h('option', { value: k.kind }, k.label)));
  const name = h('input', { placeholder: 'Name (optional)' });
  const key = h('input', { type: 'password', placeholder: 'API key', autocomplete: 'off' });
  const url = h('input', { placeholder: 'Base URL' });
  const helpEl = h('div', { class: 'muted' });
  const urlField = h('div', { class: 'field' }, h('label', {}, 'Base URL'), url);
  const sync = () => {
    const k = kinds.find(x => x.kind === kind.value);
    helpEl.textContent = k.help; url.value = k.base_url; urlField.classList.toggle('hidden', !k.base_url_editable);
    key.placeholder = k.needs_key ? 'API key' : 'API key (optional)';
  };
  kind.addEventListener('change', sync); sync();
  root.append(h('h4', {}, 'Add a provider'), h('div', { class: 'panel-card' },
    h('div', { class: 'field' }, h('label', {}, 'Provider'), kind), helpEl,
    h('div', { class: 'field' }, h('label', {}, 'Name'), name),
    urlField,
    h('div', { class: 'field' }, h('label', {}, 'API key'), key),
    h('button', {
      class: 'primary', onclick: act(async () => {
        await api('/providers', { method: 'POST', body: { kind: kind.value, name: name.value || null, api_key: key.value || null, base_url: url.value || null } });
        toast('Provider connected'); await loadModels(); refreshPane();
      }),
    }, 'Connect')));
  return root;
};

// ---------- connections pane ----------
PANES.connections = async () => {
  const [types, conns] = await Promise.all([api('/connection-types'), api('/connections')]);
  const root = h('div', {}, h('h3', {}, 'Connections'),
    h('p', { class: 'muted' }, 'Only connections you add appear here. Add the same technology more than once (e.g. two Databricks workspaces); name the one you mean in chat.'));
  for (const c of conns) {
    const inputs = {};
    const fields = c.fields.map(f => {
      if (f.secret) {
        const inp = h('input', { type: 'password', placeholder: f.has_value ? 'Replace ' + f.masked : 'Paste value', autocomplete: 'off' });
        return h('div', { class: 'field' }, h('label', {}, f.label + (f.required ? ' *' : '')),
          h('div', { class: 'inline' }, inp,
            h('button', { onclick: act(async () => { if (!inp.value) return; await api(`/credentials/${c.id}/${f.name}`, { method: 'PUT', body: { value: inp.value } }); toast('Saved'); refreshPane(); }) }, 'Set'),
            f.has_value ? h('button', { class: 'danger', onclick: act(async () => { await api(`/credentials/${c.id}/${f.name}`, { method: 'DELETE' }); refreshPane(); }) }, 'Delete') : null));
      }
      inputs[f.name] = h('input', { value: f.value || '', placeholder: f.placeholder || '' });
      return h('div', { class: 'field' }, h('label', {}, f.label + (f.required ? ' *' : '')), inputs[f.name]);
    });
    root.append(h('div', { class: 'panel-card' },
      h('div', { class: 'top' }, h('b', {}, (c.is_default ? '★ ' : '') + c.name), h('span', { class: 'badge ' + (c.status === 'connected' ? 'ok' : 'warn') }, c.status === 'connected' ? 'Connected' : 'Needs setup')),
      h('div', { class: 'muted' }, c.label + ' · id ' + c.id), ...fields,
      h('div', { class: 'row' },
        h('button', { onclick: act(async () => { const s = {}; for (const k in inputs) s[k] = inputs[k].value; await api('/connections/' + c.id, { method: 'PATCH', body: { settings: s } }); toast('Saved'); refreshPane(); }) }, 'Save'),
        h('button', { onclick: act(async () => { const n = prompt('Rename connection', c.name); if (n) { await api('/connections/' + c.id, { method: 'PATCH', body: { name: n } }); refreshPane(); } }) }, 'Rename'),
        c.is_default ? null : h('button', { onclick: act(async () => { await api('/connections/' + c.id, { method: 'PATCH', body: { is_default: true } }); refreshPane(); }) }, 'Make default'),
        h('button', { class: 'danger', onclick: act(async () => { if (!confirm('Remove this connection and its saved secrets?')) return; await api('/connections/' + c.id, { method: 'DELETE' }); refreshPane(); }) }, 'Remove'))));
  }
  const type = h('select', {}, types.map(t => h('option', { value: t.type }, `${t.label}${t.count ? ` (${t.count} added)` : ''}`)));
  const name = h('input', { placeholder: 'e.g. Prod workspace' });
  const tip = h('div', { class: 'muted' });
  const showTip = () => { const t = types.find(x => x.type === type.value); tip.textContent = t.help + ' Tools: ' + t.tools.join(', '); };
  type.addEventListener('change', showTip); showTip();
  root.append(h('h4', {}, 'Add connection'), h('div', { class: 'panel-card' },
    h('div', { class: 'field' }, h('label', {}, 'Technology'), type), tip,
    h('div', { class: 'field' }, h('label', {}, 'Name'), name),
    h('button', { class: 'primary', onclick: act(async () => { await api('/connections', { method: 'POST', body: { type: type.value, name: name.value } }); refreshPane(); }) }, 'Add')));
  return root;
};

// ---------- files / terminal / memory / skills / audit / tools ----------
PANES.files = async () => {
  const root = h('div', {}, h('h3', {}, 'Files'));
  if (!state.convId) return h('div', {}, root, h('p', { class: 'muted' }, 'Open a chat to see its folder.'));
  const files = await api(`/conversations/${state.convId}/files`);
  root.append(h('p', { class: 'muted' }, "This chat's folder. Nexus never overwrites existing files."));
  if (!files.length) root.append(h('p', { class: 'muted' }, 'No files yet.'));
  for (const f of files) {
    const url = `/api/conversations/${state.convId}/file?path=${encodeURIComponent(f.path)}`;
    const isImg = /\.(png|jpe?g|gif|webp)$/i.test(f.path);
    root.append(h('div', { class: 'panel-card' }, h('div', { class: 'top' }, h('b', {}, f.path), h('a', { href: url, target: '_blank', rel: 'noopener' }, 'Open')),
      h('div', { class: 'muted' }, `${f.size} bytes · ${fmtTime(f.modified)}`),
      isImg ? h('img', { src: url, style: 'max-width:100%;margin-top:6px;border-radius:6px', alt: f.path }) : null));
  }
  return root;
};

PANES.terminal = async () => {
  const t = await api('/terminal');
  const labels = { 'ask': 'Ask me before every command', 'auto-readonly': 'Auto-run read-only, ask for others', 'auto': 'Auto-approve everything not blocked' };
  const mode = h('select', { onchange: act(async () => { await api('/terminal/settings', { method: 'PUT', body: { mode: mode.value } }); toast('Updated'); }) },
    t.modes.map(m => h('option', { value: m, selected: m === t.mode }, labels[m])));
  const enabled = h('input', { type: 'checkbox', checked: t.enabled, style: 'width:auto', onchange: act(async () => { await api('/terminal/settings', { method: 'PUT', body: { enabled: enabled.checked } }); }) });
  const cmd = h('input', { placeholder: 'Type a command (destructive and credential-revealing commands are always blocked)' });
  const run = act(async () => { if (!cmd.value.trim()) return; await api('/terminal/run', { method: 'POST', body: { command: cmd.value, conversation_id: state.convId } }); cmd.value = ''; refreshPane(); });
  cmd.addEventListener('keydown', e => { if (e.key === 'Enter') run(); });
  const root = h('div', {}, h('h3', {}, 'Terminal'),
    h('p', { class: 'muted' }, 'Runs as you, in the chat folder. Secrets are scrubbed from the environment and from output.'),
    h('div', { class: 'row' }, h('label', { class: 'row' }, enabled, 'Allow the assistant to use the terminal')),
    h('div', { class: 'field' }, h('label', {}, 'Approval'), mode),
    h('div', { class: 'field' }, h('div', { class: 'inline' }, cmd, h('button', { class: 'primary', onclick: run }, 'Run'))));
  for (const e of t.history) root.append(h('div', {}, h('div', { class: 'muted' }, `${e.who === 'you' ? 'you' : 'assistant'} · ${fmtTime(e.ts)} · exit ${e.exit_code}`),
    h('div', { class: 'term-out' }, '$ ' + e.command + '\n' + e.output)));
  return root;
};

PANES.memory = async () => {
  const items = await api('/memory');
  const inp = h('input', { placeholder: 'Add a note, e.g. "I prefer concise answers"' });
  const root = h('div', {}, h('h3', {}, 'Memory'),
    h('p', { class: 'muted' }, 'Short facts Nexus remembers. The assistant can only propose; nothing is saved until you confirm. Secrets, data dumps and policy overrides are rejected.'),
    h('div', { class: 'field' }, h('div', { class: 'inline' }, inp, h('button', { class: 'primary', onclick: act(async () => { await api('/memory', { method: 'POST', body: { text: inp.value } }); refreshPane(); }) }, 'Add'))));
  for (const m of items) root.append(h('div', { class: 'panel-card' },
    h('div', { class: 'top' }, h('span', { class: 'badge ' + (m.status === 'pending' ? 'warn' : 'ok') }, m.status + (m.stale ? ' · stale' : '')), h('span', { class: 'muted' }, `${m.source} · ${fmtTime(m.created)}`)),
    h('div', {}, m.text),
    h('div', { class: 'row', style: 'margin-top:6px' },
      m.status === 'pending' ? h('button', { class: 'primary', onclick: act(async () => { await api(`/memory/${m.id}/confirm`, { method: 'POST' }); refreshPane(); }) }, 'Confirm') : null,
      h('button', { class: 'danger', onclick: act(async () => { await api('/memory/' + m.id, { method: 'DELETE' }); refreshPane(); }) }, m.status === 'pending' ? 'Reject' : 'Forget'))));
  return root;
};

PANES.skills = async () => {
  const [skills, tools] = await Promise.all([api('/skills'), api('/registry')]);
  const name = h('input', { placeholder: 'name (lowercase, e.g. weekly-report)' });
  const desc = h('input', { placeholder: 'One-line description' });
  const ins = h('textarea', { rows: 6, placeholder: 'Instructions Nexus should follow when this skill is relevant' });
  const tl = h('select', { multiple: true, size: 6 }, tools.map(t => h('option', { value: t.name }, `${t.name} (${t.risk})`)));
  const root = h('div', {}, h('h3', {}, 'Skills'),
    h('p', { class: 'muted' }, 'Versioned instruction packs. Saving again adds a version; roll back any time. Skills can only reference registered tools.'));
  for (const s of skills) {
    const box = h('div', { class: 'panel-card' },
      h('div', { class: 'top' }, h('b', {}, `${s.name} · v${s.version}`), h('label', { class: 'row' }, h('input', { type: 'checkbox', style: 'width:auto', checked: !!s.active, onchange: act(async e => { await api(`/skills/${s.name}/active`, { method: 'POST', body: { approve: e.target.checked } }); }) }), 'active')),
      h('div', { class: 'muted' }, s.description), h('div', {}, s.instructions.slice(0, 300) + (s.instructions.length > 300 ? '…' : '')),
      h('div', { class: 'row', style: 'margin-top:6px' },
        h('button', { onclick: act(async () => { name.value = s.name; desc.value = s.description; ins.value = s.instructions; for (const o of tl.options) o.selected = s.tools.includes(o.value); toast('Loaded into the editor below'); }) }, 'Edit'),
        h('button', { onclick: act(async () => { const v = await api(`/skills/${s.name}/versions`); box.append(h('div', {}, v.map(x => h('div', { class: 'row' }, `v${x.version} · ${fmtTime(x.created)} ${x.note}`, x.version !== s.version ? h('button', { onclick: act(async () => { await api(`/skills/${s.name}/rollback/${x.version}`, { method: 'POST' }); refreshPane(); }) }, 'Roll back to this') : h('span', { class: 'badge ok' }, 'current'))))); }) }, 'History')));
    root.append(box);
  }
  root.append(h('h4', {}, 'New skill or new version'), h('div', { class: 'panel-card' },
    h('div', { class: 'field' }, name), h('div', { class: 'field' }, desc), h('div', { class: 'field' }, ins),
    h('div', { class: 'field' }, h('label', {}, 'Tools it relies on (optional)'), tl),
    h('button', { class: 'primary', onclick: act(async () => { await api('/skills', { method: 'POST', body: { name: name.value, description: desc.value, instructions: ins.value, tools: [...tl.selectedOptions].map(o => o.value) } }); refreshPane(); }) }, 'Save')));
  return root;
};

PANES.audit = async () => {
  const rows = await api('/audit?limit=150');
  const verify = h('span', { class: 'muted' });
  const root = h('div', {}, h('h3', {}, 'Audit log'),
    h('p', { class: 'muted' }, 'Append-only and hash-chained: edits and deletions are blocked by the database and detected by verification.'),
    h('div', { class: 'row' }, h('button', { onclick: act(async () => { const r = await api('/audit/verify'); verify.textContent = r.ok ? `✔ chain intact · ${r.entries} entries` : `✘ broken at #${r.broken_at}`; verify.className = r.ok ? 'badge ok' : 'badge bad'; }) }, 'Verify integrity'), verify));
  const tbl = h('table', {}, h('thead', {}, h('tr', {}, ['#', 'time', 'action', 'tech', 'risk', 'outcome', 'tags'].map(x => h('th', {}, x)))));
  const body = h('tbody');
  for (const r of rows) body.append(h('tr', { title: (r.summary || '') + ' ' + (r.args || '') },
    h('td', {}, r.seq), h('td', {}, fmtTime(r.ts)), h('td', {}, r.action), h('td', {}, r.technology), h('td', {}, r.risk),
    h('td', {}, h('span', { class: 'badge ' + (r.outcome === 'ok' ? 'ok' : r.outcome === 'error' ? 'bad' : 'warn') }, r.outcome)), h('td', {}, r.tags.join(', '))));
  tbl.append(body); root.append(tbl);
  return root;
};

PANES.tools = async () => {
  const tools = await api('/registry');
  const root = h('div', {}, h('h3', {}, 'Tools'), h('p', { class: 'muted' }, 'The typed capability registry. Only these tools exist; destructive ones cannot be registered. Connector tools appear once you add the connection.'));
  const tbl = h('table', {}, h('thead', {}, h('tr', {}, ['tool', 'risk', 'status'].map(x => h('th', {}, x)))));
  const body = h('tbody');
  for (const t of tools) body.append(h('tr', { title: t.description }, h('td', {}, t.name), h('td', {}, t.risk), h('td', {}, h('span', { class: 'badge ' + (t.available ? 'ok' : '') }, t.available ? 'available' : 'needs connection'))));
  tbl.append(body); root.append(tbl);
  return root;
};

// ---------- models & picker ----------
async function loadModels() {
  const r = await api('/models');
  state.models = r.models; state.modelErrors = r.errors;
  const valid = new Set(state.models.map(m => m.ref));
  state.selected = state.selected.filter(x => valid.has(x));
  if (!state.selected.length && state.models.length) state.selected = [state.models[0].ref];
  saveSel(); renderPicker(); renderMessagesIfEmpty();
}
function saveSel() { localStorage.setItem('nexus.models', JSON.stringify(state.selected)); localStorage.setItem('nexus.compare', state.compare ? '1' : '0'); }
function shortModel(ref) { return ref.split(':').slice(1).join(':'); }
function renderPicker() {
  const btn = $('#model-btn'), menu = $('#model-menu');
  btn.textContent = !state.selected.length ? 'Connect a model →'
    : state.selected.length === 1 ? shortModel(state.selected[0]) + ' ▾' : `Comparing ${state.selected.length} models ▾`;
  clear(menu);
  const cmp = h('input', { type: 'checkbox', checked: state.compare, onchange: e => {
    state.compare = e.target.checked; if (!state.compare) state.selected = state.selected.slice(0, 1); saveSel(); renderPicker(); $('#model-menu').classList.remove('hidden'); } });
  menu.append(h('label', { class: 'cmp' }, cmp, h('span', {}, 'Compare models side by side (up to 4, no tools)')));
  if (!state.models.length) menu.append(h('p', { class: 'muted' }, 'No models yet. Open Models in the left bar to connect Claude, ChatGPT, Gemini, Grok or a local model.'));
  const groups = {};
  for (const m of state.models) (groups[m.provider_name] ||= []).push(m);
  for (const [g, ms] of Object.entries(groups)) {
    menu.append(h('div', { class: 'mh' }, g));
    for (const m of ms) {
      const on = state.selected.includes(m.ref);
      menu.append(h('label', {}, h('input', { type: state.compare ? 'checkbox' : 'radio', name: 'model', checked: on, onchange: () => {
        if (state.compare) { state.selected = on ? state.selected.filter(x => x !== m.ref) : [...state.selected, m.ref].slice(-4); if (!state.selected.length) state.selected = [m.ref]; }
        else state.selected = [m.ref];
        saveSel(); renderPicker(); if (!state.compare) menu.classList.add('hidden'); else menu.classList.remove('hidden');
      } }), m.model));
    }
  }
}

// ---------- conversations ----------
async function loadConvs() {
  [state.convs, state.projects] = await Promise.all([api('/conversations'), api('/projects')]);
  renderList();
}
function renderList() {
  const el = $('#chat-list'); clear(el);
  const item = c => {
    const row = h('div', { class: 'chat-item' + (c.id === state.convId ? ' active' : ''), onclick: () => openConv(c.id), ondblclick: act(() => rename(c)) },
      h('span', {}, c.pinned ? '📌' : '💬'), h('span', { class: 't' }, c.title),
      h('button', { class: 'dots', title: 'Actions', onclick: e => { e.stopPropagation(); chatMenu(c, e.target); } }, '⋯'));
    return row;
  };
  const pinned = state.convs.filter(c => c.pinned);
  if (pinned.length) { el.append(h('div', { class: 'group-h' }, 'Pinned')); pinned.forEach(c => el.append(item(c))); }
  for (const p of state.projects) {
    el.append(h('div', { class: 'group-h' }, h('span', {}, '📁 ' + p.name), h('span', {},
      h('button', { class: 'dots', style: 'visibility:visible', title: 'New chat in project', onclick: act(async () => { const c = await api('/conversations', { method: 'POST', body: { project_id: p.id } }); await loadConvs(); openConv(c.id); }) }, '+'),
      h('button', { class: 'dots', style: 'visibility:visible', title: 'Rename', onclick: act(async () => { const n = prompt('Rename project', p.name); if (n) { await api('/projects/' + p.id, { method: 'PATCH', body: { name: n } }); loadConvs(); } }) }, '✎'),
      h('button', { class: 'dots', style: 'visibility:visible', title: 'Delete project (chats are kept)', onclick: act(async () => { if (confirm('Delete this project? Its chats are kept.')) { await api('/projects/' + p.id, { method: 'DELETE' }); loadConvs(); } }) }, '×'))));
    state.convs.filter(c => !c.pinned && c.project_id === p.id).forEach(c => el.append(item(c)));
  }
  const loose = state.convs.filter(c => !c.pinned && !state.projects.some(p => p.id === c.project_id));
  if (loose.length) { el.append(h('div', { class: 'group-h' }, 'Chats')); loose.forEach(c => el.append(item(c))); }
}
async function rename(c) { const n = prompt('Rename chat', c.title); if (n) { await api('/conversations/' + c.id, { method: 'PATCH', body: { title: n } }); loadConvs(); } }
function chatMenu(c, anchor) {
  document.querySelectorAll('.ctx').forEach(x => x.remove());
  const m = h('div', { class: 'menu ctx', style: 'width:200px;position:fixed' });
  const r = anchor.getBoundingClientRect(); m.style.left = r.left + 'px'; m.style.top = r.bottom + 'px';
  const btn = (label, fn) => m.append(h('label', { onclick: act(async () => { m.remove(); await fn(); }) }, label));
  btn('Rename', () => rename(c));
  btn(c.pinned ? 'Unpin' : 'Pin to top', async () => { await api('/conversations/' + c.id, { method: 'PATCH', body: { pinned: !c.pinned } }); loadConvs(); });
  for (const p of state.projects) btn('Move to ' + p.name, async () => { await api('/conversations/' + c.id, { method: 'PATCH', body: { project_id: p.id } }); loadConvs(); });
  if (c.project_id) btn('Remove from project', async () => { await api('/conversations/' + c.id, { method: 'PATCH', body: { clear_project: true } }); loadConvs(); });
  btn('Delete', async () => { if (!confirm('Delete this chat and its folder?')) return; await api('/conversations/' + c.id, { method: 'DELETE' }); if (state.convId === c.id) { state.convId = null; renderMessagesIfEmpty(); } loadConvs(); });
  document.body.append(m);
  setTimeout(() => document.addEventListener('click', () => m.remove(), { once: true }));
}
async function openConv(id) {
  state.convId = id;
  const c = state.convs.find(x => x.id === id);
  $('#chat-title').textContent = c ? c.title : 'Nexus';
  renderList();
  const msgs = await api(`/conversations/${id}/messages`);
  renderMessages(msgs);
  if (state.section === 'files') refreshPane();
}

// ---------- message rendering ----------
const msgBox = () => $('#messages');
function col(...kids) { return h('div', { class: 'col' }, ...kids); }
function renderMessagesIfEmpty() { if (!state.convId) renderMessages([]); }
function emptyState() {
  const noModels = !state.models.length;
  return h('div', { class: 'empty' }, h('h2', {}, '◈ Nexus'),
    h('p', {}, 'A local-first assistant that works with your own tools and credentials, on any frontier model.'),
    noModels ? h('div', {}, h('p', {}, 'Start by connecting a model: Claude, ChatGPT, Gemini, Grok, or a local one. You can connect several.'),
      h('button', { class: 'primary', onclick: () => openSection('models') }, 'Connect a model'))
      : h('div', { class: 'chips' }, h('button', { onclick: () => openSection('connections') }, 'Add a connection'), h('button', { onclick: () => openSection('models') }, 'Manage models')));
}
function toolCard(name, args, output, ok, outcome) {
  const badge = h('span', { class: 'badge ' + (outcome == null ? '' : ok ? 'ok' : outcome === 'denied' || outcome === 'blocked' ? 'warn' : 'bad') }, outcome == null ? 'running…' : outcome);
  const out = h('pre', {}, output == null ? '' : output);
  const card = h('details', { class: 'card' }, h('summary', {}, '🔧 ', h('b', {}, name), badge),
    h('div', { class: 'inner' }, h('div', { class: 'muted' }, 'arguments'), h('pre', {}, JSON.stringify(args, null, 1)), h('div', { class: 'muted' }, 'result'), out));
  card.setResult = (o, k, oc) => { out.textContent = o; badge.textContent = oc; badge.className = 'badge ' + (k ? 'ok' : oc === 'denied' || oc === 'blocked' ? 'warn' : 'bad'); };
  return card;
}
function bubble(m, toolArgs) {
  if (m.role === 'user') return h('div', { class: 'msg user' }, h('div', { class: 'who' }, 'You'), h('div', { class: 'body' }, m.content));
  if (m.role === 'tool') {
    const a = toolArgs[m.meta.tool_call_id] || {};
    const c = toolCard(m.meta.name || 'tool', a, m.content, m.meta.ok, m.meta.outcome || (m.meta.ok ? 'ok' : 'error'));
    return h('div', { class: 'msg' }, c);
  }
  if (!m.content) return null;
  return h('div', { class: 'msg' }, h('div', { class: 'who' }, shortModel(m.meta.model || '') || 'Assistant'),
    h('div', { class: 'body' + (m.meta.error ? ' err' : '') }, markdown(m.content)));
}
function renderMessages(msgs) {
  const box = msgBox(); clear(box);
  if (!msgs.length) { box.append(emptyState()); return; }
  const toolArgs = {};
  for (const m of msgs) for (const c of (m.meta.tool_calls || [])) toolArgs[c.id] = c.args;
  let i = 0;
  while (i < msgs.length) {
    const m = msgs[i];
    if (m.meta.compare || (m.meta.lane > 0 && m.role === 'assistant')) {
      const lanes = [];
      while (i < msgs.length && msgs[i].role === 'assistant' && (msgs[i].meta.compare || msgs[i].meta.lane > 0)) { lanes.push(msgs[i]); i++; }
      box.append(h('div', { class: 'compare' }, lanes.sort((a, b) => (a.meta.lane || 0) - (b.meta.lane || 0)).map(l =>
        h('div', { class: 'lane' }, h('div', { class: 'who' }, shortModel(l.meta.model || '')), h('div', { class: 'body' + (l.meta.error ? ' err' : '') }, markdown(l.content))))));
      continue;
    }
    const b = bubble(m, toolArgs); if (b) box.append(col(b));
    i++;
  }
  box.scrollTop = box.scrollHeight;
}

// ---------- sending ----------
async function send() {
  const input = $('#input'); const text = input.value.trim();
  if (!text || state.busy) return;
  if (!state.selected.length) { toast('Connect a model first'); openSection('models'); return; }
  state.busy = true; $('#send').disabled = true; input.value = ''; input.style.height = 'auto';
  try {
    if (!state.convId) { const c = await api('/conversations', { method: 'POST', body: { model: state.selected[0] } }); state.convId = c.id; await loadConvs(); }
    const box = msgBox();
    if (box.querySelector('.empty')) clear(box);
    box.append(col(h('div', { class: 'msg user' }, h('div', { class: 'who' }, 'You'), h('div', { class: 'body' }, text))));
    const lanes = {};
    const multi = state.selected.length > 1;
    const wrap = multi ? h('div', { class: 'compare' }) : col();
    box.append(wrap);
    const laneEl = (i, model) => {
      if (lanes[i]) return lanes[i];
      const body = h('div', { class: 'body' });
      const el = multi ? h('div', { class: 'lane' }, h('div', { class: 'who' }, shortModel(model || state.selected[i] || '')), body)
        : h('div', { class: 'msg' }, h('div', { class: 'who' }, shortModel(model || state.selected[0])), body);
      wrap.append(el); lanes[i] = { el, body, buf: '', tools: {}, node: null };
      return lanes[i];
    };
    const paint = l => { if (l.raf) return; l.raf = requestAnimationFrame(() => { l.raf = 0; clear(l.body); l.body.append(markdown(l.buf)); box.scrollTop = box.scrollHeight; }); };
    await stream(`/api/conversations/${state.convId}/messages`, { content: text, models: state.selected }, ev => {
      const l = ev.lane != null ? laneEl(ev.lane, ev.model) : laneEl(0);
      switch (ev.type) {
        case 'start': laneEl(ev.lane, ev.model); break;
        case 'text': l.buf += ev.text; paint(l); break;
        case 'tool': { const c = toolCard(ev.name, ev.args); l.tools[ev.id] = c; l.el.insertBefore(c, l.body); l.body = h('div', { class: 'body' }); l.buf = ''; l.el.append(l.body); break; }
        case 'tool_result': l.tools[ev.id]?.setResult(ev.output, ev.ok, ev.outcome); break;
        case 'approval': l.el.append(approvalCard(ev)); box.scrollTop = box.scrollHeight; break;
        case 'terminal': if (state.section === 'terminal') refreshPane(); break;
        case 'memory_proposal': toast('Nexus proposed a memory. Review it under Memory.'); if (state.section === 'memory') refreshPane(); break;
        case 'file': if (state.section === 'files') refreshPane(); break;
        case 'title': $('#chat-title').textContent = ev.title; break;
        case 'error': { const t = h('div', { class: 'err' }, '⚠ ' + ev.message); (ev.lane != null ? l.el : wrap).append(t); break; }
      }
    });
  } catch (e) { toast(e.message); }
  finally {
    state.busy = false; $('#send').disabled = false;
    await loadConvs();
    if (state.convId) { const msgs = await api(`/conversations/${state.convId}/messages`).catch(() => null); if (msgs) renderMessages(msgs); }
    if (['audit', 'terminal', 'files', 'memory'].includes(state.section)) refreshPane();
  }
}
async function stream(url, body, onEvent) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail; } catch {} throw new Error(typeof m === 'string' ? m : JSON.stringify(m)); }
  const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
  for (;;) {
    const { done, value } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
      if (chunk.startsWith('data:')) { try { onEvent(JSON.parse(chunk.slice(5))); } catch (e) { console.error(e); } }
    }
  }
}
function approvalCard(ev) {
  const card = h('div', { class: 'card approval' });
  const decide = ok => act(async () => { await api('/approvals/' + ev.id, { method: 'POST', body: { approve: ok } }); card.querySelector('.row').replaceWith(h('div', { class: 'muted' }, ok ? '✔ Approved' : '✘ Declined')); });
  card.append(h('div', { class: 'inner', style: 'padding-top:8px' },
    h('div', {}, h('b', {}, 'Approval needed: '), ev.name, ' ', h('span', { class: 'badge warn' }, ev.risk)),
    h('div', { class: 'muted' }, ev.reason), h('pre', {}, ev.name === 'terminal_run' ? ev.args.command + '\n\nPurpose: ' + (ev.args.purpose || '') : JSON.stringify(ev.args, null, 1)),
    h('div', { class: 'row' }, h('button', { class: 'primary', onclick: decide(true) }, 'Approve'), h('button', { onclick: decide(false) }, 'Decline'))));
  return card;
}

// ---------- boot ----------
function themeIcon() { return { light: '☀️', dark: '🌙', system: '🖥️' }[localStorage.getItem('nexus.theme') || 'system']; }
function boot() {
  const themeBtn = $('#theme'); themeBtn.textContent = themeIcon();
  themeBtn.onclick = () => {
    const order = ['system', 'light', 'dark']; const cur = localStorage.getItem('nexus.theme') || 'system';
    const next = order[(order.indexOf(cur) + 1) % 3]; localStorage.setItem('nexus.theme', next);
    const dark = next === 'dark' || (next === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light'; themeBtn.textContent = themeIcon(); toast('Theme: ' + next);
  };
  $('#new-chat').onclick = () => { state.convId = null; $('#chat-title').textContent = 'Nexus'; renderList(); renderMessages([]); $('#input').focus(); };
  $('#new-project').onclick = act(async () => { const n = prompt('Project folder name'); if (n) { await api('/projects', { method: 'POST', body: { name: n } }); loadConvs(); } });
  $('#model-btn').onclick = e => { e.stopPropagation(); if (!state.models.length) { openSection('models'); return; } $('#model-menu').classList.toggle('hidden'); };
  document.addEventListener('click', e => { if (!e.target.closest('.picker-wrap')) $('#model-menu').classList.add('hidden'); });
  const input = $('#input');
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
  input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 200) + 'px'; });
  $('#send').onclick = send;
  renderActivity();
  loadConvs().then(loadModels).catch(e => toast(e.message));
  renderMessages([]);
}
boot();
