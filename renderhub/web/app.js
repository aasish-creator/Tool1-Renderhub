'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
class Safe { constructor(s) { this.s = s; } toString() { return this.s; } }
const put = v => v instanceof Safe ? v.s : Array.isArray(v) ? v.map(put).join('') : v === false || v == null ? '' : esc(v);
const html = (parts, ...values) => new Safe(parts.reduce((out, p, i) => out + put(values[i - 1]) + p));

// Changes only what differs, so buttons keep their focus and open lists stay open while the page refreshes.
function morph(old, next) {
  if (old.nodeType !== next.nodeType || old.nodeName !== next.nodeName || (old.dataset && old.dataset.key !== next.dataset.key)) return old.replaceWith(next);
  if (old.nodeType === 3) { if (old.data !== next.data) old.data = next.data; return; }
  for (const a of [...old.attributes]) if (!next.hasAttribute(a.name) && a.name !== 'open') old.removeAttribute(a.name);
  for (const a of next.attributes) if (old.getAttribute(a.name) !== a.value) old.setAttribute(a.name, a.value);
  const a = [...old.childNodes], b = [...next.childNodes];
  b.forEach((n, i) => a[i] ? morph(a[i], n) : old.append(n));
  a.slice(b.length).forEach(n => n.remove());
}
function show(el, content) {
  const t = document.createElement('template');
  t.innerHTML = put(content);
  const next = el.cloneNode(false);
  next.append(t.content);
  morph(el, next);
}

async function call(path, data) {
  const r = await fetch(path, data === undefined ? {} : {method: 'POST', headers: {'X-Hub': '1', 'Content-Type': 'application/json'}, body: JSON.stringify(data)})
    .catch(() => { throw new TypeError('The controller is not answering. Try again in a moment.'); });
  const out = await r.json().catch(() => ({}));
  if (r.status === 401) { door(); throw new Error('Sign in first.'); }
  if (!r.ok) throw new Error(out.error || 'The controller could not do that.');
  return out;
}

// -- words and marks
const ICON = {
  rendering: '<path d="M3 1.5v9l7.5-4.5z" fill="currentColor"/>', ready: '<circle cx="6" cy="6" r="4.3" fill="none" stroke="var(--good)" stroke-width="1.8"/>',
  good: '<path d="M1.5 6.5l3 3 6-7" fill="none" stroke="var(--good)" stroke-width="1.8"/>', bad: '<path d="M2 2l8 8M10 2l-8 8" stroke="var(--bad)" stroke-width="1.8"/>',
  off: '<path d="M2 6h8" stroke="currentColor" stroke-width="1.8"/>', pause: '<path d="M3.5 2v8M8.5 2v8" stroke="currentColor" stroke-width="2"/>'};
const icon = n => new Safe(`<svg viewBox="0 0 12 12" aria-hidden="true">${ICON[n]}</svg>`);
const PC = {rendering: ['Rendering', 'rendering'], ready: ['Ready', 'ready'], offline: ['Offline', 'bad'], off: ['Switched off', 'off'],
  scheduled: ['Outside its hours', 'off'], in_use: ['In use by someone', 'off']};
const JOB = {done: ['Finished', 'good'], failed: ['Failed', 'bad'], cancelled: ['Cancelled', 'off'], paused: ['Paused', 'pause'], queued: ['Waiting', 'ready'], running: ['Rendering', 'rendering']};
const KIND = {'max:frames': '3ds Max animation', 'max:views': '3ds Max stills', 'max:strips': '3ds Max still in strips', 'max:together': '3ds Max still, PCs together',
  'unreal:frames': 'Unreal animation', 'vantage:frames': 'Vantage animation', 'vantage:views': 'Vantage stills'};
const state = (map, s) => html`<span class="state">${icon(map[s][1])}${map[s][0]}</span>`;
const LIVE = ['running', 'queued', 'paused'];
function span(s) {
  if (s == null) return '';
  if (s < 60) return Math.max(1, Math.round(s)) + ' s';
  const m = Math.round(s / 60);
  return m < 60 ? m + ' min' : m < 2880 ? Math.floor(m / 60) + ' h ' + (m % 60) + ' min' : Math.round(m / 1440) + ' days';
}
const each = s => s == null ? '' : s < 10 ? s.toFixed(1) + ' s' : span(s);
const count = n => n.toLocaleString('en');
const plural = (n, one, many) => count(n) + ' ' + (n === 1 ? one : many || one + 's');
const clock = t => new Date(t * 1000).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
const src = (job, idx, ts) => `/api/jobs/${job}/preview?unit=${idx}&t=${ts}`;
const card = w => { const g = w.info.gpus || []; return g.length ? (g.length > 1 ? g.length + ' × ' : '') + g[0].name.replace(/NVIDIA | Blackwell/g, '') + ', ' + w.info.vram + ' GB' : 'No NVIDIA card found'; };

let farm = null, detail = null, chosen = null, picked = null, openPc = null, view = 'now';    // chosen: render on show, picked: its picture on show or null for the newest

// Names speak in two voices: the scene in plain letters, the camera in italics
function voice(name) {
  const comma = name.lastIndexOf(', '), at = comma > 0 ? comma + 1 : name.trim().lastIndexOf(' '), low = name.lastIndexOf('_') + 1;
  if (at <= 0 && low > 1 && low < name.length) return html`${name.slice(0, low).split('_').map((part, n) => n ? html`_<wbr>${part}` : part)}<i>${name.slice(low)}</i>`;     // Tower_Entrance, as the panel in 3ds Max names them
  return at > 0 ? html`${name.slice(0, at)} <i>${name.slice(at).trim()}</i>` : html`${name}`;
}
const NUMBER = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve'];
const spoken = n => NUMBER[n] || count(n);

const calm = matchMedia('(prefers-reduced-motion: reduce)');
// Going to another page is a walk through the same place. The picture itself travels between the list and the water.
function travel(next, change) {
  if (!document.startViewTransition || calm.matches || document.hidden || next === view && next !== 'now') return change();
  const thumb = () => { const row = document.querySelector(`.job[data-open="${chosen}"] img.pic`); if (row) row.style.viewTransitionName = 'picture'; };
  document.documentElement.dataset.way = view === next ? 'same' : view + '-' + next;
  if (view === 'renders') thumb();
  const walk = document.startViewTransition(async () => { await change(); if (next === 'renders') thumb(); });
  walk.finished.finally(() => document.querySelectorAll('img.pic').forEach(i => { i.style.viewTransitionName = ''; }));
  walk.ready.catch(() => {});
}
function go(next, address = '#' + next) {
  view = next;
  document.body.dataset.view = next;
  for (const v of ['now', 'renders', 'pcs']) $(v).hidden = v !== next || !$('door').hidden;
  document.querySelectorAll('.link[data-view]').forEach(b => b.dataset.view === next ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
  history.replaceState(null, '', next === 'now' ? chosen ? '#' + chosen : location.pathname : address);
  scrollTo(0, 0);
  if (farm) draw();
}
function draw() {
  drawFarm();
  if (view === 'now') drawStage(); else if (view === 'renders') drawList(); else drawPcs();
}

// -- all renders
function jobRow(j) {
  const live = LIVE.includes(j.status);
  const line = j.status === 'running' && j.eta != null ? 'about ' + span(j.eta) + ' left' : j.status === 'done' && j.started ? clock(j.finished) : '';
  return html`<button class="job" data-key="${j.id}" data-open="${j.id}">
    ${j.pic ? html`<img class="pic" alt="" src="${src(j.id, ...j.pic)}">` : html`<span class="pic"></span>`}
    <span class="name">${voice(j.name)}</span>
    <span class="how"><span class="${j.status === 'failed' ? 'why' : ''}">${JOB[j.status][0]}${j.status === 'running' && ` ${share(j)}%`}</span>${line && html`<br><small>${line}</small>`}${live && html`<span class="track"><span style="width:${share(j)}%"></span></span>`}</span></button>`;
}
const share = j => Math.floor(100 * j.done / j.total) || 0;
function drawList() {
  const live = farm.jobs.filter(j => LIVE.includes(j.status)), over = farm.jobs.filter(j => !LIVE.includes(j.status));
  show($('jobs'), farm.jobs.length ? html`${live.map(jobRow)}${over.length > 0 && live.length > 0 && html`<p class="group" data-key="over">Earlier</p>`}${over.map(jobRow)}`
    : html`<p class="empty">Renders you send from 3ds Max appear here.</p>`);
  show($('events'), farm.events.slice(0, 14).map(e => html`<li><time>${clock(e.ts)}</time><span class="${e.level === 'error' ? 'bad' : e.level === 'good' ? 'good' : ''}">${e.text}</span></li>`));
}

// -- the current render
function buttons(j) {
  const b = (act, text, look = 'line') => html`<button class="${look}" data-act="${act}">${text}</button>`;
  const more = html`<button class="line" data-details>Details</button>`;
  if (j.status === 'running' || j.status === 'queued') return [b('pause', 'Pause'), b('cancel', 'Cancel'), more];
  if (j.status === 'paused') return [b('resume', 'Resume', 'go'), b('cancel', 'Cancel'), more];
  if (j.status === 'done') return more;
  return [b('retry', 'Render what is missing', 'go'), more];
}
const LABELS = {scene: 'File', output: 'Output folder', frames: 'Frames', camera: 'Camera', map: 'Map', sequence: 'Level Sequence', preset: 'Preset', version: '3ds Max',
  format: 'Format', lead: 'Led by', strips: 'Strips', min_vram: 'Graphics card needed', min_ram: 'RAM needed', who: 'Sent from'};
const WORD = {done: 'Finished', leased: 'With a PC', pending: 'Waiting', failed: 'Failed'};
const word = s => s === 'pending' && !LIVE.includes(detail.status) ? 'Not rendered' : WORD[s];
const newest = j => j.pics.reduce((a, b) => !a || b[2] > a[2] ? b : a, null);

function drawStage() {
  const j = detail;
  document.body.toggleAttribute('data-empty', !j);
  Water.empty(!j);
  $('nopicture').hidden = true;
  if (!j) {
    $('map-box').hidden = true; delete $('picture').dataset.src; Water.mirror(null);
    show($('job-head'), farm.workers.length ? html`<div data-key="ready"><h1>Ready for your <i>first render</i></h1><p class="line1">Open a scene in 3ds Max and choose Render Hub, Render cameras.</p></div>`
      : html`<div data-key="nobody"><h1>No PC has <i>joined yet</i></h1><p class="line1">Install Render Hub on the PC that should render. It shows up here within a minute.</p><div class="acts"><button class="go" data-add>Add a PC</button></div></div>`);
    for (const id of ['share', 'sheet', 'job-more']) show($(id), '');
    return;
  }
  const pics = j.pics, now = pics.find(p => p[0] === picked) || newest(j), pic = $('picture'), address = now && src(j.id, now[0], now[2]);
  $('well').disabled = !now;
  if (now && pic.dataset.src !== address) {
    pic.dataset.src = address;
    const next = new Image();
    next.onload = () => {
      if (pic.dataset.src !== address) return;
      $('screen').style.setProperty('--ratio', Math.max(.5, Math.min(2.6, next.naturalWidth / next.naturalHeight)).toFixed(4));
      pic.src = $('mirror').src = address; pic.alt = `${j.name}, ${now[1]}`; pic.hidden = false;
      Water.mirror(next);
    };
    next.src = address;
  }
  if (!now) {
    pic.hidden = true; delete pic.dataset.src; Water.mirror(null); $('mirror').removeAttribute('src'); $('screen').style.removeProperty('--ratio'); $('nopicture').hidden = false;
    show($('nopicture'), j.done ? html`<b>No preview</b><span>${(j.params.format || '').toUpperCase()} pictures like these can't be shown here. They are in ${j.params.output}.</span>`
      : j.status === 'failed' ? html`<b>No picture was finished</b>` : html`<b>${j.active ? html`The first picture is <i>on its way</i>` : JOB[j.status === 'running' ? 'queued' : j.status][0]}</b>`);
  }
  const working = farm.workers.filter(w => w.task && w.task.job === j.id).length;
  const line = j.status === 'running' ? (farm.workers.length > 1 && working ? 'Rendering on ' + plural(working, 'PC') : 'Rendering') + (j.eta != null ? `, about ${span(j.eta)} left` : '')
    : j.status === 'done' && j.started ? `Finished ${clock(j.finished)}, took ${span(j.finished - j.started)}` : JOB[j.status][0];
  const reasons = j.blocks.map(b => b.reason), why = reasons.sort((a, b) => reasons.filter(x => x === b).length - reasons.filter(x => x === a).length)[0];
  show($('job-head'), html`<div data-key="${j.id}"><small>${KIND[j.kind + ':' + j.mode]}${j.priority > 50 ? ', high priority' : j.priority < 50 ? ', low priority' : ''}</small>
    <h1 class="${j.name.length > 34 ? 's' : j.name.length > 20 ? 'm' : ''}">${voice(j.name)}</h1><p class="line1">${line}</p>
    ${(j.note || j.waiting) && html`<p class="${j.status === 'failed' ? 'why' : 'hint'}">${j.note || j.waiting}</p>`}${j.status === 'failed' && why && html`<p class="why">${why}</p>`}
    <div class="acts">${buttons(j)}</div></div>`);
  const w = farm.workers.length === 1 && farm.workers[0], busy = farm.workers.filter(x => x.state === 'rendering').length;
  show($('share'), html`<div class="far">${share(j)}<i>%</i></div><p class="count"><b>${count(j.done)} of ${count(j.total)}</b>${j.total === 1 ? 'picture' : 'pictures'}${j.failed > 0 && `, ${j.failed} failed`}</p>
    ${farm.workers.length > 0 && html`<button class="mini" data-view="pcs"><span>${w ? html`<em>${w.name}</em>${w.state === 'offline' ? 'Offline' : pulse(w)}` : html`<em>${busy} of ${farm.workers.length}</em>PCs rendering`}</span><u>${farm.workers.map(x => html`<s style="--lit:${lit(x)}"></s>`)}</u></button>`}`);
  const sheet = j.mode === 'views';
  $('map-box').hidden = sheet || j.cells.length < 2;
  show($('sheet'), sheet ? j.cells.map(([idx, label, s, pc, sec, has]) => {
    const p = has && pics.find(x => x[0] === idx), text = s === 'done' ? [pc, each(sec)].filter(Boolean).join(', ') : s === 'leased' ? 'On ' + pc : word(s);
    return html`<button class="shot" data-key="${idx}" data-pic="${idx}" aria-pressed="${String(Boolean(p && now && now[0] === idx))}" ${!p && new Safe('disabled')}>
      ${p ? html`<img class="pic" alt="" src="${src(j.id, idx, p[2])}">` : html`<span class="pic">${s === 'done' ? 'No preview' : s === 'leased' ? 'Rendering' : word(s)}</span>`}<b title="${label}">${label}</b><small class="${s === 'failed' ? 'why' : ''}">${text}</small></button>`;
  }) : '');
  if (!$('map-box').hidden) drawMap(now);
  drawMore(j);
}

function drawMore(j) {
  const p = j.params;
  if (!$('details').open) return;
  show($('details-title'), voice(j.name));
  show($('job-more'), html`${j.failures.length > 0 && html`<details data-key="failed" open><summary>What failed</summary><div class="scroll"><table>${j.failures.map(u => html`<tr><td>${u.label}<td>${u.error}</tr>`)}</table></div></details>`}
    ${j.blocks.length > 0 && html`<details data-key="blocks" open><summary>PCs left out of this render</summary><div class="scroll"><table>${j.blocks.map(b => html`<tr><td>${b.worker}<td>${b.reason}</tr>`)}</table></div></details>`}
    ${j.speeds.length > 0 && html`<details data-key="speeds"><summary>Who rendered what</summary><div class="scroll"><table><tr><th>PC<th class="n">Pictures<th class="n">Time per picture</tr>
      ${j.speeds.map(s => html`<tr><td>${s.worker}<td class="n">${count(s.frames)}<td class="n">${each(s.seconds)}</tr>`)}</table></div></details>`}
    ${j.tasks.length > 0 && html`<details data-key="tasks"><summary>Logs</summary><div class="scroll"><table><tr><th>PC<th>Part<th>Result<th></tr>
      ${j.tasks.slice(0, 30).map(t => html`<tr><td>${t.worker}<td>${t.what}${t.device === 'cpu' && ', on the processor'}<td>${{running: 'Rendering', done: 'Finished', failed: 'Failed', lost: 'Handed on', cancelled: 'Stopped'}[t.status]}<td class="n"><button data-log="${t.id}" aria-label="Log of ${t.worker}, ${t.what}">Log</button></tr>`)}</table></div></details>`}
    <details data-key="facts"><summary>Settings of this render</summary><dl class="facts">${Object.keys(LABELS).filter(k => p[k]).map(k => html`<dt>${LABELS[k]}<dd>${p[k]}${k.startsWith('min_') && ' GB'}`)}
      ${p.width && html`<dt>Size<dd>${p.width} × ${p.height}`}${LIVE.includes(j.status) && html`<dt>Priority<dd><select data-priority aria-label="Priority">${[[90, 'High'], [50, 'Normal'], [10, 'Low']].map(([v, t]) =>
        html`<option value="${v}" ${(j.priority > 50 ? 90 : j.priority < 50 ? 10 : 50) === v && new Safe('selected')}>${t}</option>`)}</select>`}</dl></details>
    ${!LIVE.includes(j.status) && html`<div class="foot" data-key="foot"><button class="line" data-act="delete">Remove from the list</button></div>`}`);
}

// -- every picture of an animation as a line on the water: short while it waits, half with a PC, full when finished
let bars = [], barWidth = 1;
let swell = null, scrubbing = false;
const TALL = {pending: 5, leased: 16, done: 34, failed: 34}, TINT = {pending: 'rgba(255,255,255,.42)', leased: '#ffd7a1', done: '#fff', failed: '#ff8a73'};
function drawMap(now) {
  const c = $('map'), cells = detail.cells, w = c.clientWidth, h = 58, dpr = devicePixelRatio || 1;
  if (!w) return;
  const per = Math.ceil(cells.length / Math.floor(w / 3));                // so many pictures share one line when there are too many
  bars = [];
  for (let i = 0; i < cells.length; i += per) bars.push(cells.slice(i, i + per));
  barWidth = w / bars.length;
  c.width = w * dpr; c.height = h * dpr;
  const g = c.getContext('2d'), thick = Math.max(1, Math.min(barWidth * .55, 5));
  g.scale(dpr, dpr);
  bars.forEach((bar, i) => {
    const n = s => bar.filter(x => x[2] === s).length, x = i * barWidth, done = n('done') / bar.length;
    const near = swell == null ? 0 : Math.exp(-(((x - swell) / 46) ** 2));
    const s = n('failed') ? 'failed' : done === 1 ? 'done' : n('leased') ? 'leased' : 'pending', tall = (done > 0 && done < 1 && s !== 'failed' ? TALL[s] + (TALL.done - TALL[s]) * done : TALL[s]) + near * 13;
    g.fillStyle = TINT[s];
    g.fillRect(x, h - tall, thick, tall);
    if (now && bar.some(b => b[0] === now[0])) { g.fillStyle = '#fff'; g.beginPath(); g.arc(x + thick / 2, h - tall - 7, 3.2, 0, 7); g.fill(); }
  });
  const seen = new Set(cells.map(x => x[2])), mark = now ? cells.findIndex(x => x[0] === now[0]) : -1;
  show($('legend'), html`<span>${cells[0][1]}</span><ul>${Object.keys(WORD).filter(s => seen.has(s)).map(s => html`<li><s style="height:${Math.max(4, TALL[s] / 2.6).toFixed(0)}px;background:${TINT[s]}"></s>${word(s)}</li>`)}</ul><span>${cells[cells.length - 1][1]}</span>`);
  c.setAttribute('aria-valuemin', 0); c.setAttribute('aria-valuemax', cells.length - 1); c.setAttribute('aria-valuenow', Math.max(0, mark));
  c.setAttribute('aria-valuetext', now ? cellText(cells[mark]) : 'No picture yet');
}
const cellText = ([, label, s, pc, sec]) => [(detail.mode === 'frames' ? 'Frame ' : '') + label, s === 'leased' ? 'with ' + pc : s !== 'done' && word(s).toLowerCase(), s !== 'leased' && pc, s === 'done' && each(sec)].filter(Boolean).join(', ');
const barAt = e => Math.max(0, Math.min(bars.length - 1, Math.floor((e.clientX - $('map').getBoundingClientRect().left) / barWidth)));
const nearestPic = bar => detail.pics.reduce((a, b) => Math.abs(b[0] - bar[0][0]) < Math.abs(a[0] - bar[0][0]) ? b : a);
const shown = () => detail.pics.find(p => p[0] === picked) || newest(detail);
let fetched = null;
$('map').onpointerenter = () => {                         // so that scrubbing answers at once
  if (!detail || fetched === detail.id) return;
  fetched = detail.id;
  detail.pics.slice(-80).forEach(p => { new Image().src = src(detail.id, p[0], p[2]); });
};
$('map').onpointermove = e => {
  if (!detail) return;
  swell = e.clientX - $('map').getBoundingClientRect().left;
  if (scrubbing && detail.pics.length && bars.length) { const to = nearestPic(bars[barAt(e)])[0]; if (to !== picked) { picked = to; drawStage(); } }
  drawMap(shown());
  const i = barAt(e), bar = bars[i], tip = $('tip'), pic = $('tip-pic');
  if (!bar) return;
  const has = detail.pics.find(p => bar.some(b => b[0] === p[0])), done = bar.filter(b => b[2] === 'done').length;
  $('tip-text').textContent = bar.length === 1 ? cellText(bar[0]) : `${detail.mode === 'frames' ? 'Frames ' : ''}${bar[0][1]} to ${bar[bar.length - 1][1]}, ${done} of ${bar.length} finished`;
  pic.hidden = !has;
  if (has) { const address = src(detail.id, has[0], has[2]); if (pic.getAttribute('src') !== address) pic.src = address; }
  tip.hidden = false;
  const w = $('map').clientWidth, half = tip.offsetWidth / 2;
  tip.style.left = Math.max(half, Math.min(w - half, (i + .3) * barWidth)) + 'px';
};
$('map').onpointerleave = () => { $('tip').hidden = true; swell = null; if (detail) drawMap(shown()); };
$('map').onpointerup = $('map').onpointercancel = () => { scrubbing = false; };
$('map').onpointerdown = e => {
  const bar = bars[barAt(e)];
  if (!bar || !detail.pics.length) return;
  scrubbing = true;
  $('map').setPointerCapture(e.pointerId);
  pick(nearestPic(bar)[0]);
};
$('map').onkeydown = e => { const d = {ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1}[e.key]; if (d) { e.preventDefault(); step(d); } };
function pick(idx) { picked = idx; drawStage(); if ($('viewer').open) drawViewer(); }
function step(d) {
  const p = detail.pics;
  if (!p.length) return;
  const at = p.findIndex(x => x[0] === (picked ?? p.reduce((a, b) => b[2] > a[2] ? b : a)[0]));
  pick(p[Math.max(0, Math.min(p.length - 1, at + d))][0]);
}
function drawViewer() {
  const p = detail.pics.find(x => x[0] === picked) || detail.pics.reduce((a, b) => b[2] > a[2] ? b : a);
  picked = p[0];
  const address = src(detail.id, p[0], p[2]);
  if ($('big').getAttribute('src') !== address) { $('big').src = address; }
  $('big').alt = $('big-name').textContent = `${detail.name}, ${detail.mode === 'frames' ? 'frame ' : ''}${p[1]}`;
}
$('viewer').onkeydown = e => { const d = {ArrowRight: 1, ArrowLeft: -1}[e.key]; if (d) { e.preventDefault(); step(d); } };
let zoom = 1, pan = [0, 0], held = null;
function sharpen() {                                       // zoomed in, the preview gives way to the finished file itself
  const address = $('big').getAttribute('src'), whole = address + '&full=1', next = new Image();
  if (address.endsWith('&full=1') || sharpen.last === whole) return;
  sharpen.last = whole;
  next.onload = () => {
    if ($('big').getAttribute('src') !== address) sharpen.last = null;
    else if (next.naturalWidth > $('big').naturalWidth) { $('big').src = whole; sharpen.last = null; }
  };
  next.src = whole;
}
function lens(to, x, y) {                                 // zoom around the pointer, never past the edges
  const v = $('big').parentElement.getBoundingClientRect(), w = v.width, h = $('big').offsetHeight, next = Math.max(1, Math.min(10, to));
  pan = [x - (x - pan[0]) * next / zoom, y - (y - pan[1]) * next / zoom];
  zoom = next;
  pan = [Math.min(0, Math.max(w - w * zoom, pan[0])), Math.min(0, Math.max(h - h * zoom, pan[1]))];
  $('big').style.transform = `translate(${pan[0]}px, ${pan[1]}px) scale(${zoom})`;
  if (zoom > 1) sharpen();
  $('big').style.cursor = zoom > 1 ? held ? 'grabbing' : 'grab' : 'zoom-in';
}
$('big').onwheel = e => { e.preventDefault(); lens(zoom * Math.exp(-e.deltaY * (e.ctrlKey ? .01 : .0022)), e.clientX, e.clientY); };
$('big').onpointerdown = e => { held = [e.clientX, e.clientY, false]; $('big').setPointerCapture(e.pointerId); };
$('big').onpointermove = e => {
  if (!held) return;
  const dx = e.clientX - held[0], dy = e.clientY - held[1];
  if (!held[2] && Math.hypot(dx, dy) < 4) return;
  pan = [pan[0] + dx, pan[1] + dy]; held = [e.clientX, e.clientY, true];
  lens(zoom, 0, 0);
};
$('big').onpointerup = e => { const moved = held && held[2]; held = null; if (!moved) lens(zoom > 1 ? 1 : 2.5, e.clientX, e.clientY); else lens(zoom, 0, 0); };
$('big').ondragstart = () => false;
$('well').onclick = () => {
  if (!detail || !detail.pics.length) return;
  const show = () => { drawViewer(); $('viewer').showModal(); zoom = 1; pan = [0, 0]; lens(1, 0, 0); };
  if (!document.startViewTransition || calm.matches || document.hidden) return show();
  document.documentElement.dataset.way = 'closer';
  const walk = document.startViewTransition(() => { show(); $('well').style.viewTransitionName = 'none'; $('big').style.viewTransitionName = 'picture'; });
  walk.finished.finally(() => { $('well').style.viewTransitionName = ''; $('big').style.viewTransitionName = ''; });
  walk.ready.catch(() => {});
};
new ResizeObserver(() => { if (detail) drawStage(); }).observe($('map-box'));

// -- PCs
const upper = s => s.charAt(0).toUpperCase() + s.slice(1);
const doing = w => w.task ? [upper(w.task.progress && w.task.what || w.task.message || 'Starting'), w.task.name].join(', ') + (w.task.device === 'cpu' ? ', on the processor' : '')
  : w.state === 'offline' ? 'Last seen ' + clock(w.last_seen) : PC[w.state][0];
const gpu = w => (w.stats.gpus || [])[0] || {};
const load = w => w.state === 'offline' ? null : w.task && w.task.device === 'cpu' || gpu(w).load == null ? w.stats.cpu : gpu(w).load;
const lit = w => (w.state === 'rendering' ? .36 + .42 * (load(w) || 0) / 100 : w.state === 'ready' ? .07 : 0).toFixed(2);       // how brightly a slab shines
const pulse = w => [gpu(w).load != null && `${Math.round(gpu(w).load)}% load`, gpu(w).temp != null && `${Math.round(gpu(w).temp)} °C`].filter(Boolean).join(', ') || PC[w.state][0];
function drawPcs() {
  const all = farm.workers, busy = all.filter(w => w.state === 'rendering').length, one = all.length === 1 && all[0];
  show($('pcs-title'), !all.length ? html`No PC has <i>joined yet</i>` : one ? html`${one.name}, <i>${PC[one.state][0].toLowerCase()}</i>` : html`${spoken(all.length)} PCs, <i>${busy === all.length ? 'all rendering' : busy ? spoken(busy).toLowerCase() + ' rendering' : 'none rendering'}</i>`);
  $('slabs').style.setProperty('--half', all.length % 2 ? 1 : 0);
  show($('slabs'), html`${one ? [slab(one, false), solo(one)] : all.map(w => slab(w, true))}<span class="dim" data-key="dim"></span>`);
}
function slab(w, words) {
  const n = load(w);
  return html`<button class="pc ${w.state}${!words && ' alone'}" data-key="${w.id}" data-pc="${w.id}" style="--lit:${lit(w)};--i:${farm.workers.indexOf(w)}" aria-label="${w.name}, ${doing(w)}">
    ${words && html`<span class="top"><b title="${w.name}">${w.name}</b><small>${PC[w.state][0]}</small></span>
    <span class="low">${n != null && html`<span class="load" style="display:block">${Math.round(n)}<i>%</i></span>`}<small>${card(w)}</small>${(w.task || w.state === 'offline') && html`<small class="task">${doing(w)}</small>`}</span>`}</button>`;
}
function solo(w) {
  const g = gpu(w), gauge = (label, value) => value != null && html`<span><em>${value}</em>${label}</span>`;
  return html`<div class="solo" data-key="solo"><p>${w.task ? doing(w) : PC[w.state][0]}</p><small>${card(w)}${w.info.ram && `, ${w.info.ram} GB RAM`}</small>
    ${w.state !== 'offline' && html`<div class="gauges">${gauge('Graphics card', g.load == null ? null : Math.round(g.load) + '%')}${gauge('Card memory', g.used == null ? null : (g.used / 1024).toFixed(1) + ' GB')}
      ${gauge('Processor', w.stats.cpu == null ? null : Math.round(w.stats.cpu) + '%')}${gauge('Temperature', g.temp == null ? null : Math.round(g.temp) + '°')}</div>`}</div>`;
}
function drawFarm() {
  const f = farm, top = f.jobs.find(j => j.status === 'running');
  $('pcs-link').textContent = f.workers.length === 1 ? 'PC' : 'PCs';
  $('summary').textContent = f.workers.some(w => w.info.demo) ? 'Demo with simulated PCs and pictures' : '';
  document.title = top ? `${share(top)}% ${top.name}, Render Hub` : 'Render Hub';
}
function drawPc() {
  const w = farm.workers.find(x => x.id === openPc);
  if (!w) return;
  const soft = w.info.software || {}, c = w.info.checked || {}, on = v => v && new Safe('checked');
  const has = [...(soft.max || []).map(v => '3ds Max ' + v), ...(soft.unreal || []).map(v => 'Unreal ' + v), (soft.vantage || []).length > 0 && 'Vantage'].filter(Boolean);
  const test = (k, text) => k in c && html`<li class="state">${icon(c[k] ? 'good' : 'bad')}${text}</li>`;
  show($('pc-body'), html`<div class="head"><h2 id="pc-name">${w.name}</h2><button class="plain" data-close>Close</button></div>
    <dl class="facts"><dt>Now<dd>${doing(w)}<dt>Card<dd>${(w.info.gpus || []).map(g => g.name + ', ' + Math.round(g.total / 1024) + ' GB').join('; ') || 'None found'}
      <dt>RAM<dd>${w.info.ram ? w.info.ram + ' GB' : 'Unknown'}<dt>Driver<dd>${(w.info.gpus || [])[0]?.driver || 'Unknown'}<dt>Programs<dd>${has.join(', ') || 'Neither 3ds Max nor Unreal'}
      <dt>Can share one still<dd>${(w.info.helpers || []).map(h => ({vray: 'V-Ray', vray_gpu: 'V-Ray GPU', corona: 'Corona'}[h])).join(', ') || 'No helper program found'}
      <dt>Check this PC<dd>${Object.keys(c).length ? html`<ul>${test('render', 'Renders with 3ds Max')}${test('textures', 'Finds textures next to a scene copy')}${test('processor', 'V-Ray GPU can use the processor')}${test('vantage', 'Renders with Vantage')}</ul>` : 'Not run yet. It is in the Render Hub folder on that PC.'}</dl>
    <form id="pc-form"><label class="check"><input type="checkbox" name="enabled" ${on(w.enabled)}><span>Use this PC for rendering</span></label>
    <label class="check"><input type="checkbox" name="idle_only" ${on(w.idle_only)}><span>Only when nobody has used it for 10 minutes</span></label>
    <label>Only between these hours<input name="hours" value="${w.hours}" placeholder="19:00-08:00"></label>
    <p class="wrong" role="alert"></p>
    <div class="foot">${w.state === 'offline' && html`<button type="button" class="plain" data-remove>Remove this PC</button>`}<button class="go">Save</button></div></form>`);
}

// -- keeping up to date
let failures = 0;
async function refresh() {
  try {
    farm = await call('/api/state');
    failures = 0;
    if (!farm.jobs.some(j => j.id === chosen)) { chosen = farm.jobs.length ? farm.jobs[0].id : null; picked = null; }
    const id = chosen, got = id == null ? null : await call('/api/jobs/' + id);
    if (id === chosen) { detail = got; draw(); }
  } catch (e) { failures++; if (!(e instanceof TypeError)) console.warn(e); }
  $('trouble').hidden = failures < 3 || !$('door').hidden;
  $('trouble').textContent = 'The controller is not answering. PCs keep rendering and report back when it returns.';
}
function open(id) {
  if (id !== chosen) picked = null;
  chosen = id;
  return travel('now', async () => { await refresh(); go('now'); });
}

async function door() {
  const s = await fetch('/api/session').then(r => r.json()).catch(() => null), out = !s || !s.signed_in, f = $('door-form');
  $('tools').hidden = out;
  $('door').hidden = !s || s.signed_in;
  if (out) { document.body.dataset.view = 'now'; document.body.toggleAttribute('data-empty', true); Water.empty(true); }
  for (const v of ['now', 'renders', 'pcs']) $(v).hidden = out || v !== view;
  if (!s) { failures = 3; $('trouble').hidden = false; $('trouble').textContent = 'The controller is not answering.'; return false; }
  $('door-title').textContent = s.set_up ? 'Sign in' : 'Choose a password';
  $('door-text').textContent = s.set_up ? '' : s.local ? 'Everyone who uses this dashboard signs in with it.' : 'Open the dashboard on the controller PC itself to choose the first password.';
  $('door-field').hidden = !s.set_up && !s.local;
  f.password.autocomplete = s.set_up ? 'current-password' : 'new-password';
  f.dataset.path = s.set_up ? '/api/login' : '/api/setup';
  if (out) $('summary').textContent = '';
  return s.signed_in;
}
$('door-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target, wrong = f.querySelector('.wrong');
  wrong.textContent = '';
  if (f.password.value.length < 8) { wrong.textContent = 'The password has at least 8 characters.'; return; }
  try { await call(f.dataset.path, {password: f.password.value}); f.reset(); if (await door()) { await refresh(); go('now'); } } catch (err) { wrong.textContent = err.message; }
};

// -- new render and settings
const form = $('new-form');
function shape() {
  const type = form.type.value, [kind, mode] = type.split(':');
  form.querySelectorAll('[data-for]').forEach(el => { el.hidden = !el.dataset.for.split(' ').some(x => x === type || x === kind || x === mode); });
  $('ram-field').hidden = kind !== 'max' || !form.processor.value;
}
const options = (list, value) => put(list.map(([v, t]) => html`<option value="${v}" ${v === value && new Safe('selected')}>${t}</option>`));
function openNew() {
  const versions = [...new Set(farm.workers.flatMap(w => (w.info.software || {}).max || []))].sort().reverse();
  form.version.innerHTML = options(versions.length ? versions.map(v => [v, v]) : [['', 'No PC with 3ds Max yet']], form.version.value);
  form.lead.innerHTML = options(farm.workers.map(w => [w.id, w.name]), form.lead.value || farm.options.lead);
  form.querySelector('.wrong').textContent = '';
  shape();
  $('new-dialog').showModal();
}
form.onchange = shape;
form.onsubmit = async e => {
  e.preventDefault();
  const d = {}, [kind, mode] = form.type.value.split(':');
  for (const el of form.elements) if (el.name && el.name !== 'type' && !el.closest('[data-for][hidden]')) d[el.name] = el.type === 'checkbox' ? el.checked : el.value;
  Object.assign(d, {kind, mode});
  if (kind === 'unreal') d.scene = d.scene_u;
  delete d.scene_u;
  try {
    const {id} = await call('/api/jobs', d);
    form.name.value = '';
    $('new-dialog').close();
    open(id);
  } catch (err) { form.querySelector('.wrong').textContent = err.message; }
};
function openSettings() {
  const f = $('settings-form'), o = farm.options;
  f.lead.innerHTML = options([['', 'Off'], ...farm.workers.map(w => [w.id, 'On, led by ' + w.name])], o.lead);
  for (const k of ['store', 'keep_days', 'limit_max', 'limit_vantage']) f[k].value = k.startsWith('limit_') ? o[k] || '' : o[k];
  $('store-hint').textContent = farm.alone ? 'You can leave this empty while Render Hub works on this PC only. The copies then stay on this PC.' : 'Every PC has to reach it. The panel in 3ds Max saves a copy of the scene there for each render.';
  f.querySelector('.wrong').textContent = '';
  $('settings-dialog').showModal();
}
$('settings-form').onsubmit = async e => {
  e.preventDefault();
  const f = e.target;
  try { await call('/api/options', Object.fromEntries(new FormData(f))); $('settings-dialog').close(); refresh(); } catch (err) { f.querySelector('.wrong').textContent = err.message; }
};
function ask(text, yes) {
  $('ask-text').textContent = text;
  $('ask-yes').textContent = yes;
  $('ask').returnValue = '';
  $('ask').showModal();
  return new Promise(done => { $('ask').onclose = () => done($('ask').returnValue === 'yes'); });
}
$('ask-yes').onclick = () => $('ask').close('yes');

document.addEventListener('submit', async e => {
  if (e.target.id !== 'pc-form') return;
  e.preventDefault();
  const f = e.target;
  try { await call('/api/workers/' + openPc, {enabled: f.enabled.checked, idle_only: f.idle_only.checked, hours: f.hours.value}); $('pc-dialog').close(); refresh(); }
  catch (err) { f.querySelector('.wrong').textContent = err.message; }
});
document.addEventListener('change', async e => {
  if (!('priority' in e.target.dataset)) return;
  try { await call('/api/jobs/' + chosen, {action: 'priority', value: e.target.value}); } catch (err) { await ask(err.message, 'OK'); }
  refresh();
});
document.addEventListener('click', async e => {
  if (e.target instanceof HTMLDialogElement && !['new-dialog', 'settings-dialog', 'viewer'].includes(e.target.id)) return e.target.close();
  const b = e.target.closest('button');
  if (!b) return;
  const d = b.dataset;
  if (!farm && !('close' in d) && b.id !== 'out') return;            // nothing has arrived from the controller yet
  if ('close' in d) b.closest('dialog').close();
  else if (d.view) travel(d.view, () => go(d.view));
  else if ('details' in d) { $('job-more').replaceChildren(); $('details').showModal(); drawMore(detail); }
  else if (d.step) step(+d.step);
  else if (b.id === 'out') { await call('/api/logout', {}).catch(() => {}); $('settings-dialog').close(); door(); }
  else if (b.id === 'new') openNew();
  else if (b.id === 'settings') openSettings();
  else if (b.id === 'add-pc' || 'add' in d) {
    $('add-alone').hidden = !farm.alone; $('add-steps').hidden = farm.alone;
    $('add-address').textContent = location.origin.replace(/localhost|127\.0\.0\.1/, farm.host);
    $('add-dialog').showModal();
  } else if (d.pc) { openPc = d.pc; $('pc-body').replaceChildren(); drawPc(); $('pc-dialog').showModal(); }
  else if (d.open) open(+d.open);
  else if (d.pic) pick(+d.pic);
  else if (d.log) {
    const address = '/api/tasks/' + d.log + '/log', r = await fetch(address).catch(() => null);
    $('log').textContent = !r ? 'The controller is not answering. Try again in a moment.' : r.ok ? await r.text() : (await r.json()).error;
    $('log-link').href = address; $('log-link').hidden = !r || !r.ok;
    $('log-dialog').showModal();
    $('log').scrollTop = $('log').scrollHeight;
  } else if (d.act) {
    const j = detail;
    if (d.act === 'cancel' && !await ask(`Cancel ${j.name}? Finished pictures stay in the output folder.`, 'Cancel the render')) return;
    if (d.act === 'delete') $('details').close();
    try { await call('/api/jobs/' + j.id, {action: d.act}); } catch (err) { await ask(err.message, 'OK'); }
    refresh();
  } else if ('remove' in d && await ask('Remove this PC from the farm?', 'Remove it')) {
    try { await call('/api/workers/' + openPc, {remove: true}); $('pc-dialog').close(); } catch (err) { await ask(err.message, 'OK'); }
    refresh();
  }
});

$('slabs').onpointermove = e => {
  const first = $('slabs').querySelector('.pc').getBoundingClientRect(), box = $('slabs');
  box.style.setProperty('--at', ((e.clientX - first.left) / first.width - .5).toFixed(2));
  box.style.setProperty('--on', e.pointerType === 'mouse' ? 1 : 0);
};
$('slabs').onpointerleave = () => $('slabs').style.setProperty('--on', 0);
document.addEventListener('keydown', e => {
  const d = {ArrowRight: 1, ArrowLeft: -1}[e.key];
  if (d && view === 'now' && detail && !document.querySelector('dialog[open]') && !/INPUT|SELECT|TEXTAREA|CANVAS/.test(e.target.tagName)) step(d);
});

// The water answers the pointer
addEventListener('pointerdown', e => { if (view === 'now' && !document.querySelector('dialog[open]')) Water.drop(e.clientX, e.clientY); }, {passive: true});
addEventListener('pointermove', e => { if (view === 'now' && !document.querySelector('dialog[open]')) Water.stroke(e.clientX, e.clientY); }, {passive: true});

// The place shifts a little with the pointer. It only moves while the pointer does.
if (matchMedia('(prefers-reduced-motion: no-preference) and (hover: hover)').matches) {
  let want = [0, 0], at = [0, 0], moving = false;
  const step = () => {
    at = at.map((v, i) => v + (want[i] - v) * .07);
    $('world').style.transform = `translate(${(-9 * at[0]).toFixed(2)}px, ${(-6 * at[1]).toFixed(2)}px)`;
    $('screen').style.transform = `translate(${(7 * at[0]).toFixed(2)}px, 0)`;
    moving = at.some((v, i) => Math.abs(want[i] - v) > .004);
    if (Water.quiet()) Water.draw();                      // the mirrored picture stays under the real one
    if (moving) requestAnimationFrame(step);
  };
  addEventListener('pointermove', e => {
    want = view === 'now' ? [e.clientX / innerWidth * 2 - 1, e.clientY / innerHeight * 2 - 1] : [0, 0];
    if (!moving) { moving = true; requestAnimationFrame(step); }
  }, {passive: true});
}

function route() {
  const at = location.hash.slice(1);
  if (at === 'renders' || at === 'pcs') { if (at !== view) go(at); } else if (+at && +at !== chosen && farm) open(+at);
}
window.addEventListener('hashchange', route);

(async () => {
  if (['#renders', '#pcs'].includes(location.hash)) document.body.dataset.view = location.hash.slice(1);
  const at = location.hash.slice(1);
  chosen = +at || null;
  if (await door()) { await refresh(); go(at === 'renders' || at === 'pcs' ? at : 'now'); }
  for (;;) { await new Promise(r => setTimeout(r, 2000)); if ($('door').hidden && !document.hidden) await refresh(); }
})();
