// Phase 7 client dashboard. Plain JS, no build step, no CDN. Every call sends the user's JWT; the
// server decides the tenant and which tabs the role may open (GET /api/dashboard/tabs).
'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmt = (v, d = 0) => v === null || v === undefined || Number.isNaN(v) ? '–' : Number(v).toLocaleString(undefined, {maximumFractionDigits: d, minimumFractionDigits: d});
const pctf = v => v === null || v === undefined ? '–' : (v * 100).toFixed(1) + '%';
const usd = v => v === null || v === undefined ? '–' : '$' + Number(v).toFixed(Number(v) < 1 ? 5 : 2);
const ms = v => v === null || v === undefined ? '–' : (v >= 1000 ? (v / 1000).toFixed(2) + ' s' : Math.round(v) + ' ms');
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : '–';

let token = sessionStorage.getItem('rag_token');
let ctx = null;                       // GET /api/dashboard/tabs
let current = null;
let days = Number(sessionStorage.getItem('rag_days') || 14);
const loaded = {};
const authH = () => ({'Authorization': 'Bearer ' + token});
const show = (el, on) => (typeof el === 'string' ? $(el) : el).classList.toggle('hidden', !on);

async function api(path, opts = {}) {
  const r = await fetch(path, {...opts, headers: {...(opts.headers || {}), ...authH()}});
  if (r.status === 401) { loggedOut('Session ended, log in again.'); throw new Error('logged out'); }
  let d = null;
  try { d = await r.json(); } catch (e) { d = {}; }
  if (!r.ok) { const e = new Error(typeof d.detail === 'string' ? d.detail : r.statusText); e.status = r.status; e.data = d; throw e; }
  return d;
}

// ---------------------------------------------------------------- login
function loggedOut(msg) {
  token = null; ctx = null; sessionStorage.removeItem('rag_token');
  ['who', 'tabs'].forEach(id => show(id, false));
  document.querySelectorAll('section.tab').forEach(s => show(s, false));
  show('drawer', false); show('login', true);
  $('lerr').textContent = msg || '';
  fetch('/api/auth/demo-users').then(r => r.json()).then(d => {
    $('demo').innerHTML = 'Demo logins (password in the README):' + d.users.map(u =>
      `<a data-u="${esc(u.username)}">${esc(u.username)} · ${esc(u.tenant)} · ${esc(u.role)}</a>`).join('');
    document.querySelectorAll('#demo a').forEach(a => a.onclick = () => { $('u').value = a.dataset.u; $('p').focus(); });
  }).catch(() => {});
}

async function login() {
  const r = await fetch('/api/auth/login', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({username: $('u').value, password: $('p').value})});
  const d = await r.json();
  if (!r.ok) { $('lerr').textContent = d.detail || 'login failed'; return; }
  token = d.access_token; sessionStorage.setItem('rag_token', token);
  $('p').value = '';
  start();
}
$('lbtn').onclick = login;
$('p').addEventListener('keydown', e => { if (e.key === 'Enter') login(); });

const TAB_NAMES = {chat: 'Chat', overview: 'Overview', evaluation: 'Evaluation', quality: 'Quality', retrieval: 'Retrieval', models: 'Models',
  reliability: 'Reliability', traces: 'Traces', admin: 'Admin'};

async function start() {
  try { ctx = await api('/api/dashboard/tabs'); } catch (e) { return; }
  const u = ctx.user;
  show('login', false); show('who', true); show('tabs', true);
  $('who').innerHTML = `${esc(u.name)} · <span class="pill">${esc(u.tenant_code)}</span> ${esc(u.tenant_name)} · <span class="pill">${esc(u.role)}</span> clearance ${u.clearance} · <a id="out">log out</a>`;
  $('out').onclick = () => loggedOut();
  const nav = $('tabs');
  nav.innerHTML = ctx.tabs.map(t => `<button data-tab="${t}">${TAB_NAMES[t]}</button>`).join('') +
    `<span class="spacer"></span><label>period <select id="days">${[1, 7, 14, 30, 90].map(n => `<option value="${n}" ${n === days ? 'selected' : ''}>last ${n} day${n > 1 ? 's' : ''}</option>`).join('')}</select></label>`;
  nav.querySelectorAll('button[data-tab]').forEach(b => b.onclick = () => openTab(b.dataset.tab));
  $('days').onchange = e => { days = Number(e.target.value); sessionStorage.setItem('rag_days', days); Object.keys(loaded).forEach(k => delete loaded[k]); openTab(current); };
  show('tmine-l', ctx.traces_scope === 'tenant');
  const want = (location.hash || '').slice(1);
  openTab(ctx.tabs.includes(want) ? want : 'chat');
}

function openTab(t) {
  if (!ctx || !ctx.tabs.includes(t)) t = 'chat';
  current = t;
  history.replaceState(null, '', '#' + t);
  document.querySelectorAll('#tabs button[data-tab]').forEach(b => b.classList.toggle('on', b.dataset.tab === t));
  document.querySelectorAll('section.tab').forEach(s => show(s, s.id === 'tab-' + t));
  if (!loaded[t]) { loaded[t] = true; (LOADERS[t] || (() => {}))(); }
  else if (t === 'evaluation') evLive();   // coming back to the tab: fresh live numbers at once
  if (t === 'chat') $('q').focus();
}

async function load(el, fn) {
  el.innerHTML = '<div class="note">loading…</div>';
  try { await fn(); } catch (e) {
    if (e.message === 'logged out') return;
    el.innerHTML = `<div class="card denied">${e.status === 403 ? 'Your role may not open this: ' : 'Could not load: '}${esc(e.message)}</div>`;
  }
}

// ---------------------------------------------------------------- charts (SVG, no library)
function chart(rows, series, {title = '', kind = 'line', fmtY = v => fmt(v), height = 170} = {}) {
  const W = 560, H = height, L = 46, R = 10, T = 22, B = 26;
  const xs = rows.map(r => r.day);
  const vals = rows.flatMap(r => series.map(s => r[s.key])).filter(v => v !== null && v !== undefined);
  const max = Math.max(1e-9, ...vals, 0);
  const x = i => L + (xs.length <= 1 ? (W - L - R) / 2 : i * (W - L - R) / (xs.length - 1));
  const y = v => T + (H - T - B) * (1 - v / max);
  let g = `<text class="title" x="${L}" y="14">${esc(title)}</text>`;
  for (let k = 0; k <= 3; k++) {
    const v = max * k / 3, yy = y(v);
    g += `<line x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}" stroke="#eaecf0"/><text x="${L - 4}" y="${yy + 3}" text-anchor="end">${esc(fmtY(v))}</text>`;
  }
  const step = Math.max(1, Math.ceil(xs.length / 7));
  xs.forEach((d, i) => { if (i % step === 0 || i === xs.length - 1) g += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${esc((d || '').slice(5))}</text>`; });
  const colors = ['#1f5fbf', '#b42318', '#7a5af8', '#067647', '#b54708'];
  series.forEach((s, si) => {
    const c = s.color || colors[si % colors.length];
    if (kind === 'bar') {
      const bw = Math.max(2, (W - L - R) / Math.max(1, xs.length) * 0.7 / series.length);
      rows.forEach((r, i) => { const v = r[s.key]; if (v) g += `<rect x="${x(i) - bw * series.length / 2 + si * bw}" y="${y(v)}" width="${bw}" height="${Math.max(0, y(0) - y(v))}" fill="${c}" opacity=".85"><title>${esc(r.day)} ${esc(s.label)}: ${esc(fmtY(v))}</title></rect>`; });
    } else {
      let d = '', pen = false;
      rows.forEach((r, i) => { const v = r[s.key]; if (v === null || v === undefined) { pen = false; return; } d += (pen ? 'L' : 'M') + x(i) + ' ' + y(v) + ' '; pen = true;
        g += `<circle cx="${x(i)}" cy="${y(v)}" r="2.5" fill="${c}"><title>${esc(r.day)} ${esc(s.label)}: ${esc(fmtY(v))}</title></circle>`; });
      g += `<path d="${d}" fill="none" stroke="${c}" stroke-width="1.8"/>`;
    }
  });
  const legend = series.length > 1 ? series.map((s, si) => `<span class="note"><span style="color:${s.color || colors[si % colors.length]}">■</span> ${esc(s.label)}</span>`).join(' ') : '';
  return `<div class="chart card"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">${g}</svg>${legend}</div>`;
}

const kpi = (label, value, cls = '') => `<div class="kpi ${cls}"><div class="v">${value}</div><div class="l">${esc(label)}</div></div>`;
function table(cols, rows, {cls = '', rowCls = () => '', onclick = false} = {}) {
  return `<table class="t ${cls}"><tr>${cols.map(c => `<th class="${c.n ? 'n' : ''}">${esc(c.h)}</th>`).join('')}</tr>${
    rows.map((r, i) => `<tr class="${rowCls(r)} ${onclick ? 'click' : ''}" data-i="${i}">${cols.map(c => `<td class="${c.n ? 'n' : ''} ${c.cls || ''}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join('')}</tr>`).join('') ||
    `<tr><td colspan="${cols.length}" class="note">nothing in this period</td></tr>`}</table>`;
}

// ---------------------------------------------------------------- Overview
async function loadOverview() {
  const el = $('tab-overview');
  await load(el, async () => {
    const d = await api('/api/dashboard/overview?days=' + days), k = d.kpis;
    el.innerHTML = `<h2>Overview · ${esc(ctx.user.tenant_name)} · last ${d.days} day${d.days > 1 ? 's' : ''}</h2>
      <div class="kpis">${kpi('questions', fmt(k.queries))}${kpi('people asking', fmt(k.users))}${kpi('p50 latency', ms(k.p50_ms))}
        ${kpi('p95 latency', ms(k.p95_ms), k.p95_ms > 5000 ? 'warn' : '')}${kpi('error rate', pctf(k.error_rate), k.error_rate > 0.02 ? 'bad' : 'good')}
        ${kpi('answers with a fallback', pctf(k.degraded_rate), k.degraded_rate > 0.1 ? 'warn' : '')}${kpi('blocked by guardrails or gateway', fmt(k.blocked))}
        ${kpi('rate-limited (429)', fmt(k.rate_limited), k.rate_limited ? 'warn' : '')}${kpi('LLM cost', usd(k.cost_usd))}${kpi('cost per question', usd(k.cost_per_query_usd))}</div>
      <div class="grid2">
        ${chart(d.by_day, [{key: 'queries', label: 'questions'}], {title: 'Questions per day', kind: 'bar'})}
        ${chart(d.by_day, [{key: 'p50_ms', label: 'p50'}, {key: 'p95_ms', label: 'p95', color: '#b54708'}], {title: 'Latency per day', fmtY: ms})}
        ${chart(d.by_day, [{key: 'error_rate', label: 'error rate', color: '#b42318'}], {title: 'Error rate per day', fmtY: v => (v * 100).toFixed(1) + '%'})}
        ${chart(d.by_day, [{key: 'cost_usd', label: 'cost', color: '#7a5af8'}], {title: 'LLM cost per day (USD)', kind: 'bar', fmtY: v => '$' + v.toFixed(4)})}
      </div>
      <div class="card"><h3>By day</h3>${table([{h: 'day', k: 'day'}, {h: 'questions', k: 'queries', n: 1}, {h: 'errors', k: 'errors', n: 1},
        {h: 'error rate', n: 1, f: r => pctf(r.error_rate)}, {h: 'p50', n: 1, f: r => ms(r.p50_ms)}, {h: 'p95', n: 1, f: r => ms(r.p95_ms)},
        {h: 'degraded', k: 'degraded', n: 1}, {h: 'blocked', k: 'blocked', n: 1}, {h: '429', k: 'rate_limited', n: 1}, {h: 'cost', n: 1, f: r => usd(r.cost_usd)}],
        d.by_day.slice().reverse().filter(r => r.queries || r.rate_limited || r.cost_usd))}
        <div class="note">${d.notes.map(esc).join(' ')} By endpoint: ${Object.entries(k.by_endpoint).map(([a, b]) => esc(a) + ' ' + b).join(', ') || '–'}.</div></div>`;
  });
}

// ---------------------------------------------------------------- Quality
const METRICS = ['faithfulness', 'answer_relevance', 'context_precision', 'context_recall', 'answer_correctness', 'refusal_accuracy', 'false_refusal_rate'];
async function loadQuality() {
  const el = $('tab-quality');
  await load(el, async () => {
    const d = await api('/api/dashboard/quality?days=' + Math.max(days, 30));
    const runs = d.eval.latest.map(r => `<div class="card"><h3>${esc(r.set)} · judge ${esc(r.judge)} · ${esc(r.endpoint)} · ${when(r.ts)}
        ${r.gate ? (r.gate.ok ? '<span class="badge ok">gate passed</span>' : '<span class="badge bad">gate failed</span>') : ''}</h3>
      ${r.judge_note ? `<div class="note">${esc(r.judge_note)}</div>` : ''}
      <div class="kpis">${METRICS.map(m => kpi(m.replace(/_/g, ' '), r.summary && r.summary[m] !== undefined && r.summary[m] !== null ? Number(r.summary[m]).toFixed(3) : '–')).join('')}</div>
      ${r.gate && r.gate.failures && r.gate.failures.length ? `<div class="guard block">${r.gate.failures.map(esc).join('<br>')}</div>` : ''}
      <details><summary>by question category</summary>${table([{h: 'category', k: 'cat'}, {h: 'n', k: 'n', n: 1},
        ...['faithfulness', 'answer_relevance', 'context_recall', 'answer_correctness'].map(m => ({h: m.replace(/_/g, ' '), n: 1, f: x => x[m] === null || x[m] === undefined ? '–' : Number(x[m]).toFixed(3)}))],
        Object.entries(r.by_category || {}).map(([cat, v]) => ({cat, ...v})))}</details></div>`).join('') || '<div class="card note">No saved eval runs yet: run python scripts/eval_answers.py</div>';
    const hist = d.eval.history.map(h => ({...h, day: (h.set || '') + ' ' + new Date(h.ts * 1000).toISOString().slice(5, 16).replace('T', ' ')}));
    const fb = d.feedback, live = d.live;
    el.innerHTML = `<h2>Answer quality</h2><div class="note">${esc(d.eval.note)}</div>${runs}
      ${hist.length > 1 ? chart(hist, [{key: 'answer_correctness', label: 'answer correctness'}, {key: 'faithfulness', label: 'faithfulness', color: '#067647'}, {key: 'context_recall', label: 'context recall', color: '#7a5af8'}], {title: 'Eval runs over time', fmtY: v => v.toFixed(2)}) : ''}
      <h2>User feedback · last ${d.days} days</h2>
      <div class="kpis">${kpi('thumbs up', fmt(fb.summary.up), 'good')}${kpi('thumbs down', fmt(fb.summary.down), fb.summary.down ? 'bad' : '')}${kpi('up rate', pctf(fb.summary.up_rate))}
        ${kpi('live answers scored', fmt(live.samples))}${kpi('live faithfulness (offline scorer)', live.faithfulness === null ? '–' : live.faithfulness)}${kpi('judged by an LLM', fmt(live.judged))}</div>
      <div class="grid2">${chart(fb.by_day.map(x => ({...x})), [{key: 'up', label: 'up', color: '#067647'}, {key: 'down', label: 'down', color: '#b42318'}], {title: 'Feedback per day', kind: 'bar'})}
        ${chart(live.by_day, [{key: 'faithfulness', label: 'faithfulness', color: '#067647'}], {title: 'Live answer faithfulness per day', fmtY: v => v.toFixed(2)})}</div>
      <div class="card"><h3>Latest feedback</h3><div class="scroll">${table([{h: 'when', f: r => when(r.ts)}, {h: 'rating', f: r => r.rating === 'up' ? '👍' : '👎'}, {h: 'role', k: 'role'},
        {h: 'comment', k: 'comment'}, {h: 'trace', f: r => `<a data-trace="${esc(r.trace_id)}">${esc(r.trace_id)}</a>`}], fb.entries.slice(0, 100))}</div></div>
      <div class="card"><h3>Sampled live answers</h3><div class="scroll">${table([{h: 'when', f: r => when(r.ts)}, {h: 'endpoint', k: 'endpoint'}, {h: 'why sampled', k: 'reason'},
        {h: 'faithfulness', n: 1, f: r => r.faithfulness === null ? '–' : Number(r.faithfulness).toFixed(2)}, {h: 'LLM judge', n: 1, f: r => r.judge_faithfulness === null ? '–' : Number(r.judge_faithfulness).toFixed(2)},
        {h: 'feedback', k: 'feedback'}, {h: 'trace', f: r => `<a data-trace="${esc(r.trace_id)}">${esc(r.trace_id)}</a>`}], d.samples)}</div></div>`;
    linkTraces(el);
  });
}

// ---------------------------------------------------------------- Evaluation (offline runs + live questions)
const ev = {off: null, live: null, set: sessionStorage.getItem('rag_ev_set') || '', hours: Number(sessionStorage.getItem('rag_ev_hours') || 24),
  auto: sessionStorage.getItem('rag_ev_auto') !== 'off', timer: null, busy: false, every: 15000};
const f3 = v => v === null || v === undefined ? '–' : Number(v).toFixed(3);
const WRITER = {model: 'a real model', fallback: 'the extractive fallback (no LLM)', cache: 'the answer cache', none: 'no answer', blocked: 'blocked'};
const writerBadge = w => `<span class="badge ${w === 'model' ? 'model' : w === 'fallback' ? 'warn' : w === 'blocked' ? 'bad' : ''}">${esc(w === 'model' ? 'model' : w)}</span>`;
const runWhen = r => `${when(r.ts)}${r.source === 'older file' ? ' <span class="tag">older file</span>' : ''}`;

async function loadEvaluation() {
  const el = $('ev-off');
  await load(el, async () => { ev.off = await api('/api/dashboard/evaluation/offline'); renderOffline(); });
  await evLive();
  if (ev.timer) clearInterval(ev.timer);
  ev.timer = setInterval(() => { if (current === 'evaluation' && ev.auto && !document.hidden) evLive(); }, ev.every);
}

function writersLine(r) {
  const who = Object.entries(r.answered_by || {}).map(([k, n]) => `${esc(k)} ${n}`).join(' · ');
  if (!r.real_model) return `<div class="guard block">These answers came from the extractive fallback (no LLM), so the generation numbers say nothing about the model. Answers: ${who || '–'}.</div>`;
  const warn = r.valid_for_model_metrics === false ? ' <span class="badge bad">too many fallback answers for model metrics</span>' : '';
  return `<div class="note">Answers written by: ${who}. Headline numbers: ${esc(r.headline)}.${warn}</div>`;
}

function renderOffline() {
  const d = ev.off, el = $('ev-off');
  if (!d.sets.length) { el.innerHTML = `<h2>Offline · test sets</h2><div class="card note">No saved eval runs yet. Run:<br>${d.how_to_run.map(c => `<code>${esc(c)}</code>`).join('<br>')}</div>`; renderCompare(); return; }
  if (!d.sets.includes(ev.set)) ev.set = d.sets.includes('holdout120') ? 'holdout120' : d.sets[d.sets.length - 1];
  const A = d.answers.latest.filter(r => r.set === ev.set).sort((a, b) => (b.ts || 0) - (a.ts || 0));
  const R = d.retrieval.latest.filter(r => r.set === ev.set);
  const G = d.routing.latest.filter(r => r.set === ev.set);
  const ans = A.map(r => `<div class="card"><h3>Generation · ${esc(r.set)} · ${esc(r.mode)} run · judge ${esc(r.judge)} · ${runWhen(r)}
      ${r.real_model ? '<span class="badge model">real model</span>' : '<span class="badge warn">extractive fallback</span>'}
      ${r.gate ? (r.gate.ok ? '<span class="badge ok">gate passed</span>' : '<span class="badge bad">gate failed</span>') : ''}</h3>
    ${writersLine(r)}${r.judge_note ? `<div class="note">${esc(r.judge_note)}</div>` : ''}
    <div class="kpis">${kpi('answer correctness', f3(r.metrics.answer_correctness))}${kpi('faithfulness', f3(r.metrics.faithfulness))}
      ${kpi('hallucination rate', pctf(r.hallucination_rate), r.hallucination_rate > 0.1 ? 'bad' : r.hallucination_rate !== null ? 'good' : '')}
      ${kpi('answers with an unsupported claim', pctf(r.answers_with_unsupported_claim))}
      ${kpi('answer relevance', f3(r.metrics.answer_relevance))}${kpi('context precision', f3(r.metrics.context_precision))}
      ${kpi('context recall', f3(r.metrics.context_recall))}${kpi('refusal accuracy', f3(r.metrics.refusal_accuracy))}
      ${kpi('false refusal rate', pctf(r.metrics.false_refusal_rate), r.metrics.false_refusal_rate > 0.05 ? 'warn' : '')}
      ${kpi('routing accuracy (this run)', r.routing ? `${pctf(r.routing.accuracy)} <span class="note">${r.routing.ok}/${r.routing.n}</span>` : '–')}
      ${kpi('p50 latency', ms(r.latency_ms_p50))}${kpi('p95 latency', ms(r.latency_ms_p95))}
      ${kpi('cost per question', usd(r.cost_per_question_usd))}${kpi('run cost', usd(r.cost_usd))}${kpi('questions', fmt(r.questions))}</div>
    ${r.gate && r.gate.failures && r.gate.failures.length ? `<div class="guard block">${r.gate.failures.map(esc).join('<br>')}</div>` : ''}
    ${r.metrics_fallback ? `<details><summary>the fallback's answers in this run, scored apart</summary><div class="kpis">${GEN_KEYS.map(m => kpi(m.replace(/_/g, ' '), f3(r.metrics_fallback[m]))).join('')}</div></details>` : ''}
    <details><summary>by question category</summary>${table([{h: 'category', k: 'cat'}, {h: 'n', k: 'n', n: 1},
      ...['faithfulness', 'context_recall', 'answer_correctness'].map(m => ({h: m.replace(/_/g, ' '), n: 1, f: x => f3(x[m])})),
      {h: 'routing', n: 1, f: x => r.routing && r.routing.by_category[x.cat] ? `${r.routing.by_category[x.cat].ok}/${r.routing.by_category[x.cat].n}` : '–'}],
      Object.entries(r.by_category || {}).map(([cat, v]) => ({cat, ...v})))}</details>
    <div class="note">file ${esc(r.file)}</div></div>`).join('') || `<div class="card note">No answer-eval run for ${esc(ev.set)} yet: <code>python scripts/eval_answers.py --set ${esc(ev.set)}${ev.set === 'holdout120' ? ' --live' : ''}</code></div>`;
  const ret = R.map(r => `<div class="card"><h3>Retrieval · ${esc(r.set)} · ${esc(r.mode)} · ${runWhen(r)}</h3>
    <div class="note">${esc(r.principal || '')}${r.embedder ? ' · embedder ' + esc(r.embedder) : ''}${r.reranker ? ' · reranker ' + esc(r.reranker) : ''}${r.ms_per_question ? ' · ' + ms(r.ms_per_question) + ' per question' : ''} · ${fmt(r.metrics.answerable)} answerable, ${fmt(r.metrics.no_answer_n)} no-answer questions</div>
    <div class="kpis">${kpi('recall@1', f3(r.metrics['recall@1']))}${kpi('recall@3', f3(r.metrics['recall@3']))}${kpi('recall@6', f3(r.metrics['recall@6']))}
      ${kpi('MRR@10', f3(r.metrics['mrr@10']))}${kpi('all sources in top 6', f3(r.metrics['all@6']))}${kpi('in-force version first', f3(r.metrics.in_force_first))}
      ${kpi('exact-ID hit', f3(r.metrics.exact_id_hit))}${kpi('no-answer refused', f3(r.metrics.refused))}${kpi('answerable refused', fmt(r.metrics.false_refusals), r.metrics.false_refusals ? 'warn' : '')}</div>
    <details><summary>by category (top 6 hit / refused)</summary>${table([{h: 'category', k: 'c'}, {h: 'result', k: 'v', n: 1}], Object.entries(r.by_category || {}).map(([c, v]) => ({c, v})))}</details></div>`).join('')
    || `<div class="card note">No retrieval run for ${esc(ev.set)} yet: <code>python scripts/eval_retrieval.py --set ${esc(ev.set === 'test128' ? 'test' : ev.set === 'holdout30' ? 'holdout' : ev.set)}</code></div>`;
  const rou = G.map(r => `<div class="card"><h3>Routing and agent checks · ${esc(r.set)} · ${runWhen(r)}${r.routing.router ? ' · router ' + esc(r.routing.router) : ''}</h3>
    <div class="kpis">${kpi('routing accuracy', `${pctf(r.routing.accuracy)} <span class="note">${fmt(r.routing.ok)}/${fmt(r.routing.n)}</span>`, r.routing.accuracy < 0.95 ? 'warn' : 'good')}
      ${r.routing.holdout ? kpi('routing hold-out', `${fmt(r.routing.holdout.ok)}/${fmt(r.routing.holdout.n)}`) : ''}
      ${r.documents ? kpi('recall@1 through the agent', f3(r.documents['recall@1'])) + kpi('MRR@10 through the agent', f3(r.documents['mrr@10'])) : ''}
      ${r.graph ? kpi('graph supersession', `${r.graph.ok}/${r.graph.n}`) : ''}${r.sql ? kpi('SQL counts right', `${r.sql.ok}/${r.sql.n}`) : ''}
      ${r.follow_up ? kpi('follow-up turns', `${r.follow_up.ok}/${r.follow_up.n}`) : ''}${r.crag_retries !== undefined && r.crag_retries !== null ? kpi('CRAG retries', fmt(r.crag_retries)) : ''}</div>
    <details><summary>routing by category</summary>${table([{h: 'category', k: 'c'}, {h: 'right', n: 1, f: x => `${x.ok}/${x.n}`}, {h: 'accuracy', n: 1, f: x => pctf(x.n ? x.ok / x.n : null)}],
      Object.entries(r.routing.by_category || {}).map(([c, v]) => ({c, ...v})))}
      ${(r.routing.misses || []).length ? `<div class="note">misses: ${r.routing.misses.map(m => esc(JSON.stringify(m))).join(' · ')}</div>` : ''}</details></div>`).join('')
    || `<div class="card note">No routing run for ${esc(ev.set)} yet: <code>python scripts/eval_agent.py${ev.set === 'holdout120' ? ' --set holdout120' : ''}</code></div>`;
  const hA = d.answers.history.filter(h => h.set === ev.set).map(h => ({...h, day: new Date(h.ts * 1000).toISOString().slice(0, 16).replace('T', ' ')}));
  const hR = d.retrieval.history.filter(h => h.set === ev.set && h.mode === 'hybrid').map(h => ({...h, day: new Date(h.ts * 1000).toISOString().slice(0, 16).replace('T', ' ')}));
  const hG = d.routing.history.filter(h => h.set === ev.set).map(h => ({...h, day: new Date(h.ts * 1000).toISOString().slice(0, 16).replace('T', ' ')}));
  const r2 = v => v.toFixed(2);
  el.innerHTML = `<h2>Offline · test sets run before</h2>
    <div class="toolbar">question set <select id="ev-set">${d.sets.map(s => `<option ${s === ev.set ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select>
      <button class="btn ghost" id="ev-reload">reload runs</button><span class="note">${d.notes.map(esc).join(' ')}</span></div>
    ${ret}${rou}${ans}
    <div class="grid2">${hA.length > 1 ? chart(hA, [{key: 'answer_correctness', label: 'answer correctness'}, {key: 'faithfulness', label: 'faithfulness', color: '#067647'}, {key: 'hallucination_rate', label: 'hallucination rate', color: '#b42318'}], {title: 'Generation runs over time', fmtY: r2}) : ''}
      ${hR.length > 1 ? chart(hR, [{key: 'recall@1', label: 'recall@1'}, {key: 'mrr@10', label: 'MRR@10', color: '#7a5af8'}, {key: 'in_force_first', label: 'in-force first', color: '#067647'}], {title: 'Retrieval runs over time (hybrid)', fmtY: r2}) : ''}
      ${hG.length > 1 ? chart(hG, [{key: 'accuracy', label: 'routing accuracy'}], {title: 'Routing runs over time', fmtY: r2}) : ''}</div>
    <details class="card"><summary>how to add a run</summary>${d.how_to_run.map(c => `<code>${esc(c)}</code>`).join('<br>')}<div class="note">Each run is saved under data/eval_runs and shows here after "reload runs".</div></details>`;
  $('ev-set').onchange = e => { ev.set = e.target.value; sessionStorage.setItem('rag_ev_set', ev.set); renderOffline(); };
  $('ev-reload').onclick = async () => { ev.off = await api('/api/dashboard/evaluation/offline'); renderOffline(); };
  renderCompare();
}
const GEN_KEYS = ['faithfulness', 'answer_relevance', 'context_precision', 'context_recall', 'answer_correctness', 'refusal_accuracy', 'false_refusal_rate'];

async function evLive() {
  if (ev.busy) return;
  ev.busy = true;
  try { ev.live = await api('/api/dashboard/evaluation/live?hours=' + ev.hours); renderLive(); }
  catch (e) { if (e.message !== 'logged out') $('ev-live').innerHTML = `<div class="card denied">${e.status === 403 ? 'Your role may not open this: ' : 'Could not load live numbers: '}${esc(e.message)}</div>`; }
  finally { ev.busy = false; }
}

function renderLive() {
  const d = ev.live, el = $('ev-live'), g = d.generation, c = d.cache, q = d.questions;
  const prev = el.querySelector('details[data-k="recent"]');
  if (prev) ev.recentOpen = prev.open;
  const wins = [[1, 'last hour'], [6, 'last 6 hours'], [24, 'last 24 hours'], [72, 'last 3 days'], [168, 'last 7 days'], [720, 'last 30 days']];
  const m = g.by_writer.model, fb = g.by_writer.fallback, srv = c.server_since_start;
  const pctN = (r, a, b) => `${pctf(r)} <span class="note">${fmt(a)}/${fmt(b)}</span>`;
  el.innerHTML = `<h2>Live · questions asked in the app <span class="badge ok">${ev.auto ? 'live, every ' + ev.every / 1000 + ' s' : 'paused'}</span></h2>
    <div class="toolbar"><select id="ev-hours">${wins.map(([h, l]) => `<option value="${h}" ${h === ev.hours ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <label class="note"><input type="checkbox" id="ev-auto" ${ev.auto ? 'checked' : ''}> refresh every ${ev.every / 1000} s</label>
      <button class="btn ghost" id="ev-now">refresh now</button><span class="note">updated ${new Date(d.now * 1000).toLocaleTimeString()} · ${esc(ctx.user.tenant_name)} only</span></div>
    <h3>Questions and who answered</h3>
    <div class="kpis">${kpi('questions', fmt(q.asked))}${kpi('people asking', fmt(q.people))}${kpi('blocked by guardrails', fmt(q.blocked))}
      ${kpi('answered by a real model', fmt(d.writers.model || 0), 'good')}${kpi('extractive fallback (no LLM)', fmt(d.writers.fallback || 0), d.writers.fallback ? 'warn' : '')}
      ${kpi('served from the answer cache', fmt(d.writers.cache || 0))}${kpi('error rate', pctf(q.error_rate), q.error_rate > 0.02 ? 'bad' : '')}</div>
    <div class="note">by writer: ${Object.entries(d.answered_by).map(([k, n]) => `${esc(k)} ${n}`).join(' · ') || '–'}</div>
    <h3>Generation (hallucination from the output guard; correctness needs a reference answer, so it is offline only)</h3>
    <div class="kpis">${kpi('hallucination rate, all fresh answers', pctf(g.hallucination_rate), g.hallucination_rate > 0.1 ? 'bad' : g.hallucination_rate !== null ? 'good' : '')}
      ${kpi('hallucination rate, real model', pctf(m.hallucination_rate))}${kpi('hallucination rate, fallback', pctf(fb.hallucination_rate))}
      ${kpi('answers with an unsupported sentence', pctf(g.answers_with_unsupported_sentence))}${kpi('"I don\'t know" rate', pctf(g.no_answer_rate))}
      ${kpi('sampled faithfulness (offline scorer)', d.sampled.faithfulness === null ? '–' : `${f3(d.sampled.faithfulness)} <span class="note">n=${fmt(d.sampled.scored)}</span>`)}
      ${kpi('LLM-judge faithfulness', d.sampled.judge_faithfulness === null ? '–' : `${f3(d.sampled.judge_faithfulness)} <span class="note">n=${fmt(d.sampled.judged)}</span>`)}
      ${kpi('thumbs up / down', `${fmt(d.feedback.up)} / ${fmt(d.feedback.down)}`)}${kpi('thumbs-up rate', pctf(d.feedback.up_rate))}</div>
    <div class="note">guard actions: ${Object.entries(g.guard_actions).map(([k, n]) => `${esc(k)} ${n}`).join(' · ') || '–'} · checked by the guard: ${fmt(g.checked_by_guard)} of ${fmt(g.answers)} fresh answers</div>
    <h3>Retrieval, routing and cache</h3>
    <div class="kpis">${kpi('answer cache hit rate', pctN(c.answer_hit_rate, c.answer_hits, c.answer_lookups))}${kpi('embedding cache hit rate', pctN(c.embed_hit_rate, c.embed_hits, c.embed_lookups))}
      ${kpi('cache backend now', esc(c.backend_now || '–') + (c.configured === 'redis' && c.backend_now !== 'redis' ? ' <span class="note">(Redis set but not reachable)</span>' : ''), c.backend_now === 'redis' ? 'good' : '')}
      ${kpi('server answer cache, since start', pctN(srv.answer.hit_rate, srv.answer.hit || 0, (srv.answer.hit || 0) + (srv.answer.miss || 0)))}
      ${kpi('server embedding cache, since start', pctN(srv.embedding.hit_rate, srv.embedding.hit || 0, (srv.embedding.hit || 0) + (srv.embedding.miss || 0)))}
      ${kpi('questions retried by CRAG', pctf(d.retrieval.crag_retry_rate))}${kpi('average top rerank score', f3(d.retrieval.avg_top_rerank))}
      ${kpi('questions using 2+ tools', pctf(d.routing.multi_tool_rate))}</div>
    <div class="note">${esc(c.note)} ${c.enabled === false ? 'The cache is switched off (CACHE=false).' : ''}${c.items !== null && c.items !== undefined ? ' Items in the cache now: ' + fmt(c.items) + '.' : ''}</div>
    <h3>Latency and cost</h3>
    <div class="kpis">${kpi('p50 latency', ms(d.latency.p50_ms))}${kpi('p95 latency', ms(d.latency.p95_ms), d.latency.p95_ms > 5000 ? 'warn' : '')}${kpi('p99 latency', ms(d.latency.p99_ms))}
      ${kpi('p50 fresh answer', ms(d.latency.p50_fresh_ms))}${kpi('p50 cache hit', ms(d.latency.p50_cache_hit_ms))}
      ${kpi('LLM cost', usd(d.cost.total_usd))}${kpi('cost per question', usd(d.cost.per_question_usd))}${kpi('cost per model answer', usd(d.cost.per_model_answer_usd))}
      ${kpi('tokens', fmt(d.cost.tokens))}</div>
    <div class="grid2">${chart(d.series, [{key: 'model_answers', label: 'real model', color: '#1f5fbf'}, {key: 'fallback_answers', label: 'fallback', color: '#b54708'}], {title: `Answers per ${d.bucket}`, kind: 'bar'})}
      ${chart(d.series, [{key: 'p50_ms', label: 'p50'}, {key: 'p95_ms', label: 'p95', color: '#b42318'}], {title: `Latency per ${d.bucket}`, fmtY: v => ms(v)})}
      ${chart(d.series, [{key: 'hallucination_rate', label: 'hallucination rate', color: '#b42318'}, {key: 'no_answer_rate', label: '"I don\'t know" rate', color: '#b54708'}], {title: `Hallucination and no-answer rate per ${d.bucket}`, fmtY: v => (v * 100).toFixed(0) + '%'})}
      ${chart(d.series, [{key: 'cache_hit_rate', label: 'answer cache'}, {key: 'embed_hit_rate', label: 'embedding cache', color: '#7a5af8'}], {title: `Cache hit rate per ${d.bucket}`, fmtY: v => (v * 100).toFixed(0) + '%'})}
      ${chart(d.series, [{key: 'cost_usd', label: 'cost', color: '#067647'}], {title: `LLM cost per ${d.bucket}`, kind: 'bar', fmtY: v => '$' + v.toFixed(4)})}
      <div class="card"><h3>How questions were routed</h3>${table([{h: 'tools', k: 'r'}, {h: 'questions', k: 'n', n: 1}], Object.entries(d.routing.combos).map(([r, n]) => ({r, n})))}
        <div class="note">router: ${Object.entries(d.routing.router_source).map(([k, n]) => `${esc(k)} ${n}`).join(' · ') || '–'}. ${esc(d.routing.note)}</div></div></div>
    <details class="card" data-k="recent" ${ev.recentOpen === false ? '' : 'open'}><summary>Latest questions (${d.recent_scope === 'own' ? 'yours' : 'your bank\'s'})</summary><div class="scroll">${table([
      {h: 'when', f: r => when(r.ts)}, {h: 'question', f: r => esc((r.question || '').slice(0, 120))}, {h: 'tools', f: r => esc((r.routes || []).join('+'))},
      {h: 'answered by', f: r => writerBadge(r.writer) + esc(r.answered_by !== r.writer ? r.answered_by : '')},
      {h: 'latency', n: 1, f: r => ms(r.latency_ms)}, {h: 'grounded', n: 1, f: r => r.grounded_share === null ? '–' : pctf(r.grounded_share)},
      {h: 'answer', f: r => r.knows === false ? 'I don\'t know' : r.knows ? 'answered' : '–'},
      {h: 'cache', f: r => (r.cache_hit ? 'answer hit' : r.cache_hit === false ? 'miss' : '–') + (r.embed_lookups ? ` · emb ${r.embed_hits}/${r.embed_lookups}` : '')},
      {h: 'cost', n: 1, f: r => usd(r.cost_usd)}, {h: 'trace', f: r => `<a data-trace="${esc(r.trace_id)}">${esc(r.trace_id)}</a>`}], d.recent, {rowCls: r => 'st-' + r.status})}</div></details>`;
  $('ev-hours').onchange = e => { ev.hours = Number(e.target.value); sessionStorage.setItem('rag_ev_hours', ev.hours); evLive(); };
  $('ev-auto').onchange = e => { ev.auto = e.target.checked; sessionStorage.setItem('rag_ev_auto', ev.auto ? 'on' : 'off'); renderLive(); };
  $('ev-now').onclick = () => evLive();
  linkTraces(el);
  renderCompare();
}

function renderCompare() {
  const el = $('ev-compare'), o = ev.off, l = ev.live;
  if (!o || !l) { el.innerHTML = ''; return; }
  const a = o.answers.latest.filter(r => r.set === ev.set).sort((x, y) => (y.ts || 0) - (x.ts || 0))[0];
  const r = o.retrieval.latest.find(x => x.set === ev.set && x.mode === 'hybrid') || o.retrieval.latest.find(x => x.set === ev.set);
  const g = o.routing.latest.find(x => x.set === ev.set);
  const lw = (l.writers.model || 0) + (l.writers.fallback || 0);
  const rows = [
    ['recall@1', r ? f3(r.metrics['recall@1']) : '–', 'needs labelled questions'],
    ['routing accuracy', g ? pctf(g.routing.accuracy) : a && a.routing ? pctf(a.routing.accuracy) : '–', `needs labelled questions (live: ${pctf(l.routing.multi_tool_rate)} used 2+ tools)`],
    ['answer correctness', a ? f3(a.metrics.answer_correctness) : '–', 'needs a reference answer'],
    ['faithfulness', a ? f3(a.metrics.faithfulness) : '–', l.sampled.faithfulness === null ? '–' : f3(l.sampled.faithfulness) + ' (sampled)'],
    ['hallucination rate', a ? pctf(a.hallucination_rate) : '–', pctf(l.generation.hallucination_rate)],
    ['answers by a real model', a ? pctf(a.questions ? a.model_answers / a.questions : null) : '–', pctf(lw ? (l.writers.model || 0) / lw : null)],
    ['p50 latency', a ? ms(a.latency_ms_p50) : '–', ms(l.latency.p50_ms)],
    ['p95 latency', a ? ms(a.latency_ms_p95) : '–', ms(l.latency.p95_ms)],
    ['cost per question', a ? usd(a.cost_per_question_usd) : '–', usd(l.cost.per_question_usd)],
    ['answer cache hit rate', 'off during eval runs', pctf(l.cache.answer_hit_rate)],
    ['embedding cache hit rate', 'off during eval runs', pctf(l.cache.embed_hit_rate)]];
  el.innerHTML = `<div class="card"><h3>Offline (${esc(ev.set)}${a && !a.real_model ? ', extractive fallback answers' : ''}) next to live (${esc(String(l.hours))} h)</h3>
    ${table([{h: 'metric', k: 0}, {h: 'offline', k: 1, n: 1}, {h: 'live', k: 2, n: 1}], rows)}</div>`;
}

// ---------------------------------------------------------------- Retrieval
async function loadRetrieval() {
  const el = $('tab-retrieval');
  await load(el, async () => {
    const d = await api('/api/dashboard/retrieval?days=' + days), k = d.kpis;
    el.innerHTML = `<h2>Retrieval · last ${d.days} day${d.days > 1 ? 's' : ''}</h2>
      <div class="kpis">${kpi('answer cache hit rate', pctf(k.cache_hit_rate))}${kpi('cache lookups', fmt(k.cache_lookups))}
        ${kpi('questions retried by CRAG', pctf(k.crag_retry_rate))}${kpi('extra retrieval attempts', fmt(k.extra_attempts))}
        ${kpi('"I don\'t know" rate', pctf(k.no_answer_rate), k.no_answer_rate > 0.25 ? 'warn' : '')}${kpi('answers', fmt(k.answers))}</div>
      <div class="grid2">${chart(d.by_day, [{key: 'cache_hit_rate', label: 'cache hit rate'}, {key: 'crag_retry_rate', label: 'CRAG retry rate', color: '#7a5af8'},
          {key: 'no_answer_rate', label: 'no-answer rate', color: '#b54708'}], {title: 'Rates per day', fmtY: v => (v * 100).toFixed(0) + '%'})}
        <div class="card"><h3>Why questions got no answer</h3>${table([{h: 'reason', k: 'r'}, {h: 'questions', k: 'n', n: 1}],
          Object.entries(d.refusal_reasons).map(([r, n]) => ({r, n})))}</div></div>
      <div class="card"><h3>Documents cited most often</h3>${table([{h: 'document', f: r => `<a data-doc="${esc(r.doc_id)}">${esc(r.doc_id)}</a>`}, {h: 'reference', k: 'ref_no'},
        {h: 'title', f: r => esc(r.title) + (r.private ? ' <span class="tag private">own bank</span>' : '')}, {h: 'status', f: r => `<span class="tag ${esc(r.status)}">${esc(r.status)}</span>`},
        {h: 'answers citing it', k: 'citations', n: 1}], d.top_documents)}</div>`;
    el.querySelectorAll('a[data-doc]').forEach(a => a.onclick = () => openDoc(a.dataset.doc));
  });
}

// ---------------------------------------------------------------- Models
async function loadModels() {
  const el = $('tab-models');
  await load(el, async () => {
    const d = await api('/api/dashboard/models?days=' + days), k = d.kpis;
    el.innerHTML = `<h2>Models · last ${d.days} day${d.days > 1 ? 's' : ''}</h2>
      <div class="kpis">${kpi('LLM calls', fmt(k.llm_calls))}${kpi('tokens', fmt(k.tokens))}${kpi('cost', usd(k.cost_usd))}
        ${kpi('fallbacks to the next model', fmt(k.fallbacks), k.fallbacks ? 'warn' : '')}${kpi('answers that needed a fallback', pctf(k.answers_with_fallback_rate))}</div>
      <div class="card"><h3>Per provider and model</h3>${table([{h: 'provider', k: 'provider'}, {h: 'model', k: 'model'}, {h: 'calls', k: 'calls', n: 1},
        {h: 'errors', n: 1, f: r => r.errors ? `<span class="no" style="color:var(--bad)">${r.errors}</span>` : fmt(r.errors)},
        {h: 'tokens in', n: 1, f: r => fmt(r.tokens_in)}, {h: 'tokens out', n: 1, f: r => fmt(r.tokens_out)},
        {h: 'avg latency', n: 1, f: r => ms(r.avg_latency_ms)}, {h: 'cost', n: 1, f: r => usd(r.cost_usd) + (r.priced === false ? ' (unpriced)' : '')}], d.models)}
        <div class="note">Calls, tokens and latency come from the traces; cost comes from the cost ledger and the price table (config/model_prices.json, example prices to check). "extractive" is the no-LLM backup answer.</div></div>
      <div class="grid2"><div class="card"><h3>Fallbacks (from → to)</h3>${table([{h: 'from', k: 'from'}, {h: 'to', k: 'to'}, {h: 'times', k: 'count', n: 1}], d.fallbacks)}</div>
        <div class="card"><h3>Cost by purpose (ledger)</h3>${table([{h: 'provider', k: 'provider'}, {h: 'model', k: 'model'}, {h: 'purpose', k: 'purpose'},
          {h: 'calls', k: 'llm_calls', n: 1}, {h: 'tokens', n: 1, f: r => fmt((r.tokens_in || 0) + (r.tokens_out || 0))}, {h: 'cost', n: 1, f: r => usd(r.cost_usd)}], d.by_purpose)}</div></div>`;
  });
}

// ---------------------------------------------------------------- Reliability
async function loadReliability() {
  const el = $('tab-reliability');
  await load(el, async () => {
    const d = await api('/api/dashboard/reliability?days=' + days), k = d.kpis;
    const now = Object.entries(d.breakers_now || {}).map(([n, b]) => ({n, ...b}));
    el.innerHTML = `<h2>Reliability · last ${d.days} day${d.days > 1 ? 's' : ''}</h2>
      <div class="kpis">${kpi('circuit breaker trips', fmt(k.breaker_trips), k.breaker_trips ? 'bad' : 'good')}${kpi('calls refused by an open breaker', fmt(k.breaker_rejections))}
        ${kpi('dependency failures', fmt(k.dependency_failures), k.dependency_failures ? 'warn' : '')}${kpi('timeouts', fmt(k.timeouts), k.timeouts ? 'warn' : '')}
        ${kpi('rate-limited (429)', fmt(k.rate_limited))}${kpi('service unavailable (503)', fmt(k.unavailable_503), k.unavailable_503 ? 'bad' : '')}${kpi('too large (413)', fmt(k.too_large_413))}</div>
      <div class="grid2">${chart(d.by_day, [{key: 'failures', label: 'dependency failures', color: '#b54708'}, {key: 'timeouts', label: 'timeouts', color: '#7a5af8'},
          {key: 'trips', label: 'breaker trips', color: '#b42318'}], {title: 'Failures per day', kind: 'bar'})}
        ${chart(d.by_day, [{key: 'rate_limited', label: '429', color: '#1f5fbf'}, {key: 'unavailable', label: '503', color: '#b42318'}], {title: 'Refused requests per day', kind: 'bar'})}</div>
      <div class="grid2"><div class="card"><h3>By dependency (during your bank's requests)</h3>${table([{h: 'dependency', k: 'dependency'}, {h: 'breaker trips', k: 'breaker_trips', n: 1},
          {h: 'refused while open', k: 'rejections', n: 1}, {h: 'failed calls', k: 'failures', n: 1}, {h: '503 to users', k: 'unavailable_503', n: 1}], d.dependencies)}</div>
        <div class="card"><h3>Circuit breakers now (whole server)</h3>${table([{h: 'dependency', k: 'n'}, {h: 'state', f: r => `<span class="badge ${r.state === 'closed' ? 'ok' : r.state === 'open' ? 'bad' : 'warn'}">${esc(r.state)}</span>`},
          {h: 'failures in a row', k: 'failures', n: 1}], now)}<div class="note">429s by limit: ${Object.entries(d.rate_limited_by_scope).map(([a, b]) => esc(a) + ' ' + b).join(', ') || 'none'}.</div></div></div>`;
  });
}

// ---------------------------------------------------------------- Traces
let traceRows = [];
async function loadTraces(append = false) {
  const p = new URLSearchParams({days: Math.max(days, 1), limit: 100});
  if ($('tq').value.trim()) p.set('q', $('tq').value.trim());
  if ($('tstatus').value) p.set('status', $('tstatus').value);
  if ($('tkind').value) p.set('kind', $('tkind').value);
  if ($('tmin').value) p.set('min_ms', $('tmin').value);
  if ($('tmine').checked) p.set('mine', 'true');
  if (append && loadTraces.next) p.set('before', loadTraces.next);
  try {
    const d = await api('/api/dashboard/traces?' + p);
    traceRows = append ? traceRows.concat(d.traces) : d.traces;
    loadTraces.next = d.next_before;
    const c = d.counts;
    $('tcounts').innerHTML = `${d.scope === 'tenant' ? "your bank's" : 'your'} requests: <span class="badge ok">${c.ok} ok</span><span class="badge warn">${c.degraded} degraded</span><span class="badge bad">${c.error} failed</span><span class="badge">${c.blocked} blocked</span>`;
    $('tlist').outerHTML = table([{h: 'when', f: r => when(r.start)}, {h: 'status', cls: 'status', f: r => esc(r.status === 'error' ? 'failed' : r.status)},
      {h: 'endpoint', f: r => esc(r.kind === 'agent' ? 'chat' : r.kind) + (r.http_status ? ' ' + esc(r.http_status) : '')},
      {h: 'question / failing stage', f: r => esc((r.question || '').slice(0, 110)) + (r.first_error ? `<br><span class="note" style="color:var(--bad)">${esc(r.first_error.stage)}: ${esc(r.first_error.error.slice(0, 90))}</span>` : (r.block_reason ? `<br><span class="note">blocked: ${esc(r.block_reason)}</span>` : ''))},
      {h: 'latency', n: 1, f: r => ms(r.latency_ms)}, {h: 'user', f: r => esc(r.role || '') + ' #' + esc(r.user_id)}],
      traceRows, {cls: '', rowCls: r => 'st-' + r.status, onclick: true}).replace('<table class="t ', '<table id="tlist" class="t ');
    document.querySelectorAll('#tlist tr.click').forEach(tr => tr.onclick = () => openTrace(traceRows[Number(tr.dataset.i)].trace_id));
    $('tmore').innerHTML = d.next_before ? '<a id="tnext">older requests</a>' : (traceRows.length ? `${traceRows.length} shown` : '');
    if ($('tnext')) $('tnext').onclick = () => loadTraces(true);
  } catch (e) { if (e.message !== 'logged out') $('tcounts').textContent = 'Could not load: ' + e.message; }
}
$('tgo').onclick = () => loadTraces();
$('tq').addEventListener('keydown', e => { if (e.key === 'Enter') loadTraces(); });
['tstatus', 'tkind', 'tmine'].forEach(id => $(id).onchange = () => loadTraces());

async function openTrace(id) {
  if (current !== 'traces') openTab('traces');
  const el = $('tdetail');
  el.innerHTML = '<div class="note">loading…</div>';
  try {
    const d = await api('/api/dashboard/traces/' + encodeURIComponent(id));
    const s = d.summary || {}, h = d.header || {};
    const total = Math.max(1, ...flat(d.tree).map(x => x.latency_ms || 0));
    el.innerHTML = `<h3>Trace <code>${esc(id)}</code> ${s.status ? `<span class="badge ${s.status === 'ok' ? 'ok' : s.status === 'error' ? 'bad' : 'warn'}">${esc(s.status === 'error' ? 'failed' : s.status)}</span>` : ''}</h3>
      <div class="note">${when(h.start)} · ${esc(h.kind || '')} · ${esc(h.role || '')} #${esc(h.user_id)} · request <code>${esc(h.request_id || '-')}</code> · ${d.spans} stages${s.latency_ms ? ' · ' + ms(s.latency_ms) : ''}${h.conversation_id ? ' · conversation ' + esc(h.conversation_id) : ''}</div>
      ${s.question ? `<div class="snippet">${esc(s.question)}</div>` : ''}
      ${s.first_error ? `<div class="guard block">First failure: ${esc(s.first_error.stage)} · ${esc(s.first_error.error)}</div>` : ''}
      <div class="note"><a id="xall">expand all</a> · <a id="xerr">expand failures</a></div>
      <div class="tree">${tree(d.tree, total)}</div>`;
    const toggle = pred => el.querySelectorAll('.span-row').forEach(r => r.querySelector(':scope > .span-body').classList.toggle('hidden', !pred(r)));
    $('xall').onclick = () => toggle(() => true);
    $('xerr').onclick = () => toggle(r => r.classList.contains('error'));
    el.querySelectorAll('.span-head').forEach(hd => hd.onclick = () => hd.nextElementSibling.classList.toggle('hidden'));
    el.scrollIntoView({block: 'nearest'});
  } catch (e) { if (e.message !== 'logged out') el.innerHTML = `<div class="denied">${e.status === 404 ? 'Trace not found, or not one you may open.' : esc(e.message)}</div>`; }
}
const flat = t => t.flatMap(n => [n, ...flat(n.children || [])]);
function tree(nodes, total) {
  return nodes.map(n => `<div class="span-row ${esc(n.status)}" style="margin-left:${Math.min(n.depth, 12) * 14}px">
    <div class="span-head"><span class="stage">${esc(n.stage)}${n.attempt > 1 ? ' #' + n.attempt : ''}</span> <span class="st">${esc(n.status)}</span>
      <span class="bar" style="width:${Math.max(2, Math.round(120 * (n.latency_ms || 0) / total))}px"></span><span class="ms">${ms(n.latency_ms)}</span></div>
    <div class="span-body ${n.status === 'error' ? '' : 'hidden'}">
      ${n.error ? `<b>error</b><pre class="err">${esc(n.error)}</pre>` : ''}
      ${n.input ? `<b>input</b><pre>${esc(n.input)}</pre>` : ''}
      ${n.output ? `<b>output</b><pre>${esc(n.output)}</pre>` : ''}
      ${n.meta && Object.keys(n.meta).length ? `<b>details</b><pre>${esc(JSON.stringify(n.meta, null, 1))}</pre>` : ''}
    </div></div>${tree(n.children || [], total)}`).join('');
}
function linkTraces(el) { el.querySelectorAll('a[data-trace]').forEach(a => a.onclick = () => openTrace(a.dataset.trace)); }

// ---------------------------------------------------------------- Admin
const ADMIN_NAMES = {users: 'Users', roles: 'Roles', acl: 'Access (ACL)', documents: 'Documents and versions', audit: 'Audit log'};
function loadAdmin() {
  const secs = ctx.admin_sections;
  $('admin-sub').innerHTML = secs.map(s => `<button data-s="${s}">${ADMIN_NAMES[s]}</button>`).join('');
  $('admin-sub').querySelectorAll('button').forEach(b => b.onclick = () => adminSection(b.dataset.s));
  adminSection(secs[0]);
}
async function adminSection(s) {
  $('admin-sub').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.s === s));
  const el = $('admin-body');
  await load(el, async () => {
    if (s === 'users') {
      const d = await api('/api/admin/users');
      el.innerHTML = `<div class="card"><h3>${esc(d.tenant.name)} (${esc(d.tenant.code)}, ${esc(d.tenant.entity_type)}) · ${d.users.length} users, ${d.active} active</h3>
        <div class="note">By role: ${Object.entries(d.by_role).map(([r, n]) => esc(r) + ' ' + n).join(', ')}. Emails are masked. Users come from the directory (app_users.csv / the bank schema); edit them there.</div>
        <input type="search" id="ufilter" placeholder="filter by name, code, role or department" style="margin:8px 0;min-width:300px">
        <div class="scroll" id="utable"></div></div>`;
      const draw = () => { const f = $('ufilter').value.toLowerCase();
        $('utable').innerHTML = table([{h: 'id', k: 'user_id', n: 1}, {h: 'code', k: 'employee_code'}, {h: 'name', k: 'name'}, {h: 'email', k: 'email'}, {h: 'role', k: 'role'},
          {h: 'clearance', k: 'clearance', n: 1}, {h: 'department', k: 'department'}, {h: 'active', f: r => r.active ? '<span class="yes">yes</span>' : 'no'},
          {h: 'demo login', f: r => r.demo_login ? 'yes' : ''}], d.users.filter(u => !f || [u.name, u.employee_code, u.role, u.department].join(' ').toLowerCase().includes(f))); };
      $('ufilter').oninput = draw; draw();
    } else if (s === 'roles') {
      const d = await api('/api/admin/roles');
      el.innerHTML = `<div class="card">${table([{h: 'role', k: 'role'}, {h: 'name', k: 'name'}, {h: 'clearance', k: 'clearance', n: 1}, {h: 'what it may read', k: 'description'},
        {h: 'users in your bank', k: 'users_in_your_bank', n: 1}, {h: 'readable topics', k: 'readable_topics', n: 1}], d.roles)}
        <div class="note">Access tiers: general = ${esc(d.tiers.general)}; restricted = ${esc(d.tiers.restricted)}.</div></div>`;
    } else if (s === 'acl') {
      const d = await api('/api/admin/acl');
      el.innerHTML = `<div class="card"><h3>Which roles of your bank may read which topics</h3><div class="scroll"><table class="t acl"><tr><th>topic</th>${d.roles.map(r => `<th class="rot">${esc(r)}</th>`).join('')}</tr>
        ${d.topics.map(t => `<tr><td><b>${esc(t)}</b></td>${d.roles.map(r => d.matrix[r].includes(t) ? '<td class="yes">✓</td>' : '<td class="no">·</td>').join('')}</tr>`).join('')}</table></div>
        <div class="note">From tenant_document_acl. Every search also checks the document's clearance tier and role list, and the tenant (shared corpus + your own bank).</div></div>`;
    } else if (s === 'documents') {
      el.innerHTML = `<div class="toolbar"><input type="search" id="dq" placeholder="search id, reference, title, topic"><select id="dst"><option value="">any status</option>
        ${['in_force', 'current', 'superseded', 'withdrawn', 'issued_not_yet_effective', 'draft_not_in_force', 'press_release'].map(x => `<option>${x}</option>`).join('')}</select>
        <select id="dpriv"><option value="">shared and own bank</option><option value="true">own bank only</option><option value="false">shared RBI only</option></select></div><div id="dlist" class="card"></div>`;
      const draw = async () => {
        const p = new URLSearchParams(); if ($('dq').value) p.set('q', $('dq').value); if ($('dst').value) p.set('status', $('dst').value); if ($('dpriv').value) p.set('private', $('dpriv').value);
        const d = await api('/api/admin/documents?' + p);
        $('dlist').innerHTML = `<div class="note">${d.count} documents: ${Object.entries(d.statuses).map(([a, b]) => esc(a) + ' ' + b).join(', ')}. Metadata only; the text opens in a source preview when your role may read it.</div>
          <div class="scroll">${table([{h: 'document', f: r => `<a data-doc="${esc(r.doc_id)}">${esc(r.doc_id)}</a>`}, {h: 'reference', k: 'ref_no'},
            {h: 'title', f: r => esc(r.title) + (r.private ? ' <span class="tag private">own bank</span>' : '')}, {h: 'topic', k: 'topic'},
            {h: 'status', f: r => `<span class="tag ${esc(r.status)}">${esc(r.status)}</span>` + (r.superseded_by_ref ? `<br><span class="note">by ${r.superseded_by_doc ? `<a data-doc="${esc(r.superseded_by_doc)}">${esc(r.superseded_by_ref)}</a>` : esc(r.superseded_by_ref)} on ${esc(r.superseded_on)}</span>` : '')},
            {h: 'valid', f: r => esc(r.valid_from || '') + ' → ' + esc(r.valid_to || 'now')}, {h: 'tier', f: r => esc(r.access_tier) + ' (' + esc(r.min_clearance) + '+)'},
            {h: 'revision', f: r => esc(r.latest_revision) + (r.revisions > 1 ? ` of ${r.revisions}` : '')}, {h: 'you may read', f: r => r.readable_by_you ? '<span class="yes">yes</span>' : 'no'}], d.documents)}</div>`;
        $('dlist').querySelectorAll('a[data-doc]').forEach(a => a.onclick = () => openDoc(a.dataset.doc));
      };
      $('dq').onkeydown = e => { if (e.key === 'Enter') draw(); }; $('dst').onchange = draw; $('dpriv').onchange = draw; await draw();
    } else if (s === 'audit') {
      el.innerHTML = `<div class="toolbar"><select id="aact"><option value="">any action</option>${['query', 'agent_query', 'login', 'login_failed', 'access_denied', 'rate_limited', 'guardrail_block', 'dependency_unavailable', 'feedback'].map(x => `<option>${x}</option>`).join('')}</select></div><div class="card" id="alist"></div>`;
      const draw = async () => {
        const d = await api('/api/audit?limit=300' + ($('aact').value ? '&action=' + $('aact').value : ''));
        $('alist').innerHTML = `<div class="scroll">${table([{h: 'when', k: 'ts'}, {h: 'action', k: 'action'}, {h: 'user', f: r => esc(r.role || '') + ' #' + esc(r.user_id ?? '')},
          {h: 'details', f: r => esc(r.question || r.resource || r.reason || r.path || '') + (r.cited_doc_ids ? `<br><span class="note">cited ${esc(r.cited_doc_ids.join(', '))}</span>` : '')},
          {h: 'trace', f: r => r.trace_id ? `<a data-trace="${esc(r.trace_id)}">${esc(r.trace_id)}</a>` : ''}], d.entries.slice().reverse())}</div><div class="note">Questions are PII-masked before they are written.</div>`;
        linkTraces($('alist'));
      };
      $('aact').onchange = draw; await draw();
    }
  });
}

// ---------------------------------------------------------------- source preview drawer
async function openDoc(docId, cite) {
  const el = $('drawer'); show(el, true);
  el.innerHTML = `<button class="btn ghost close" id="dclose">close</button><h3>${esc(docId)}</h3>
    ${cite ? `<div class="note">[${cite.n}] page ${cite.page}${cite.paragraph ? ', para ' + esc(cite.paragraph) : ''}${cite.section ? ' · ' + esc(cite.section) : ''} · score ${cite.score}</div><div class="snippet">${esc(cite.snippet)}…</div>` : ''}
    <div id="docmeta" class="note">loading document…</div>`;
  $('dclose').onclick = () => show(el, false);
  try {
    const d = await api('/api/documents/' + encodeURIComponent(docId));
    $('docmeta').outerHTML = `<div><b>${esc(d.title)}</b><div class="note">${esc(d.ref_no)} · ${esc(d.doc_type)} · topic ${esc(d.topic)} · <span class="tag ${esc(d.status)}">${esc(d.status)}</span>${d.private ? ' <span class="tag private">own bank</span>' : ''}</div>
      <div class="note">valid ${esc(d.valid_from || '?')} → ${esc(d.valid_to || 'now')} · tier ${esc(d.access_tier)} · file ${esc(d.file)}</div>
      ${d.newer_versions.length ? `<h3>Replaced by</h3>${d.newer_versions.map(v => `<div class="note">${esc(v.on || '')}: ${v.doc_id ? `<a data-doc="${esc(v.doc_id)}">${esc(v.ref_no)}</a>` : esc(v.ref_no)} ${esc(v.title || '')} <span class="tag ${esc(v.status)}">${esc(v.status || '')}</span></div>`).join('')}` : ''}
      ${d.replaces.length ? `<h3>Replaces</h3>${d.replaces.map(v => `<div class="note"><a data-doc="${esc(v.doc_id)}">${esc(v.ref_no)}</a> ${esc(v.title)} (on ${esc(v.on)})</div>`).join('')}` : ''}
      <h3>Ingested revisions</h3>${table([{h: 'revision', k: 'revision', n: 1}, {h: 'chunks', k: 'chunks', n: 1}, {h: 'ingested', k: 'ingested_at'}, {h: 'SHA-256', f: r => '<code>' + esc((r.file_sha256 || '').slice(0, 12)) + '…</code>'}], d.revision_history)}</div>`;
    el.querySelectorAll('a[data-doc]').forEach(a => a.onclick = () => openDoc(a.dataset.doc));
  } catch (e) { if ($('docmeta')) $('docmeta').textContent = e.status === 404 ? 'Your role may not open this document.' : 'Could not load: ' + e.message; }
}

// ---------------------------------------------------------------- Chat
const newId = () => Math.random().toString(36).slice(2, 12);
let conv = sessionStorage.getItem('rag_conv') || newId(); sessionStorage.setItem('rag_conv', conv);
const chatLog = $('chat-log'), q = $('q'), send = $('send');
$('clr').onclick = () => { $('asof').value = ''; };
document.querySelectorAll('#examples a').forEach(a => a.onclick = () => { q.value = a.textContent; q.focus(); });
$('newconv').onclick = () => { conv = newId(); sessionStorage.setItem('rag_conv', conv); add('<div class="who">assistant</div><span class="meta">New conversation: follow-ups start fresh.</span>'); };
q.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('chat-form').requestSubmit(); } });
function add(html, cls = '') { const d = document.createElement('div'); d.className = 'msg ' + cls; d.innerHTML = html; chatLog.appendChild(d); d.scrollIntoView({block: 'end'}); return d; }

$('chat-form').onsubmit = async e => {
  e.preventDefault();
  const question = q.value.trim(); if (!question) return;
  add(`<div class="who">you</div>${esc(question)}`, 'user');
  q.value = ''; send.disabled = true;
  const box = add('<div class="who">assistant</div><span class="meta">searching…</span>');
  try {
    const body = {question, conversation_id: conv, version: $('ver').value};
    if ($('asof').value) body.as_of = $('asof').value;
    const r = await fetch('/api/chat', {method: 'POST', headers: {'Content-Type': 'application/json', ...authH()}, body: JSON.stringify(body)});
    const d = await r.json();
    if (r.status === 401) { loggedOut('Session ended, log in again.'); return; }
    if (r.status === 429) { box.innerHTML = `<div class="who">assistant · <span class="badge bad">rate limited</span></div><span class="dk">${esc(d.detail)}</span><div class="meta">limit ${esc(d.limit)} per ${esc(d.scope)} · request <code>${esc(d.request_id)}</code></div>`; return; }
    if (r.status === 413) { box.innerHTML = `<div class="who">assistant</div><span class="dk">${esc(d.detail)}</span>`; return; }
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : r.statusText);
    render(box, d);
    ['overview', 'retrieval', 'models', 'reliability', 'traces', 'quality'].forEach(t => delete loaded[t]);
  } catch (err) {
    box.innerHTML = `<div class="who">assistant</div><span class="dk">Error: ${esc(err.message)}</span>`;
  } finally { send.disabled = false; q.focus(); }
};

function render(box, d) {
  const byN = {}; (d.citations || []).forEach(c => { if (c.n !== undefined) byN[c.n] = c; });
  const ans = esc(d.answer).replace(/\[(\d+(?:\s*,\s*\d+)*)\]/g, (m, g) => g.split(/\s*,\s*/).map(n => `<span class="cite" data-n="${n}">[${n}]</span>`).join(''));
  const cites = (d.citations || []).map((c, i) => c.source === 'graph' ? `
    <div class="cite-item" data-i="${i}"><span class="route graph">graph</span> ${esc(c.doc_id)} · ${esc(c.ref_no)} <span class="tag ${esc(c.status)}">${esc(c.status)}</span>${c.private ? ' <span class="tag private">own bank</span>' : ''}<br>${esc(c.title)}</div>` : `
    <div class="cite-item" data-i="${i}"><b>[${c.n}]</b> ${esc(c.doc_id)} · ${esc(c.ref_no)} · page ${c.page}${c.paragraph ? ', para ' + esc(c.paragraph) : ''}
      <span class="tag ${esc(c.status)}">${esc(c.status)}${c.status === 'superseded' && c.superseded_by_ref ? ' by ' + esc(c.superseded_by_ref) + ' on ' + esc(c.superseded_on) : ''}</span>${c.private ? ' <span class="tag private">own bank</span>' : ''}<br>${esc(c.title)}</div>`).join('');
  const plan = d.plan || {routes: []};
  const routes = (plan.routes || []).map(r => `<span class="route ${esc(r)}">${esc(r)}</span>`).join('') + (plan.fast ? '<span class="route fast">fast path</span>' : '');
  const atts = (d.crag && d.crag.attempts) || [];
  const crag = atts.length ? `<details ${atts.length > 1 ? 'open' : ''}><summary>retrieval attempts: ${atts.length} (max ${1 + d.crag.max_retries}), answer from attempt ${esc(d.crag.chosen)}</summary>
    <table class="t">${atts.map(a => `<tr><td>${a.n}</td><td>${esc(a.query)}</td><td>${a.grader && a.grader.startsWith('skipped') ? esc(a.grader) : (a.best_grade ?? 0).toFixed(2) + ' (' + esc(a.grader) + ')'}</td>
      <td>${esc(a.verdict)}${a.reason ? ' · ' + esc(a.reason) : ''}</td><td>${a.rewrite_next ? 'rewrite: ' + esc(a.rewrite_next.method) : ''}</td></tr>`).join('')}</table></details>` : '';
  const sq = d.sql ? `<details><summary>your bank's data: ${d.sql.ok ? esc(d.sql.template) + ' · ' + esc(d.sql.backend) : 'not used (' + esc(d.sql.refused) + ')'}</summary>
    ${(d.sql.queries || []).map(x => `<pre class="sql">${esc(x.sql)}\n-- scoped to your bank · ${x.row_count} row(s)${x.truncated ? ', cut' : ''}</pre>`).join('')}</details>` : '';
  const gr = d.graph ? `<details><summary>knowledge graph: ${esc(d.graph.intent)} · ${esc(d.graph.backend)}</summary><div class="snippet">${esc((d.graph.facts || []).join('\n'))}</div></details>` : '';
  const mem = d.memory && d.memory.follow_up ? `<div class="meta"><i>follow-up read as: ${esc(d.resolved_question)}</i></div>` : '';
  const g = d.guardrails || {}, gi = g.input || {}, go = g.output || {}, ca = d.cache || {};
  const md = (d.models && (d.models.synthesis || d.models.documents)) || null;
  const badges = (d.blocked ? `<span class="badge bad">blocked: ${esc(gi.reason)}</span>` : '')
    + (ca.hit ? `<span class="badge ok">cached · ${Math.round(ca.age_s || 0)} s old</span>` : '')
    + (md && md.provider && md.provider !== 'none' ? `<span class="badge model">${esc(md.provider)}${md.model ? ' · ' + esc(md.model) : ''}${md.fallbacks && md.fallbacks.length ? ' (after ' + esc(md.fallbacks.join(', ')) + ' failed)' : ''}</span>` : '')
    + ((d.degraded || []).length ? '<span class="badge warn">degraded</span>' : '');
  const notes = [];
  (gi.notes || []).forEach(n => notes.push(esc(n)));
  if (go.action === 'rewrite') notes.push("removed sentences the sources don't support");
  if (go.action === 'refuse') notes.push('answer withheld: not supported by the sources');
  (d.degraded || []).forEach(n => notes.push(esc(n)));
  const cost = d.cost && d.cost.llm_calls ? ` · ${d.cost.llm_calls} LLM call(s), $${Number(d.cost.cost_usd).toFixed(5)}` : '';
  box.innerHTML = `<div class="who">assistant · ${routes}${badges}</div>${mem}
    <div class="answer ${d.knows ? '' : 'dk'}">${ans}</div>${notes.length ? `<div class="guard ${d.blocked ? 'block' : ''}">${notes.join('<br>')}</div>` : ''}
    ${cites ? `<div class="cites">${cites}</div>` : ''}${crag}${gr}${sq}
    <div class="meta">${d.latency_ms} ms${cost} · trace <code>${esc(d.trace_id)}</code> · <a data-t="${esc(d.trace_id)}">View trace</a></div>
    ${d.blocked ? '' : `<div class="fb">Was this answer useful? <button data-r="up" title="useful">&#128077;</button><button data-r="down" title="not useful">&#128078;</button><input placeholder="optional comment (no personal data)" maxlength="500"><span class="fb-msg"></span></div>`}`;
  box.querySelector('a[data-t]').onclick = ev => openTrace(ev.target.dataset.t);
  box.querySelectorAll('.cite-item').forEach(it => it.onclick = () => { const c = d.citations[Number(it.dataset.i)]; openDoc(c.doc_id, c.source === 'graph' ? null : c); });
  box.querySelectorAll('.answer .cite').forEach(s => s.onclick = () => { const c = byN[s.dataset.n]; if (c) openDoc(c.doc_id, c); });
  box.querySelectorAll('.fb button').forEach(b => b.onclick = () => sendFeedback(d.trace_id, b, box));
}

async function sendFeedback(traceId, btn, box) {
  const fb = box.querySelector('.fb'), msg = fb.querySelector('.fb-msg');
  const comment = fb.querySelector('input').value.trim();
  try {
    await api('/api/feedback', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({trace_id: traceId, rating: btn.dataset.r, comment: comment || null})});
    fb.querySelectorAll('button').forEach(b => b.classList.toggle('on', b === btn));
    msg.textContent = ' thanks, saved'; delete loaded.quality;
  } catch (e) { msg.textContent = ' could not save (' + (e.status || e.message) + ')'; }
}

const LOADERS = {overview: loadOverview, evaluation: loadEvaluation, quality: loadQuality, retrieval: loadRetrieval, models: loadModels,
  reliability: loadReliability, traces: () => loadTraces(), admin: loadAdmin};

fetch('/api/health').then(r => r.json()).then(h => {
  const el = $('health');
  if (!h.index) { el.textContent = 'No index yet: run python -m app.ingestion.ingest'; return; }
  el.textContent = `${h.index.docs} docs · ${h.points} chunks · ${h.index.embed_backend} + BM25 · answers: ${h.safety ? h.safety.models.map(m => m.provider).join(' → ') : h.generator.backend}`;
}).catch(() => {});

if (token) start(); else loggedOut();
