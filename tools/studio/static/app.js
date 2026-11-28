// NXRemix Studio page. Plain DOM, no dependencies. Every string from the server goes in as text, never as HTML.
'use strict';
const $ = (s, r = document) => r.querySelector(s);
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== 'list') e[k] = v;
    else e.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
}
const S = { game: null, info: null, tab: 'textures', tex: { f: {}, list: [], sel: null, data: null }, sh: { data: null, set: null, changes: {}, all: false, replay: null }, rep: { data: null, group: null, sel: null } };

async function api(path, opts) {
  const o = opts ? { method: opts.method || 'POST', headers: { 'Content-Type': 'application/json' }, body: opts.body ? JSON.stringify(opts.body) : undefined } : undefined;
  const r = await fetch(path, o);
  const j = await r.json().catch(() => ({ error: 'the server sent no JSON' }));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
const G = () => '/api/games/' + encodeURIComponent(S.game);
function toast(msg, err) { const t = $('#toast'); t.textContent = msg; t.className = err ? 'err' : ''; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), err ? 6000 : 2500); }
const fail = e => toast(e.message || String(e), true);
function modal(...kids) { $('#modal-body').replaceChildren(...kids); $('#modal').hidden = false; }
$('#modal').addEventListener('click', e => { if (e.target.id === 'modal' || e.target.classList.contains('x')) $('#modal').hidden = true; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') $('#modal').hidden = true; });
function tip(el, text) {
  el.addEventListener('mousemove', e => { const t = $('#tip'); t.textContent = text(); t.hidden = false; t.style.left = Math.min(e.clientX + 12, innerWidth - 220) + 'px'; t.style.top = e.clientY + 14 + 'px'; });
  el.addEventListener('mouseleave', () => ($('#tip').hidden = true));
}
function diffView(text) {
  const pre = h('pre');
  for (const line of text.split('\n')) pre.append(h('span', { class: line.startsWith('@@') ? 'hunk' : line.startsWith('+') ? 'add' : line.startsWith('-') ? 'del' : '' }, line + '\n'));
  return pre;
}
const fmt = (v, d = 2) => (v == null ? '–' : Number(v).toFixed(d));
const sizeText = s => (s ? s[0] + '×' + s[1] : '–');
const badge = c => h('span', { class: 'badge ' + (c || 'none') }, c || 'UNCLASSIFIED');

// ---- textures ---------------------------------------------------------------------------------------------------
const thumbUrl = (hash, kind, size) => `${G()}/thumb?hash=${hash}&kind=${kind}&size=${size}` + (S.tex.data && S.tex.data.cache ? '&cache=' + encodeURIComponent(S.tex.data.cache) : '');

async function loadTextures() {
  const f = S.tex.f, p = new URLSearchParams();
  for (const k of ['class', 'skip', 'q', 'cache', 'staged', 'folder', 'maps']) if (f[k] != null && f[k] !== '') p.set(k, f[k]);
  const d = (S.tex.data = await api(`${G()}/textures?${p}`));
  S.tex.list = d.textures;
  drawFilters(); drawGrid();
  if (S.tex.sel) select(S.tex.sel, true);
}

function drawFilters() {
  const d = S.tex.data, f = S.tex.f, fc = d.facets;
  const chip = (label, n, on, click, cls) => h('button', { class: 'chip' + (on ? ' on' : ''), onclick: click }, h('span', null, cls ? h('i', { class: 'dot ' + cls }) : null, label), h('span', { class: 'n' }, n));
  const set = (k, v) => () => { S.tex.f[k] = f[k] === v ? null : v; loadTextures().catch(fail); };
  const sel = (key, options, label) => h('select', { 'aria-label': label, onchange: e => { S.tex.f[key] = e.target.value; loadTextures().catch(fail); } }, options.map(([v, t]) => h('option', { value: v, selected: (f[key] || (key === 'cache' ? d.cache : '') || '') === v }, t)));
  $('#tex-filters').replaceChildren(
    h('h3', null, 'Class'),
    chip('All', fc.total, !f.class, () => { S.tex.f.class = null; loadTextures().catch(fail); }),
    ...d.classes.map(c => chip(c, fc.classes[c] || 0, f.class === c, set('class', c), c)),
    chip('Unclassified', fc.unclassified, f.class === 'UNCLASSIFIED', set('class', 'UNCLASSIFIED'), 'none'),
    h('h3', null, 'State'),
    chip('skip: true', fc.skip, f.skip === 'true', set('skip', 'true')),
    chip('not skipped', fc.total - fc.skip, f.skip === 'false', set('skip', 'false')),
    chip('has PBR maps', fc.with_maps, f.maps === 'true', set('maps', 'true')),
    chip('staged edits', fc.staged, f.staged === 'true', set('staged', 'true')),
    h('h3', null, 'PBR cache'), sel('cache', d.caches.length ? d.caches.map(c => [c, c]) : [['', 'none found']], 'PBR cache'),
    h('h3', null, 'Dump folder'), sel('folder', [['', 'any'], ...d.folders.map(c => [c, c.replace(/^texdump_?/, '') || 'texdump'])], 'Dump folder'));
  if (!f.cache && d.cache) S.tex.f.cache = d.cache;
  const u = $('#tex-unclassified'), on = f.class === 'UNCLASSIFIED';
  u.hidden = !fc.unclassified && !on; u.textContent = on ? 'Show all textures' : `Unclassified (${fc.unclassified})`; u.classList.toggle('on', on);
  u.title = 'Dumped textures that have no entry in the rules yet';
  u.onclick = () => { S.tex.f = on ? { cache: f.cache } : { cache: f.cache, class: 'UNCLASSIFIED' }; $('#tex-q').value = ''; loadTextures().catch(fail); };
}

function drawGrid() {
  const list = S.tex.list;
  $('#tex-count').textContent = `${list.length} of ${S.tex.data.facets.total} textures`;
  const grid = $('#tex-grid');
  if (!list.length) return grid.replaceChildren(h('div', { class: 'empty' }, S.info && !S.info.work_found ? `The work folder was not found: ${S.info.work}` : 'No texture matches.'));
  grid.replaceChildren(...list.map(t => h('button', { class: 'tile' + (t.skip ? ' skip' : '') + (t.hash === S.tex.sel ? ' sel' : ''), 'data-hash': t.hash, onclick: () => select(t.hash) },
    h('div', { class: 'im' }, t.dump ? h('img', { loading: 'lazy', alt: '', src: thumbUrl(t.hash, 'stock', 256) }) : 'no dump'),
    t.skip ? h('span', { class: 'flag' }, 'SKIP') : null, t.staged ? h('span', { class: 'flag staged' }, 'STAGED') : null,
    h('div', { class: 'cap' }, badge(t.class), h('span', { class: 'mono muted' }, t.hash.slice(0, 8)), h('span', { class: 'spacer' }), h('span', { class: 'faint' }, t.size ? t.size[0] : '')))));
}

async function edit(hash, set, unset) {
  try {
    const info = await api(`${G()}/rules`, { body: { hash, set: set || {}, unset: unset || [] } });
    drawStage(info); await loadTextures();
  } catch (e) { fail(e); }
}

async function select(hash, quiet) {
  S.tex.sel = hash;
  document.querySelectorAll('.tile.sel').forEach(e => e.classList.remove('sel'));
  const tile = $(`.tile[data-hash="${hash}"]`); if (tile) tile.classList.add('sel');
  let t;
  try { t = await api(`${G()}/textures/${hash}`); } catch (e) { if (!quiet) fail(e); return; }
  const d = S.tex.data, cache = d.cache, maps = (t.caches[cache] || {}).maps || [];
  const fig = (label, kind, has, note) => h('figure', { onclick: has ? () => modal(h('h3', null, `${label} · ${hash}`), h('img', { class: 'big', src: thumbUrl(hash, kind, 1024) })) : null },
    has ? h('img', { loading: 'lazy', alt: label, src: thumbUrl(hash, kind, 512) }) : h('div', { class: 'none' }, 'none'), h('figcaption', null, h('span', null, label), h('span', null, note || '')));
  const num = (key, label, hint) => {
    const [lo, hi] = d.rule_keys[key], v = t.rule[key], step = hi <= 0.5 ? 0.001 : 0.05;
    const range = h('input', { type: 'range', min: lo, max: hi, step, value: v ?? lo }), box = h('input', { type: 'number', min: lo, max: hi, step, value: v ?? '', placeholder: 'unset' });
    range.oninput = () => (box.value = range.value);
    range.onchange = () => edit(hash, { [key]: Number(range.value) });
    box.onchange = () => (box.value === '' ? edit(hash, null, [key]) : edit(hash, { [key]: Number(box.value) }));
    return h('div', { class: 'row' + (v != null ? ' changed' : ''), title: hint }, h('label', null, label), range, box, h('button', { class: 'reset', title: 'unset', onclick: () => edit(hash, null, [key]) }, '×'));
  };
  const note = h('input', { type: 'text', value: t.rule.note || '', placeholder: 'note', onchange: e => (e.target.value.trim() ? edit(hash, { note: e.target.value.trim() }) : edit(hash, null, ['note'])) });
  const other = Object.entries(t.rule).filter(([k]) => !(k in d.rule_keys));
  $('#tex-inspector').replaceChildren(
    h('div', { class: 'head' }, h('div', { class: 'mono' }, hash, ' ', h('button', { class: 'btn small', onclick: () => navigator.clipboard.writeText(hash).then(() => toast('hash copied')) }, 'copy')),
      h('dl', { class: 'kv' }, h('dt', null, 'Class'), h('dd', null, badge(t.class), ' ', h('span', { class: 'muted' }, t.source ? `source: ${t.source}` : '')),
        h('dt', null, 'Stock size'), h('dd', null, sizeText(t.size)),
        h('dt', null, 'Remastered'), h('dd', null, t.caches[cache] ? `${sizeText(t.caches[cache].out_size)} · ${t.caches[cache].pbr || 'maps: ' + maps.join(', ')}` : `no maps in ${cache || 'any cache'}`),
        h('dt', null, 'In caches'), h('dd', null, Object.keys(t.caches).join(', ') || '–'),
        h('dt', null, 'Dump folders'), h('dd', null, t.folders.map(f => f.replace(/^texdump_?/, '') || 'texdump').join(', ') || '–'),
        other.length ? [h('dt', null, 'Other rules'), h('dd', { class: 'mono' }, other.map(([k, v]) => `${k}: ${v}`).join(', '))] : null)),
    h('div', { class: 'sect' }, h('h3', null, `Stock vs PBR (${cache || 'no cache'})`),
      h('div', { class: 'maps' }, fig('Stock', 'stock', t.dump, sizeText(t.size)), fig('Albedo', 'albedo', maps.includes('albedo'), sizeText((t.caches[cache] || {}).out_size)),
        fig('Normal', 'normal', maps.includes('normal')), fig('Roughness', 'rough', maps.includes('rough')), fig('Height (normal α)', 'height', maps.includes('normal')))),
    h('div', { class: 'sect' }, h('h3', null, 'Re-classify'), h('div', { class: 'seg' }, d.classes.map(c => h('button', { class: 'btn' + (t.class === c ? ' on' : ''), onclick: () => t.class !== c && edit(hash, { class: c }) }, c))),
      h('h3', null, 'Build'), h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: t.skip, disabled: !t.class, onchange: e => edit(hash, { skip: e.target.checked }) }), 'skip: true (no replacement maps are built)'),
      t.class ? [num('relief', 'relief (depth)', 'Per-texture parallax depth: scales the height stored in the normal map\'s alpha when the cache is built (build_pbr_cache). 1 = as generated, 0 = flat.'), num('normal_strength', 'normal_strength', 'Strength of the generated normal map (build_pbr_cache).'),
        h('div', { class: 'row' }, h('label', null, 'note'), note, h('span'), h('span'))] : h('p', { class: 'muted' }, 'Pick a class first: an entry needs one.'),
      t.staged ? h('p', null, h('span', { class: 'pill acc' }, 'staged'), ' was: ', h('code', null, t.base ? JSON.stringify(t.base) : 'no entry'), ' ', h('button', { class: 'btn small danger', onclick: () => revert(hash) }, 'revert')) : null));
}

async function revert(hash) {
  try { drawStage(await api(`${G()}/rules` + (hash ? '?hash=' + hash : ''), { method: 'DELETE' })); await loadTextures(); } catch (e) { fail(e); }
}

function drawStage(info) {
  const bar = $('#stagebar');
  if (!info.count) return bar.replaceChildren(h('span', { class: 'muted' }, 'No staged edits. Changes here are written to a staged copy of the rules, never to the recipe.'));
  bar.replaceChildren(h('b', null, `${info.count} staged edit${info.count > 1 ? 's' : ''}`), h('span', { class: 'muted mono' }, info.staged),
    h('span', { class: 'spacer' }),
    h('button', { id: 'stage-diff', class: 'btn', onclick: () => modal(h('h3', null, 'Staged rules diff'), h('p', { class: 'muted' }, 'Apply it from the repository root when you are happy with it:'), h('p', null, h('code', null, info.apply)), diffView(info.diff)) }, 'View diff'),
    h('button', { class: 'btn danger', onclick: () => confirm('Discard every staged texture edit?') && revert(null) }, 'Discard all'));
}

// ---- shaders ----------------------------------------------------------------------------------------------------
function changed(pid, def) { return S.sh.changes[pid] && def in S.sh.changes[pid]; }
function setChange(p, t, value) {
  const c = (S.sh.changes[p.id] = S.sh.changes[p.id] || {});
  if (value == null || String(value) === t.value || (t.kind === 'number' && Number(value) === t.number)) delete c[t.define]; else c[t.define] = String(value);
  if (!Object.keys(c).length) delete S.sh.changes[p.id];
  drawSide();
}

function tunableRow(p, t) {
  const cur = () => (changed(p.id, t.define) ? S.sh.changes[p.id][t.define] : t.value);
  const row = h('div', { class: 'row' + (changed(p.id, t.define) ? ' changed' : ''), title: t.comment + (t.default != null ? `\nmodule default: ${t.default}` : '') });
  const label = h('label', null, t.label || t.define.replace(/^NXR_/, '').toLowerCase(), h('small', null, t.define + (t.param ? ` (params.${t.param})` : '')));
  const mark = () => row.classList.toggle('changed', changed(p.id, t.define));
  let ctl, box;
  if (t.kind === 'number') {
    const v = Number(cur()), max = Math.max(t.max, v), min = Math.min(t.min, v);
    ctl = h('input', { type: 'range', min, max, step: t.integer ? 1 : t.step, value: v });
    box = h('input', { type: 'number', step: t.integer ? 1 : t.step, value: cur() });
    const put = val => { const s = t.integer ? String(Math.round(Number(val))) : String(val).includes('.') || String(val).includes('e') ? String(val) : val + '.0'; setChange(p, t, s); mark(); };
    ctl.oninput = () => { box.value = ctl.value; }; ctl.onchange = () => put(ctl.value);
    box.onchange = () => { if (box.value === '' || isNaN(Number(box.value))) { box.value = cur(); return; } ctl.value = box.value; put(box.value); };
  } else {
    ctl = h('span', { class: 'faint' }, t.kind === 'vector' ? 'vector' : 'expression (read-only)');
    box = h('input', { type: 'text', value: cur(), disabled: t.kind !== 'vector', onchange: () => { if (!/^float[234]\(\s*[-+0-9.eE]+(\s*,\s*[-+0-9.eE]+){1,3}\s*\)$/.test(box.value.trim())) { toast('use floatN(a, b, ...) with numbers', true); box.value = cur(); return; } setChange(p, t, box.value.trim()); mark(); } });
  }
  const reset = h('button', { class: 'reset', title: `back to ${t.value}`, onclick: () => { setChange(p, t, null); box.value = t.value; if (ctl.type === 'range') ctl.value = t.number; mark(); } }, '↺');
  row.append(label, ctl, box, reset);
  return row;
}

function drawShaders() {
  const d = S.sh.data;
  if (!S.sh.set || !d.sets[S.sh.set]) S.sh.set = Object.keys(d.sets).pop();
  $('#sh-set').replaceChildren(...Object.keys(d.sets).map(n => h('option', { value: n, selected: n === S.sh.set }, `${n} (${d.sets[n].length})`)));
  const ids = d.sets[S.sh.set], patches = ids.map(id => d.patches.find(p => p.id === id)).filter(Boolean);
  $('#sh-info').textContent = `${patches.length} patch${patches.length === 1 ? '' : 'es'} · ${d.patches_file.split('/').slice(-2).join('/')}`;
  if (!patches.length) $('#sh-patches').replaceChildren(h('div', { class: 'empty' }, 'This set has no patches: the game\'s own shaders.'));
  else $('#sh-patches').replaceChildren(...patches.map(p => {
    const show = p.tunables.filter(t => S.sh.all || t.label || t.set_by_recipe || changed(p.id, t.define));
    show.sort((a, b) => !!b.label - !!a.label);
    return h('details', { class: 'patch', open: true }, h('summary', null, h('b', null, p.id), h('span', { class: 'pill' }, p.patcher), p.modules.map(m => h('span', { class: 'pill' }, m)), p.needs_host ? h('span', { class: 'pill', title: p.needs_host }, 'needs hook host') : null, h('span', { class: 'spacer' }), h('span', { class: 'muted' }, `${show.length} of ${p.tunables.length} tunables`)),
      h('div', { class: 'what' }, p.what), h('div', { class: 'body' }, show.length ? show.map(t => tunableRow(p, t)) : h('span', { class: 'muted' }, 'No tunables.')));
  }));
  drawSide();
}

function drawSide() {
  const d = S.sh.data, ids = d.sets[S.sh.set] || [], rows = [];
  for (const [pid, defs] of Object.entries(S.sh.changes)) for (const [k, v] of Object.entries(defs)) {
    const t = (d.patches.find(p => p.id === pid) || { tunables: [] }).tunables.find(x => x.define === k);
    rows.push(h('li', null, h('b', null, pid), k, h('span', { class: 'from' }, t ? t.value : '?'), '→', h('span', null, v), ids.includes(pid) ? null : h('span', { class: 'pill' }, 'not in this set')));
  }
  const n = rows.length, name = h('input', { type: 'text', placeholder: 'preset name, e.g. warm-evening', value: S.sh.name || '', oninput: e => (S.sh.name = e.target.value) });
  const patchers = new Set(ids.map(id => (d.patches.find(p => p.id === id) || {}).patcher));
  const usable = Object.entries(d.harnesses).filter(([, v]) => v.patchers.some(p => patchers.has(p)));
  const hsel = h('select', { 'aria-label': 'Harness', onchange: e => { S.sh.harness = e.target.value; drawSide(); } }, usable.map(([k, v]) => h('option', { value: k, selected: k === S.sh.harness, title: v.what }, k)));
  if (!usable.some(([k]) => k === S.sh.harness)) S.sh.harness = (usable.find(([k]) => k === 'composite') || usable[0] || [null])[0];
  hsel.value = S.sh.harness || '';
  const ssel = h('select', { 'aria-label': 'Size', onchange: e => (S.sh.size = e.target.value) }, ['1080p', '1440p', '1800p', '4k'].map(s => h('option', { value: s, selected: s === (S.sh.size || '1440p') }, s)));
  const canCap = !!(d.harnesses[S.sh.harness] || {}).capture, caps = S.sh.captures || [];
  const csel = h('select', { id: 'sh-capture', 'aria-label': 'Input frame', onchange: e => { S.sh.capture = e.target.value; drawSide(); } }, h('option', { value: '' }, 'synthetic test card'),
    caps.map(c => h('option', { value: c.path, selected: c.path === S.sh.capture }, c.path.replace(/^captures\//, '') + (c.size ? ` (${c.size[0]}×${c.size[1]})` : ''))));
  const curve = h('select', { 'aria-label': 'Frame curve', title: 'agx: the frame came from a remix run, AgX is inverted to get HDR back. linear: a stock frame, taken as it is (a look preview only).', onchange: e => (S.sh.curve = e.target.value) },
    [['agx', 'AgX frame'], ['linear', 'stock frame']].map(([v, t]) => h('option', { value: v, selected: v === (S.sh.curve || 'agx') }, t)));
  const run = h('button', { id: 'sh-replay', class: 'btn primary', disabled: !usable.length, onclick: async () => {
    run.disabled = true; run.textContent = 'Replaying…';
    const cap = canCap && S.sh.capture ? { capture: S.sh.capture, curve: S.sh.curve || 'agx' } : {};
    try { S.sh.replay = await api(`${G()}/replay`, { body: { harness: S.sh.harness, set: S.sh.set, changes: S.sh.changes, size: S.sh.size || '1440p', ...cap } }); } catch (e) { fail(e); }
    drawSide();
  } }, 'Replay offline');
  const r = S.sh.replay;
  $('#sh-side').replaceChildren(
    h('div', { class: 'sect' }, h('h3', null, `Changes (${n})`), n ? h('ul', { class: 'changes' }, rows) : h('p', { class: 'muted' }, 'Move a slider. Values start at what the recipe sets, or the module\'s default.'),
      n ? h('button', { class: 'btn small danger', onclick: () => { S.sh.changes = {}; drawShaders(); } }, 'Reset all') : null),
    h('div', { class: 'sect' }, h('h3', null, 'Offline preview'), h('p', { class: 'muted' }, 'Draws the module on a synthetic test card with the Metal replayer and times the pass. No game is started; one short run at a time.'),
      h('div', { class: 'seg' }, hsel, ssel, run),
      canCap && caps.length ? h('div', { class: 'seg', style: 'margin-top:6px' }, csel, S.sh.capture ? curve : null) : h('p', { class: 'faint' }, canCap ? 'No PNG under the work folder\'s captures/.' : 'A captured frame can be used with agx_hdr and sun_post.'),
      r ? [h('div', { class: 'replay' + (r.results.length < 2 ? ' one' : '') }, r.results.map(x => h('figure', { onclick: () => modal(h('h3', null, `${r.harness} · ${x.variant} · ${x.width}×${x.height}`), h('img', { class: 'big', src: x.file })) },
        h('img', { src: x.file, alt: x.variant }), h('figcaption', null, h('span', null, x.variant), h('b', null, `${fmt(x.gpu_ms.min)} ms`))))),
        h('p', { class: 'muted' }, `${r.harness} at ${r.size} on ${r.device}: GPU time of the one pass (minimum of ${r.results[0].frames} frames). ` + (r.input ? `Input ${r.input.png}: ${r.input.how}. ` : '') + (r.note || ''))] : null),
    h('div', { class: 'sect' }, h('h3', null, 'Export preset'), h('p', { class: 'muted' }, 'Writes the recipe\'s shader_patches.json with these values, and a diff, to the stage folder. The recipe is not touched.'),
      h('div', { class: 'seg' }, name, h('button', { id: 'sh-export', class: 'btn primary', disabled: !n, onclick: exportPreset }, 'Export')), h('div', { id: 'presets' })));
  drawPresets();
}

async function exportPreset() {
  try {
    const p = await api(`${G()}/presets`, { body: { name: (S.sh.name || '').trim(), set: S.sh.set, changes: S.sh.changes } });
    toast(`preset ${p.name} written`);
    modal(h('h3', null, `Preset ${p.name}`), h('p', null, 'Folder: ', h('code', null, p.folder)), h('p', { class: 'muted' }, 'To use it, from the repository root:'), ...p.apply.map(c => h('p', null, h('code', null, c))),
      p.not_in_set.length ? h('p', { class: 'muted' }, `Not in set ${p.set}: ${p.not_in_set.join(', ')}`) : null, diffView(p.diff_text));
    drawPresets();
  } catch (e) { fail(e); }
}

async function drawPresets() {
  const box = $('#presets'); if (!box) return;
  try {
    const { presets } = await api(`${G()}/presets`);
    box.replaceChildren(...(presets.length ? [h('h3', null, 'Exported')] : []), ...presets.map(p => h('p', null, h('b', null, p.name), ' ', h('span', { class: 'muted' }, `${p.set} · ${p.created} · ${Object.values(p.changes).reduce((a, c) => a + Object.keys(c).length, 0)} value(s) `),
      h('button', { class: 'btn small', onclick: () => { S.sh.changes = JSON.parse(JSON.stringify(p.changes)); S.sh.set = p.set; S.sh.name = p.name; drawShaders(); } }, 'load'))));
  } catch (e) { /* the list is a convenience */ }
}

// ---- showcase ---------------------------------------------------------------------------------------------------
function histogram(hist) {
  const W = 520, H = 190, L = 34, B = 22, T = 8, n = hist.stock.length, max = Math.max(...hist.stock, ...hist.candidate, 1), bw = (W - L - 6) / n, ns = 'http://www.w3.org/2000/svg';
  const el = (tag, a, text) => { const e = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(a)) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
  const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': 'Luma histogram, 16 bins, stock and candidate' });
  const top = Math.ceil(max / 5) * 5, y = v => T + (H - T - B) * (1 - v / top);
  for (let g = 0; g <= top; g += top / 5 >= 5 ? Math.round(top / 5 / 5) * 5 || 5 : Math.max(1, Math.round(top / 5))) { svg.append(el('line', { class: 'gridline', x1: L, x2: W, y1: y(g), y2: y(g) }), el('text', { x: L - 5, y: y(g) + 3, 'text-anchor': 'end' }, g + '%')); }
  hist.stock.forEach((s, i) => {
    const c = hist.candidate[i], x = L + i * bw + 2, w = (bw - 6) / 2;
    [[s, 'var(--s1)', 0, 'stock'], [c, 'var(--s2)', w + 2, 'candidate']].forEach(([v, fill, dx]) => {
      const hgt = Math.max(H - B - y(v), 0.5), r = Math.min(3, hgt);
      svg.append(el('path', { class: 'bar', fill, d: `M${x + dx},${H - B} v${-(hgt - r)} q0,${-r} ${r},${-r} h${w - 2 * r} q${r},0 ${r},${r} v${hgt - r} z` }));
    });
    const hit = el('rect', { x: L + i * bw, y: T, width: bw, height: H - T - B, fill: 'transparent' });
    tip(hit, () => `luma ${i * 16}–${i * 16 + 15}\nstock      ${s.toFixed(2)}%\ncandidate  ${c.toFixed(2)}%`);
    svg.append(hit);
    if (i % 2 === 0) svg.append(el('text', { x: L + i * bw + bw / 2, y: H - 7, 'text-anchor': 'middle' }, i * 16));
  });
  return h('div', null, h('div', { class: 'legend' }, h('span', null, h('i', { style: 'background:var(--s1)' }), 'stock'), h('span', null, h('i', { style: 'background:var(--s2)' }), 'candidate'), h('span', { class: 'faint' }, '% of 3D pixels per 16 luma levels')), svg);
}

function criticDetail(c) {
  const t = c.tone || {}, keys = ['mean_luma', 'p01', 'p05', 'p50', 'p95', 'p99', 'crush_pct', 'clip_pct', 'channel_clip_pct'];
  return h('div', { class: 'detail' },
    h('div', null, h('h3', null, `${c.name} · tone`), c.hist16 ? histogram(c.hist16) : h('p', { class: 'muted' }, 'no histogram in this result'),
      t.stock ? h('table', null, h('tr', null, h('th', null, ''), keys.map(k => h('th', { class: 'num' }, k.replace('_pct', ' %')))),
        ['stock', 'candidate', 'delta'].filter(r => t[r]).map(r => h('tr', null, h('td', null, r), keys.map(k => h('td', { class: 'num' }, t[r][k] == null ? '–' : Number(t[r][k]).toFixed(k.includes('pct') || k === 'mean_luma' ? 2 : 0)))))) : null),
    h('div', null, h('h3', null, 'HUD gate'), h('p', null, h('span', { class: 'verdict ' + c.verdict }, (c.verdict === 'PASS' ? '✓ ' : '✕ ') + c.verdict), ' ', c.strict_ui ? `strict, tolerance ${c.ui_tolerance}` : 'not strict',
      c.ui_pixels != null ? ` · ${c.ui_changed_pixels} of ${c.ui_pixels.toLocaleString()} HUD pixels changed, max difference ${c.ui_max_diff}` : ''),
      c.reasons.length ? h('ul', null, c.reasons.map(r => h('li', null, r))) : null,
      c.ui_boxes.filter(b => b.changed_pixels).length ? h('p', { class: 'muted' }, 'Boxes that changed: ' + c.ui_boxes.filter(b => b.changed_pixels).map(b => `${b.name} (${b.changed_pixels} px, max ${b.max_diff})`).join(', ')) : null,
      h('p', { class: 'muted' }, `${(c.inputs.stock || '?')} vs ${(c.inputs.candidate || '?')} at ${sizeText(c.compared_at)} · mask ${(c.inputs.mask || '–')}`), h('p', { class: 'mono muted' }, c.path),
      c.sheet ? h('img', { class: 'sheet', loading: 'lazy', src: c.sheet, alt: 'comparison sheet', onclick: () => modal(h('img', { class: 'big', src: c.sheet })) }) : null));
}

function mdTable(t) {
  return h('div', { class: 'block' }, h('h2', null, t.title || 'Table', ' ', h('span', { class: 'pill' }, t.source)), h('div', { class: 'scroll' }, h('table', null, h('tr', null, t.header.map(c => h('th', null, c.replace(/\*\*|`/g, '')))), t.rows.map(r => h('tr', null, r.map(c => h('td', null, c.replace(/\*\*|`/g, ''))))))));
}

async function showProf(run, box) {
  box.replaceChildren(h('p', { class: 'muted' }, 'Reading the log…'));
  try {
    const p = await api(`${G()}/gpuprof?run=${encodeURIComponent(run)}`);
    if (!p.frames) return box.replaceChildren(h('p', { class: 'muted' }, 'No profiled frame in this log.'));
    box.replaceChildren(h('p', null, h('b', null, `${fmt(p.render_ms)} ms`), ` render + ${fmt(p.compute_ms)} ms compute / copy per frame (median of the later ${p.steady_frames} of ${p.frames} profiled frames; first start to last end ${fmt(p.span_ms)} ms)`),
      h('p', { class: 'mono muted' }, Object.entries(p.env).map(([k, v]) => `${k}=${v.split('/').slice(-3).join('/')}`).join('  ')),
      h('div', { class: 'scroll' }, h('table', null, h('tr', null, ['GPU ms', 'pass', 'target', 'colors / depth', 'draws', 'formats', 'frames'].map((c, i) => h('th', { class: i === 0 ? 'num' : '' }, c))),
        p.passes.map(r => h('tr', null, h('td', { class: 'num' }, r.ms.toFixed(3)), h('td', null, `${r.kind} #${r.nth}`), h('td', null, r.size || '–'), h('td', null, r.colors ? `${r.colors} / ${r.depth}` : '–'), h('td', null, r.draws ?? '–'), h('td', null, r.fmt || '–'), h('td', null, r.in_frames))))),
      p.other_passes ? h('p', { class: 'muted' }, `${p.other_passes} cheaper passes not shown.`) : null);
  } catch (e) { box.replaceChildren(h('p', { class: 'muted' }, e.message)); }
}

function drawReports() {
  const d = S.rep.data, s = d.summary, groups = [...new Set(d.critics.map(c => c.group))];
  if (!S.rep.group || !groups.includes(S.rep.group)) S.rep.group = groups.includes('report/final') ? 'report/final' : groups[groups.length - 1];
  const stat = (v, l, sub, cls) => h('div', { class: 'stat' }, h('div', { class: 'v ' + (cls || '') }, v), h('div', { class: 'l' }, l), sub ? h('div', { class: 's' }, sub) : null);
  const list = d.critics.filter(c => c.group === S.rep.group);
  const detail = h('div');
  const rows = list.map(c => {
    const tr = h('tr', { class: 'click' + (S.rep.sel === c.path ? ' sel' : ''), onclick: () => { S.rep.sel = S.rep.sel === c.path ? null : c.path; drawReports(); } },
      h('td', null, c.name), h('td', null, h('span', { class: 'verdict ' + c.verdict }, (c.verdict === 'PASS' ? '✓ ' : '✕ ') + c.verdict)),
      h('td', null, c.strict_ui ? `strict · tol ${c.ui_tolerance}` : '–'),
      h('td', { class: 'num' }, c.ui_changed_pixels == null ? '–' : h('span', { class: c.ui_changed_pixels === 0 ? 'zero' : 'nonzero' }, c.ui_changed_pixels === 0 ? '0 px' : `${c.ui_changed_pixels.toLocaleString()} px`)),
      h('td', { class: 'num' }, c.ui_max_diff ?? '–'), h('td', { class: 'num' }, fmt(c.psnr_db, 1)), h('td', { class: 'num' }, fmt(c.mean_luma_delta, 1)), h('td', { class: 'num' }, fmt(c.hf_ratio)), h('td', { class: 'num' }, fmt(c.hist_emd, 1)));
    return tr;
  });
  const sel = list.find(c => c.path === S.rep.sel);
  if (sel) detail.append(criticDetail(sel));
  const profBox = h('div');
  $('#rep').replaceChildren(
    h('div', { class: 'tiles' },
      stat(s.strict ? `${s.strict_zero} / ${s.strict}` : '–', 'strict HUD gates at 0 changed pixels', 'every strict run on record, including the ones that found a fault'),
      stat(s.pass, 'critic results: PASS', null, s.pass ? '' : 'muted'), stat(s.fail, 'critic results: FAIL', 'kept as the record of what the gate caught'),
      stat(s.galleries, 'showcase galleries'), stat(d.gpuprof_runs.length, 'runs with per-pass GPU profiles')),
    h('div', { class: 'block' }, h('h2', null, 'Showcase galleries'), d.galleries.length ? h('div', { class: 'cards' }, d.galleries.map(g => h('a', { class: 'card', href: g.url, target: '_blank', rel: 'noopener' }, h('b', null, g.name), h('span', { class: 'muted' }, `${g.title} · ${g.images} images · ${new Date(g.mtime * 1000).toLocaleDateString()}`)))) : h('p', { class: 'muted' }, 'No report/…/index.html in the work folder.')),
    h('div', { class: 'block' }, h('h2', null, 'Critic results'),
      groups.length ? [h('div', { class: 'groupsel' }, h('span', { class: 'muted' }, 'Folder'), groups.map(g => h('button', { class: 'btn small' + (g === S.rep.group ? ' on' : ''), onclick: () => { S.rep.group = g; S.rep.sel = null; drawReports(); } }, `${g.replace(/^report\/?/, '') || 'report'} (${d.critics.filter(c => c.group === g).length})`))),
        h('div', { class: 'scroll' }, h('table', null, h('tr', null, ['result', 'gate', 'UI mode', 'HUD changed', 'HUD max diff', 'PSNR dB', 'luma Δ', 'detail ×', 'tone shift'].map((c, i) => h('th', { class: i > 2 ? 'num' : '' }, c))), rows)), detail,
        sel ? null : h('p', { class: 'muted' }, 'Select a row for its tone histogram, HUD boxes and comparison sheet.')] : h('p', { class: 'muted' }, 'No critic JSON under report/.')),
    h('div', { class: 'block' }, h('h2', null, 'Per-pass GPU time (DM_NVN_GPUPROF runs)'), d.gpuprof_runs.length ? [h('div', { class: 'groupsel' }, d.gpuprof_runs.map(r => h('button', { class: 'btn small', onclick: e => { e.target.parentNode.querySelectorAll('.on').forEach(b => b.classList.remove('on')); e.target.classList.add('on'); showProf(r, profBox); } }, r))), profBox] : h('p', { class: 'muted' }, 'No run was started with DM_NVN_GPUPROF.')),
    d.replays.length ? h('div', { class: 'block' }, h('h2', null, 'Offline replays (tools/metal_replay)'), h('div', { class: 'scroll' }, h('table', null, h('tr', null, ['sweep', 'variant', 'size', 'min ms', 'median ms'].map((c, i) => h('th', { class: i > 2 ? 'num' : '' }, c))),
      d.replays.flatMap(r => r.rows.map(x => h('tr', null, h('td', null, r.page ? h('a', { href: r.page, target: '_blank', rel: 'noopener', style: 'color:inherit' }, r.name) : r.name), h('td', null, x.variant), h('td', null, x.size), h('td', { class: 'num' }, fmt(x.min_ms, 3)), h('td', { class: 'num' }, fmt(x.median_ms, 3)))))))) : null,
    ...d.perf.map(mdTable));
}

// ---- shell ------------------------------------------------------------------------------------------------------
async function showTab(tab) {
  S.tab = tab;
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('on', t.id === tab));
  location.hash = `game=${S.game}&tab=${tab}`;
  try {
    if (tab === 'textures') { await loadTextures(); drawStage(await api(`${G()}/rules`)); }
    if (tab === 'shaders') { if (!S.sh.data) { S.sh.data = await api(`${G()}/shaders`); S.sh.captures = (await api(`${G()}/captures`)).captures; } drawShaders(); }
    if (tab === 'showcase') { S.rep.data = await api(`${G()}/reports`); drawReports(); }
  } catch (e) { fail(e); }
}

async function start() {
  const { games } = await api('/api/games'), want = new URLSearchParams(location.hash.slice(1));
  const ok = games.filter(g => !g.error);
  $('#game').replaceChildren(...games.map(g => h('option', { value: g.name, disabled: !!g.error }, g.title || g.name)));
  if (!ok.length) return $('main').replaceChildren(h('div', { class: 'empty' }, 'No recipe could be read.'));
  S.info = ok.find(g => g.name === want.get('game')) || ok[0]; S.game = S.info.name; $('#game').value = S.game;
  $('#game').onchange = e => { S.game = e.target.value; S.info = games.find(g => g.name === S.game); S.tex = { f: {}, list: [], sel: null, data: null }; S.sh = { data: null, set: null, changes: {}, all: false, replay: null }; S.rep = { data: null }; showTab(S.tab); };
  document.querySelectorAll('#tabs button').forEach(b => (b.onclick = () => showTab(b.dataset.tab)));
  let timer; $('#tex-q').oninput = e => { clearTimeout(timer); timer = setTimeout(() => { S.tex.f.q = e.target.value; loadTextures().catch(fail); }, 180); };
  $('#sh-set').onchange = e => { S.sh.set = e.target.value; S.sh.replay = null; drawShaders(); };
  $('#sh-all').onchange = e => { S.sh.all = e.target.checked; drawShaders(); };
  if (/^[0-9a-f]{16}$/.test(want.get('sel') || '')) S.tex.sel = want.get('sel');
  if (want.get('class')) S.tex.f.class = want.get('class');
  if (want.get('critic')) { S.rep.sel = want.get('critic'); S.rep.group = S.rep.sel.split('/').slice(0, -1).join('/'); }
  showTab(['textures', 'shaders', 'showcase'].includes(want.get('tab')) ? want.get('tab') : 'textures');
}
start().catch(fail);
