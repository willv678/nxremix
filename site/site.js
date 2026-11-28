(function () {
'use strict';
var D = JSON.parse(document.getElementById('data').textContent);
var NS = 'http://www.w3.org/2000/svg';
var CATS = ['shadow', 'gbuf', 'light', 'forward', 'chain', 'composite', 'ui', 'compute', 'other'];
var RES = ['1440p', '1800p', '4K'];
var PHASES = Object.keys(D.phases).map(Number).sort();

function $(sel, root) { return (root || document).querySelector(sel); }
function el(ns, tag, attrs, kids) {
  var n = ns ? document.createElementNS(NS, tag) : document.createElement(tag);
  for (var k in attrs || {}) {
    if (attrs[k] == null || attrs[k] === false) continue;
    if (k === 'text') n.textContent = attrs[k];
    else if (k === 'on') for (var ev in attrs.on) n.addEventListener(ev, attrs.on[ev]);
    else n.setAttribute(k, attrs[k]);
  }
  (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
  return n;
}
function h(tag, attrs, kids) { return el(false, tag, attrs, kids); }
function s(tag, attrs, kids) { return el(true, tag, attrs, kids); }
function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); return n; }
function ms(x) { return x.toFixed(1); }
function num(x) { return String(x).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
function press(node, fn) {
  node.addEventListener('click', fn);
  node.addEventListener('keydown', function (ev) {
    if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); fn(ev); }
  });
}
function chips(host, items, current, pick) {
  clear(host);
  items.forEach(function (it) {
    host.appendChild(h('button', {type: 'button', 'aria-pressed': String(it.id === current), text: it.label,
      on: {click: function () { pick(it.id); }}}));
  });
  host.hidden = items.length < 2 && !host.classList.contains('keep');
}

/* ------------------------------------------------------------ wipe slider */
function wipe(stage) {
  var p = 50, drag = false, labels = ['before', 'after'];
  function set(v) {
    p = Math.max(0, Math.min(100, v));
    stage.style.setProperty('--p', p + '%');
    stage.setAttribute('aria-valuenow', Math.round(p));
    stage.setAttribute('aria-valuetext', Math.round(p) + '% ' + labels[0] + ', ' + Math.round(100 - p) + '% ' + labels[1]);
  }
  function at(x) { var r = stage.getBoundingClientRect(); if (r.width > 0) set((x - r.left) / r.width * 100); }
  stage.addEventListener('pointerdown', function (ev) {
    drag = true; stage.setPointerCapture(ev.pointerId); stage.focus({preventScroll: true}); at(ev.clientX);
  });
  stage.addEventListener('pointermove', function (ev) { if (drag) at(ev.clientX); });
  ['pointerup', 'pointercancel'].forEach(function (t) { stage.addEventListener(t, function () { drag = false; }); });
  stage.addEventListener('keydown', function (ev) {
    var step = ev.shiftKey ? 10 : 2;
    if (ev.key === 'ArrowLeft') set(p - step);
    else if (ev.key === 'ArrowRight') set(p + step);
    else if (ev.key === 'Home') set(0);
    else if (ev.key === 'End') set(100);
    else return;
    ev.preventDefault();
  });
  set(50);
  return {set: set, labels: function (a, b) { labels = [a, b]; set(p); }};
}

/* ------------------------------------------------- two videos, one clock */
function sync(a, b, fps, n, onFrame) {
  /* a (the remastered side) is the clock; b follows and is re-seeked past half a frame of drift */
  var dur = n / fps, st = {playing: false, slow: false, frame: 0, k: 0, last: 0};
  function drift() { var d = b.currentTime - a.currentTime; return d > dur / 2 ? d - dur : (d < -dur / 2 ? d + dur : d); }
  function arm() {
    var id = ++st.k;
    var cb = function () { if (id === st.k) tick(); };
    if (a.requestVideoFrameCallback) a.requestVideoFrameCallback(cb); else requestAnimationFrame(cb);
  }
  function tick() {
    if (!st.playing) return;
    st.frame = Math.max(0, Math.min(n - 1, Math.floor(a.currentTime * fps + 1e-6)));
    onFrame(st);
    var now = performance.now();
    if (Math.abs(drift()) > 0.5 / fps && !a.seeking && !b.seeking && now - st.last > 250) { st.last = now; b.currentTime = a.currentTime; }
    arm();
  }
  function rate() { a.playbackRate = b.playbackRate = st.slow ? 0.5 : 1; }
  function pause() {
    st.playing = false; st.k++; a.pause(); b.pause();
    a.currentTime = b.currentTime = (st.frame + 0.5) / fps; onFrame(st);
  }
  function play() {
    st.playing = true; rate(); b.currentTime = a.currentTime;
    [a.play(), b.play()].forEach(function (pr) { if (pr && pr.catch) pr.catch(function () { if (st.playing) pause(); }); });
    onFrame(st); arm();
  }
  return {state: st, play: play, pause: pause,
    toggle: function () { if (st.playing) pause(); else play(); },
    slow: function () { st.slow = !st.slow; rate(); onFrame(st); },
    stop: function () { st.playing = false; st.k++; a.pause(); b.pause(); }};
}

/* ------------------------------------------------------------------- hero */
(function hero() {
  var stage = $('#hero-wipe');
  if (!D.scenes.length) { $('#compare').hidden = true; return; }
  var W = wipe(stage), names = [], by = {}, cur, mode = 'still', player = null;
  D.scenes.forEach(function (sc) { if (!by[sc.scene]) { by[sc.scene] = []; names.push(sc.scene); } by[sc.scene].push(sc); });
  cur = D.scenes.filter(function (x) { return x.id === D.hero; })[0] || D.scenes[0];
  var bPlay = $('#hero-play'), bSlow = $('#hero-slow'), fr = $('#hero-frame');

  function media() {
    if (player) { player.stop(); player = null; }
    [].slice.call(stage.querySelectorAll('img,video')).forEach(function (m) { m.remove(); });
    var first = stage.firstChild, v = cur.video, a, b;
    if (mode === 'video' && v) {
      var mk = function (side, cls) {
        var n = h('video', {'class': cls, poster: v['poster_' + side], preload: 'auto', 'aria-label': v[side + '_label']});
        n.muted = true; n.loop = true; n.playsInline = true; n.setAttribute('playsinline', '');
        v[side].forEach(function (src) { n.appendChild(h('source', {src: src, type: /\.webm$/.test(src) ? 'video/webm' : 'video/mp4'})); });
        return n;
      };
      b = mk('before', 'wipe-b'); a = mk('after', 'wipe-a');
      player = sync(a, b, v.fps, v.frames, function (st) {
        bPlay.textContent = st.playing ? 'Pause' : 'Play';
        bPlay.setAttribute('aria-pressed', String(st.playing));
        bSlow.setAttribute('aria-pressed', String(st.slow));
        fr.textContent = 'frame ' + (st.frame + 1) + ' / ' + v.frames + ' at ' + v.fps + ' fps';
      });
      stage.style.aspectRatio = v.width + '/' + v.height;
      fr.textContent = 'frame 1 / ' + v.frames + ' at ' + v.fps + ' fps';
      bPlay.textContent = 'Play'; bPlay.setAttribute('aria-pressed', 'false'); bSlow.setAttribute('aria-pressed', 'false');
    } else {
      b = h('img', {'class': 'wipe-b', src: cur.before, alt: cur.before_label, draggable: 'false'});
      a = h('img', {'class': 'wipe-a', src: cur.after, alt: cur.after_label, draggable: 'false'});
      stage.style.aspectRatio = cur.aspect[0] + '/' + cur.aspect[1];
    }
    stage.insertBefore(b, first); stage.insertBefore(a, first);
  }
  function render(keepMedia) {
    if (!cur.video) mode = 'still';
    var lb = mode === 'video' ? cur.video.before_label : cur.before_label;
    var la = mode === 'video' ? cur.video.after_label : cur.after_label;
    $('#hero-l').textContent = lb; $('#hero-r').textContent = la;
    W.labels(lb, la);
    stage.setAttribute('aria-label', 'Before and after wipe: ' + cur.scene + ', ' + lb + ' against ' + la);
    $('#hero-note').textContent = cur.note || '';
    chips($('#hero-scenes'), names.map(function (n) { return {id: n, label: n}; }), cur.scene, function (n) { cur = by[n][0]; render(); });
    chips($('#hero-pairs'), by[cur.scene].map(function (x) { return {id: x.id, label: 'vs ' + x.before_label}; }), cur.id,
      function (id) { cur = by[cur.scene].filter(function (x) { return x.id === id; })[0]; render(); });
    $('#hero-mode').hidden = !cur.video;
    [].forEach.call($('#hero-mode').children, function (bn) { bn.setAttribute('aria-pressed', String(bn.dataset.mode === mode)); });
    $('#hero-transport').hidden = mode !== 'video';
    if (!keepMedia) media();
    var crops = clear($('#hero-crops'));
    cur.crops.forEach(function (c) {
      var side = function (src, label) { return h('div', {}, [h('img', {src: src, loading: 'lazy', alt: label + ': ' + c.label}), h('b', {text: label})]); };
      crops.appendChild(h('figure', {'class': 'crop'}, [h('figcaption', {text: 'Detail: ' + c.label}),
        h('div', {'class': 'pair'}, [side(c.before, cur.before_label), side(c.after, cur.after_label)])]));
    });
  }
  [].forEach.call($('#hero-mode').children, function (bn) {
    bn.addEventListener('click', function () { mode = bn.dataset.mode; render(); });
  });
  bPlay.addEventListener('click', function () { if (player) player.toggle(); });
  bSlow.addEventListener('click', function () { if (player) player.slow(); });
  stage.addEventListener('keydown', function (ev) {
    if (!player) return;
    if (ev.key === ' ') player.toggle(); else if (ev.key === 's' || ev.key === 'S') player.slow(); else return;
    ev.preventDefault();
  });
  render(true);
})();

/* ----------------------------------------------------------- detail panel */
function detail(host, o) {
  /* o: {cat, context, big, bigNote, prov, split} */
  var P = D.passes[o.cat] || {label: o.cat, what: '', ours: '', modules: []};
  clear(host);
  host.appendChild(h('h4', {}, [h('i', {style: 'background:var(--c-' + (D.passes[o.cat] && CATS.indexOf(o.cat) >= 0 ? o.cat : 'total') + ')'}), P.label]));
  if (o.context) host.appendChild(h('p', {'class': 'dim small', text: o.context}));
  if (o.big) host.appendChild(h('p', {'class': 'big'}, [o.big, h('small', {text: o.bigNote || ''})]));
  if (o.prov) host.appendChild(h('p', {'class': 'prov', text: o.prov}));
  if (o.split && o.split.length) {
    host.appendChild(h('h5', {text: 'Inside it, measured by removing each effect'}));
    host.appendChild(h('ul', {'class': 'subsplit'}, o.split.map(function (x) {
      return h('li', {}, [h('span', {text: x.name}), h('b', {text: ms(x.ms) + ' ms'})]);
    })));
  }
  if (P.what) { host.appendChild(h('h5', {text: 'What it is'})); host.appendChild(h('p', {text: P.what})); }
  if (P.ours) { host.appendChild(h('h5', {text: 'What NXRemix changes'})); host.appendChild(h('p', {text: P.ours})); }
  if (o.text) host.appendChild(h('p', {text: o.text}));
  if (P.fact) host.appendChild(h('p', {'class': 'fact', text: P.fact}));
  if (P.modules && P.modules.length) host.appendChild(h('div', {'class': 'mods'}, P.modules.map(function (m) { return h('code', {text: m}); })));
}

/* ------------------------------------------------------------ budget chart */
(function budget() {
  var B = D.budget, host = $('#chart'), tip = $('#tip'), card = host.parentNode, panel = $('#detail');
  if (!B.bench.length) { $('#budget').hidden = true; return; }
  var scenes = [], count = {};
  B.bench.forEach(function (p) { if (!(p.scene in count)) { count[p.scene] = 0; scenes.push(p.scene); } count[p.scene]++; });
  var scene = scenes.slice().sort(function (a, b) { return count[b] - count[a]; })[0];
  var sel = {res: '4K', phase: 5, cat: 'composite'};
  var ymax = Math.ceil(Math.max.apply(null, B.bench.map(function (p) { return p.ms; })) / 10) * 10;

  function point(sc, res, phase) {
    return B.bench.filter(function (p) { return p.scene === sc && p.res === res && p.phase === phase; })[0];
  }
  function profileFor(sc, res, phase) {
    var ps = B.profiles.filter(function (p) { return p.phase === phase; }), f = function (t) { return ps.filter(t)[0]; };
    var x = f(function (p) { return p.scene === sc && p.res === res; });
    if (x) return {p: x, kind: 'profiled'};
    x = f(function (p) { return p.scene === sc; }) || f(function (p) { return p.res === res; }) || ps[0];
    return x ? {p: x, kind: 'estimated'} : null;
  }
  function shares(p) {
    var t = 0, out = {};
    CATS.forEach(function (c) { t += p.cats[c]; });
    CATS.forEach(function (c) { out[c] = p.cats[c] / t; });
    return out;
  }
  function show(o) {
    var pt = point(scene, o.res, o.phase), ctx = 'Phase ' + o.phase + ' · ' + o.res + ' · ' + scene;
    if (o.cat === 'staged') { detail(panel, {cat: 'staged', context: ctx + ' · ' + D.phases[o.phase].title}); return; }
    if (!pt) return;
    var pf = profileFor(scene, o.res, o.phase), frame = ms(pt.ms) + ' ms frame (' + Math.round(pt.fps) + ' fps), ' + pt.source;
    if (!pf || o.cat === 'total') {
      detail(panel, {cat: 'total', context: ctx, big: ms(pt.ms) + ' ms', bigNote: Math.round(pt.fps) + ' fps',
        prov: 'Whole-frame GPU median from ' + pt.source + '.', text: D.phases[o.phase].text});
      return;
    }
    var sh = shares(pf.p)[o.cat], prov;
    if (pf.kind === 'profiled') {
      prov = 'Split read from the profiler log of run ' + pf.p.run + ' (' + pf.p.frames_used + ' profiled frame' +
        (pf.p.frames_used === 1 ? '' : 's') + ', ' + ms(pf.p.total_ms) + ' ms), applied to the benchmark median. ' + (pf.p.note || '');
    } else {
      prov = 'Estimated split. This phase was profiled at ' + pf.p.res + ' in the ' + pf.p.scene + ' (run ' + pf.p.run +
        '); those shares are applied to this bar’s measured total. Passes do not all scale alike, so read it as a guide.';
    }
    detail(panel, {cat: o.cat, context: ctx, big: (pf.kind === 'estimated' ? '≈ ' : '') + ms(sh * pt.ms) + ' ms',
      bigNote: Math.round(sh * 100) + '% of a ' + frame, prov: prov,
      split: o.cat === 'composite' && pf.kind === 'profiled' ? pf.p.split : null});
  }
  function tipAt(ev, title, body) {
    clear(tip); tip.appendChild(h('b', {text: title})); tip.appendChild(document.createTextNode(body)); tip.hidden = false;
    var r = card.getBoundingClientRect(), x = ev.clientX - r.left + 14, y = ev.clientY - r.top + 14;
    tip.style.left = Math.min(x, r.width - tip.offsetWidth - 8) + 'px'; tip.style.top = y + 'px';
  }
  function draw() {
    var W = Math.max(280, host.clientWidth), narrow = W < 520, H = narrow ? 330 : 380;
    var m = {l: 34, r: 44, t: narrow ? 40 : 26, b: 50}, pw = W - m.l - m.r, ph = H - m.t - m.b;
    var y = function (v) { return m.t + ph - v / ymax * ph; };
    var svg = s('svg', {viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'group',
      'aria-label': 'Stacked bars: GPU milliseconds per frame by phase and render size, ' + scene});
    var defs = s('defs', {}, [s('pattern', {id: 'hatch', width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)'},
      [s('rect', {width: 2, height: 6, fill: 'var(--card)', opacity: 0.42})])]);
    svg.appendChild(defs);
    for (var t = 0; t <= ymax; t += 10) {
      svg.appendChild(s('line', {x1: m.l, x2: W - m.r, y1: y(t), y2: y(t), stroke: t ? 'var(--grid)' : 'var(--axis)', 'stroke-width': 1}));
      svg.appendChild(s('text', {x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end', 'class': 'tick', text: t}));
    }
    svg.appendChild(s('text', {x: 0, y: m.t - (narrow ? 26 : 12), 'class': 'tick', text: 'GPU ms'}));
    [[1000 / 60, '60 fps'], [1000 / 30, '30 fps']].forEach(function (g) {
      svg.appendChild(s('line', {x1: m.l, x2: W - m.r, y1: y(g[0]), y2: y(g[0]), stroke: 'var(--dim)', 'stroke-width': 1, 'stroke-dasharray': '2 4'}));
      svg.appendChild(s('text', {x: W - m.r + 5, y: y(g[0]) + 4, 'class': 'tick', text: g[1]}));
    });
    var gw = pw / RES.length, slot = Math.min(48, (gw - (narrow ? 10 : 28)) / PHASES.length), bw = Math.max(8, slot - (narrow ? 4 : 8));
    RES.forEach(function (res, gi) {
      var gx = m.l + gi * gw + (gw - slot * PHASES.length) / 2;
      svg.appendChild(s('text', {x: m.l + gi * gw + gw / 2, y: H - 8, 'text-anchor': 'middle', 'class': 'grp', text: res}));
      PHASES.forEach(function (phase, bi) {
        var x = gx + bi * slot + (slot - bw) / 2, cx = x + bw / 2, pt = point(scene, res, phase);
        svg.appendChild(s('text', {x: cx, y: H - 30, 'text-anchor': 'middle', 'class': 'tick', text: 'P' + phase}));
        var pick = function (cat) { return function () { sel = {res: res, phase: phase, cat: cat}; draw(); show(sel); }; };
        var isSel = function (cat) { return sel.res === res && sel.phase === phase && sel.cat === cat; };
        if (!pt) {
          if (D.phases[phase].status === 'staged') {
            var r0 = s('rect', {x: x, y: y(0) - 46, width: bw, height: 46, rx: 4,
              'class': 'seg-r staged bar-hit' + (isSel('staged') ? ' is-sel' : ''), tabindex: 0, role: 'button',
              'pointer-events': 'all', 'aria-label': 'Phase ' + phase + ' at ' + res + ': staged, not run in the game'});
            press(r0, pick('staged')); svg.appendChild(r0);
          } else {
            svg.appendChild(s('line', {x1: cx - 4, x2: cx + 4, y1: y(0) - 8, y2: y(0) - 8, stroke: 'var(--axis)', 'stroke-width': 2, 'stroke-linecap': 'round'}));
          }
          return;
        }
        var pf = profileFor(scene, res, phase), top = y(pt.ms), id = 'c' + gi + '_' + bi;
        defs.appendChild(s('clipPath', {id: id}, [s('rect', {x: x, y: top, width: bw, height: y(0) - top + 6, rx: 4})]));
        var g = s('g', {'clip-path': 'url(#' + id + ')'});
        var seg = function (cat, v0, v1, label) {
          var hh = y(v0) - y(v1); if (hh < 0.6) return;
          var gap = hh > 4 ? 1 : 0;
          var r = s('rect', {x: x, y: y(v1) + gap, width: bw, height: hh - 2 * gap + (v0 === 0 ? gap : 0), fill: 'var(--c-' + cat + ')',
            'class': 'seg-r' + (isSel(cat) ? ' is-sel' : ''), tabindex: 0, role: 'button',
            'aria-label': 'Phase ' + phase + ', ' + res + ', ' + label + ': ' + ms(v1 - v0) + ' milliseconds'});
          press(r, pick(cat));
          r.addEventListener('pointermove', function (ev) {
            tipAt(ev, label, ms(v1 - v0) + ' ms' + (cat === 'total' ? '' : ' · ' + Math.round((v1 - v0) / pt.ms * 100) + '%') +
              ' · Phase ' + phase + ' at ' + res + (pf && pf.kind === 'estimated' ? ' (estimated split)' : ''));
          });
          r.addEventListener('pointerleave', function () { tip.hidden = true; });
          g.appendChild(r);
        };
        if (pf) {
          var sh = shares(pf.p), acc = 0;
          CATS.forEach(function (c) { var v = sh[c] * pt.ms; seg(c, acc, acc + v, D.passes[c].label); acc += v; });
          if (pf.kind === 'estimated') g.appendChild(s('rect', {x: x, y: top, width: bw, height: y(0) - top, fill: 'url(#hatch)', 'pointer-events': 'none'}));
        } else seg('total', 0, pt.ms, 'Whole frame, not split');
        svg.appendChild(g);
        var lab = s('text', {'class': 'val', text: ms(pt.ms)});
        if (slot < 36) { lab.setAttribute('transform', 'translate(' + (cx + 4) + ',' + (top - 5) + ') rotate(-90)'); }
        else { lab.setAttribute('x', cx); lab.setAttribute('y', top - 6); lab.setAttribute('text-anchor', 'middle'); }
        svg.appendChild(lab);
      });
    });
    clear(host).appendChild(svg);
    $('#chart-sub').textContent = scene + ', Apple M2 Pro, median over 240 frames. P3 to P6 are the project phases.';
  }
  var leg = $('#chart-legend');
  CATS.forEach(function (c) { leg.appendChild(h('span', {}, [h('i', {style: 'background:var(--c-' + c + ')'}), D.passes[c].short])); });
  leg.appendChild(h('span', {}, [h('i', {style: 'background:var(--c-total)'}), 'Frame total only']));
  leg.appendChild(h('span', {}, [h('i', {'class': 'hatch'}), 'Split estimated']));
  leg.appendChild(h('span', {}, [h('i', {'class': 'dash'}), 'Staged, not run']));
  function pickScene(n) {
    scene = n;
    if (!point(scene, sel.res, sel.phase)) sel = {res: '4K', phase: 5, cat: 'composite'};
    chips($('#budget-scenes'), scenes.map(function (x) { return {id: x, label: x}; }), scene, pickScene);
    draw(); show(sel);
  }
  pickScene(scene);
  window.addEventListener('resize', debounce(draw));
})();

/* -------------------------------------------------------------- flame chart */
(function flame() {
  var P = D.budget.profiles, host = $('#flame'), panel = $('#detail');
  if (!P.length) { host.closest('.card').hidden = true; return; }
  var cur = P[0], picked = null;
  function draw() {
    var W = Math.max(680, host.parentNode.clientWidth), rh = 34, gap = 3, pad = 2;
    var total = 0; cur.encoders.forEach(function (e) { total += e.ms; });
    var rows = cur.split.length ? 4 : 3, H = rows * (rh + gap) + 26, k = (W - pad * 2) / total;
    var svg = s('svg', {viewBox: '0 0 ' + W + ' ' + H, width: W, height: H, role: 'group',
      'aria-label': 'Flame chart of one frame: Phase ' + cur.phase + ', ' + cur.scene + ', ' + cur.res});
    function box(row, x0, w, cat, label, value, info, op) {
      if (w < 0.4) return;
      var key = row + ':' + label + ':' + x0.toFixed(1);
      var r = s('rect', {x: pad + x0 * k + 0.75, y: row * (rh + gap), width: Math.max(0.5, w * k - 1.5), height: rh, rx: 3,
        fill: 'var(--c-' + cat + ')', opacity: op || 1, 'class': 'fl-r' + (picked === key ? ' is-sel' : ''), tabindex: w * k > 6 ? 0 : null,
        role: 'button', 'aria-label': label + ': ' + ms(value) + ' milliseconds'});
      press(r, function () {
        picked = key; draw();
        detail(panel, {cat: info.cat, context: 'Phase ' + cur.phase + ' · ' + cur.res + ' · ' + cur.scene + ' · frame ' + cur.ref_frame,
          big: value.toFixed(2) + ' ms', bigNote: info.note, prov: 'One profiled frame of run ' + cur.run + '. ' + (cur.note || ''),
          split: info.cat === 'composite' ? cur.split : null});
        if (window.matchMedia('(max-width:980px)').matches) panel.scrollIntoView({block: 'nearest', behavior: 'smooth'});
      });
      svg.appendChild(r);
      var txt = label + '  ' + ms(value), room = w * k - 12;
      if (room > 26) {
        if (txt.length * 6.6 > room) txt = label.length * 6.6 < room ? label : (ms(value).length * 6.6 < room ? ms(value) : '');
        if (txt) svg.appendChild(s('text', {x: pad + x0 * k + 7, y: row * (rh + gap) + rh / 2 + 4, 'pointer-events': 'none',
          style: 'font-size:12px;font-weight:500;fill:' + (cat === 'total' ? 'var(--fg)' : cat === 'forward' ? '#0b0b0b' : '#fff'), text: txt}));
      }
    }
    box(0, 0, total, 'total', 'Frame ' + cur.ref_frame + ', GPU time over all encoders', total, {cat: 'total', note: 'sum of ' + cur.encoders.length + ' encoders'});
    var x = 0, run = null, compX = 0, compW = 0;
    cur.encoders.forEach(function (e) {
      if (!run || run.cat !== e.cat) { if (run) box(1, run.x, run.w, run.cat, D.passes[run.cat].short, run.w, {cat: run.cat, note: run.n + ' encoder' + (run.n > 1 ? 's' : '')}); run = {cat: e.cat, x: x, w: 0, n: 0}; }
      run.w += e.ms; run.n++;
      box(2, x, e.ms, e.cat, e.label, e.ms, {cat: e.cat, note: e.label});
      if (e.cat === 'composite') { compX = x; compW = e.ms; }
      x += e.ms;
    });
    if (run) box(1, run.x, run.w, run.cat, D.passes[run.cat].short, run.w, {cat: run.cat, note: run.n + ' encoder' + (run.n > 1 ? 's' : '')});
    if (cur.split.length) {
      var st = 0; cur.split.forEach(function (p) { st += p.ms; });
      var sx = compX;
      cur.split.forEach(function (p, i) { var w = p.ms / st * compW; box(3, sx, w, 'composite', p.name, p.ms, {cat: 'composite', note: p.name}, 1 - i * 0.22); sx += w; });
    }
    var ay = rows * (rh + gap) + 4;
    for (var t = 0; t <= total; t += 5) {
      svg.appendChild(s('line', {x1: pad + t * k, x2: pad + t * k, y1: ay - 4, y2: ay + 2, stroke: 'var(--axis)'}));
      svg.appendChild(s('text', {x: pad + t * k, y: ay + 16, 'text-anchor': t ? 'middle' : 'start', 'class': 'tick', text: t + (t ? '' : ' ms')}));
    }
    clear(host).appendChild(svg);
    $('#flame-note').textContent = 'Run ' + cur.run + ', frame ' + cur.ref_frame + ', ' + cur.size[0] + '×' + cur.size[1] + '. ' +
      'Rows: the frame, passes grouped in GPU order, each encoder' + (cur.split.length ? ', and the composite split by removing one effect at a time' : '') + '. ' + (cur.note || '');
  }
  function pick(id) {
    cur = P.filter(function (p) { return p.id === id; })[0]; picked = null;
    chips($('#flame-profiles'), P.map(function (p) { return {id: p.id, label: 'Phase ' + p.phase + ' · ' + p.scene + ' · ' + p.res}; }), cur.id, pick);
    draw();
  }
  pick(cur.id);
  window.addEventListener('resize', debounce(draw));
})();

/* ----------------------------------------------------------------- pipeline */
(function pipeline() {
  var host = $('#pipe'), panel = $('#pipe-detail'), nodes = D.pipeline, on = 'composite';
  function show() {
    var n = nodes.filter(function (x) { return x.id === on; })[0];
    if (D.passes[n.id]) detail(panel, {cat: n.id, context: n.sub});
    else {
      clear(panel); panel.appendChild(h('h4', {text: n.label})); panel.appendChild(h('p', {'class': 'dim small', text: n.sub}));
      panel.appendChild(h('h5', {text: 'What NXRemix changes'})); panel.appendChild(h('p', {text: n.text || ''}));
      panel.appendChild(h('div', {'class': 'mods'}, n.mods.map(function (m) { return h('code', {text: m}); })));
    }
  }
  function draw() {
    var W = Math.max(260, host.clientWidth), wide = W >= 600, nw = wide ? Math.min(350, W * 0.5) : W - 2, gap = 24, y = wide ? 26 : 2;
    var svg = s('svg', {width: W, role: 'group', 'aria-label': 'The frame pipeline. The game’s passes run top to bottom; NXRemix modules attach to each.'});
    svg.appendChild(s('defs', {}, [s('marker', {id: 'ah', viewBox: '0 0 8 8', refX: 6, refY: 4, markerWidth: 8, markerHeight: 8, orient: 'auto'},
      [s('path', {d: 'M1 1 L6 4 L1 7', fill: 'none', stroke: 'var(--axis)', 'stroke-width': 1.5})])]));
    if (wide) {
      svg.appendChild(s('text', {x: 1, y: 11, 'class': 'ph', text: 'THE GAME’S FRAME'}));
      svg.appendChild(s('text', {x: nw + 44, y: 11, 'class': 'ph', text: 'WHAT NXREMIX ADDS'}));
    }
    nodes.forEach(function (n, i) {
      var inMods = !wide && n.mods.length, nh = inMods ? 92 : 58;
      var g = s('g', {'class': 'pn k-' + n.kind + (n.id === on ? ' is-on' : ''), tabindex: 0, role: 'button', 'aria-pressed': String(n.id === on),
        'aria-label': n.label + '. ' + n.sub});
      g.appendChild(s('rect', {x: 1, y: y, width: nw, height: nh, rx: 9}));
      g.appendChild(s('text', {x: 15, y: y + 24, 'class': 'pl', text: n.label}));
      g.appendChild(s('text', {x: 15, y: y + 43, 'class': 'ps', text: n.sub.length * 6.3 > nw - 28 ? n.sub.slice(0, Math.floor((nw - 40) / 6.3)) + '…' : n.sub}));
      var mx = wide ? nw + 44 : 15, my = wide ? y + nh / 2 - 13 : y + 56;
      if (wide && n.mods.length) svg.appendChild(s('path', {'class': 'pc', d: 'M' + (nw + 44) + ' ' + (y + nh / 2) + ' H' + (nw + 5)}));
      n.mods.forEach(function (mod) {
        var w = mod.length * 7.3 + 18;
        g.appendChild(s('g', {'class': 'pm'}, [s('rect', {x: mx, y: my, width: w, height: 26, rx: 13}),
          s('text', {x: mx + 9, y: my + 17, text: mod})]));
        mx += w + 6;
      });
      press(g, function () { on = n.id; draw(); show(); });
      svg.appendChild(g);
      if (i < nodes.length - 1) svg.appendChild(s('path', {'class': 'pa', d: 'M' + (1 + (wide ? 36 : nw / 2)) + ' ' + (y + nh + 2) + ' v' + (gap - 6), 'marker-end': 'url(#ah)'}));
      y += nh + gap;
    });
    svg.setAttribute('height', y - gap + 2); svg.setAttribute('viewBox', '0 0 ' + W + ' ' + (y - gap + 2));
    clear(host).appendChild(svg);
  }
  draw(); show();
  window.addEventListener('resize', debounce(draw));
})();

/* ----------------------------------------------------------------- HUD gate */
(function gate() {
  var G = D.gate, host = $('#gate-body');
  if (!G || !G.scenes.length) {
    host.appendChild(h('p', {'class': 'empty', text: 'The lossless HUD crops were not built into this copy of the page. The measured result for Phase 5 is 0 of 368,401 HUD pixels changed, maximum difference 0, on all five scenes.'}));
    return;
  }
  var cur = G.scenes[0];
  var bar = h('div', {'class': 'chips keep', role: 'group', 'aria-label': 'Scene'}), body = h('div');
  host.appendChild(h('div', {'class': 'filters'}, [bar])); host.appendChild(body);
  function recount(fig, box, tally) {
    var imgs = fig.querySelectorAll('img'), cv = fig.querySelector('canvas'), left = 2;
    var go = function () {
      if (--left) return;
      try {
        var w = imgs[0].naturalWidth, hh = imgs[0].naturalHeight, c = document.createElement('canvas'); c.width = w; c.height = hh;
        var x = c.getContext('2d', {willReadFrequently: true});
        x.drawImage(imgs[0], 0, 0); var a = x.getImageData(0, 0, w, hh).data;
        x.clearRect(0, 0, w, hh); x.drawImage(imgs[1], 0, 0); var b = x.getImageData(0, 0, w, hh);
        var d = b.data, n = 0;
        for (var i = 0; i < d.length; i += 4) {
          var m = Math.max(Math.abs(d[i] - a[i]), Math.abs(d[i + 1] - a[i + 1]), Math.abs(d[i + 2] - a[i + 2]));
          if (m) n++;
          d[i] = d[i + 1] = d[i + 2] = Math.min(255, m * 32); d[i + 3] = 255;
        }
        cv.width = w; cv.height = hh; cv.getContext('2d').putImageData(b, 0, 0);
        tally(n, true);
      } catch (err) { cv.parentNode.hidden = true; tally(0, false); }
    };
    [].forEach.call(imgs, function (im) { if (im.complete && im.naturalWidth) go(); else im.addEventListener('load', go); });
  }
  function draw() {
    clear(body);
    var ok = cur.changed === 0;
    var numCard = h('div', {'class': 'card gate-num'}, [
      h('p', {'class': 'big', style: ok ? '' : 'color:var(--c-compute)', text: num(cur.changed)}),
      h('p', {'class': 'of', text: 'of ' + num(cur.pixels) + ' HUD pixels changed'}),
      h('dl', {}, [h('dt', {text: 'max difference'}), h('dd', {text: String(cur.max_diff)}),
        h('dt', {text: 'frame'}), h('dd', {text: cur.size[0] + '×' + cur.size[1]}),
        h('dt', {text: 'stock shaders'}), h('dd', {text: cur.stock_run + ' / ' + cur.stock_name}),
        h('dt', {text: 'Phase 5'}), h('dd', {text: cur.candidate_run + ' / ' + cur.candidate_name}),
        h('dt', {text: 'boxes'}), h('dd', {text: cur.boxes.length + ' (' + G.mask_scene + ')'})])]);
    var ov = s('svg', {viewBox: '0 0 ' + cur.size[0] + ' ' + cur.size[1], preserveAspectRatio: 'none', 'aria-hidden': 'true'},
      cur.boxes.map(function (b) { return s('rect', {x: b.rect[0], y: b.rect[1], width: b.rect[2] - b.rect[0], height: b.rect[3] - b.rect[1]}); }));
    var frame = h('div', {'class': 'card gate-frame'}, [h('img', {src: cur.frame, loading: 'lazy',
      alt: 'The Phase 5 frame of the ' + cur.scene + ' with the ' + cur.boxes.length + ' HUD boxes outlined'}), ov]);
    body.appendChild(h('div', {'class': 'gate-top'}, [numCard, frame]));
    var strip = h('div', {'class': 'strip', tabindex: 0, role: 'group', 'aria-label': 'HUD crops, stock beside Phase 5, for each box'});
    var foot = h('p', {'class': 'gate-foot dim', text: ''}), seen = 0, total = 0, can = true;
    cur.boxes.forEach(function (b) {
      var t = function (label, node) { return h('div', {}, [h('span', {text: label}), node]); };
      var fig = h('figure', {'class': 'hud'}, [h('div', {'class': 'tri'}, [
        t('stock', h('img', {src: b.stock, alt: b.name + ', stock shaders'})),
        t('phase 5', h('img', {src: b.candidate, alt: b.name + ', Phase 5'})),
        t('difference ×32', h('canvas', {'aria-label': 'difference image'}))]),
        h('figcaption', {}, [h('span', {text: b.name.replace(/_/g, ' ') + ' · ' + num(b.pixels) + ' px'}),
          h('b', {'class': b.changed ? 'bad' : '', text: num(b.changed) + ' changed'})])]);
      strip.appendChild(fig);
      recount(fig, b, function (n, worked) {
        seen++; total += n; can = can && worked;
        if (seen === cur.boxes.length) foot.textContent = can
          ? 'Recounted just now in this browser from the lossless crops: ' + num(total) + ' of ' + num(cur.pixels) + ' pixels differ. The minimap pulses, so the build searches the frame-counted bursts for the pair at the same phase: this is pair ' + cur.pairs_tried + ' of up to ' + cur.pairs_available + '.'
          : 'Counts are from the build. A browser cannot read pixels back from a page opened as a local file; served over HTTP, this strip recounts itself. Pair ' + cur.pairs_tried + ' of up to ' + cur.pairs_available + ' in the frame-counted bursts.';
      });
    });
    body.appendChild(strip); body.appendChild(foot);
  }
  function pick(n) {
    cur = G.scenes.filter(function (x) { return x.scene === n; })[0];
    chips(bar, G.scenes.map(function (x) { return {id: x.scene, label: x.scene}; }), cur.scene, pick); draw();
  }
  pick(cur.scene);
})();

/* ----------------------------------------------------------------- textures */
(function textures() {
  var T = D.textures, host = $('#tex-body');
  if (!T.length) { host.appendChild(h('p', {'class': 'empty', text: 'The texture tiles were not built into this copy of the page.'})); return; }
  var cur = T[0], bar = h('div', {'class': 'chips', role: 'group', 'aria-label': 'Material'}), body = h('div');
  host.appendChild(h('div', {'class': 'filters'}, [bar])); host.appendChild(body);
  function pick(id) {
    cur = T.filter(function (x) { return x.hash === id; })[0];
    chips(bar, T.map(function (x) { return {id: x.hash, label: x.name}; }), cur.hash, pick);
    clear(body).appendChild(h('div', {'class': 'tex-grid'}, cur.tiles.map(function (t) {
      return h('figure', {'class': 'tex'}, [h('img', {src: t.img, loading: 'lazy', alt: cur.name + ': ' + t.label}),
        h('figcaption', {}, [h('b', {text: t.label}), h('span', {text: t.size}), h('br'), t.note])]);
    })));
    body.appendChild(h('p', {'class': 'tex-note'}, [h('code', {text: cur.hash}), ' in ' + cur.cache + '. ' + (cur.note || '')]));
  }
  pick(cur.hash);
})();

function debounce(fn) { var t; return function () { clearTimeout(t); t = setTimeout(fn, 120); }; }
})();
