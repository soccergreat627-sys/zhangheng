'use strict';

// 会话列表、对话、引用定位和原文阅读器
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[c]);
const glyphs={bookmark:'M6 3h12v18l-6-4-6 4z',split:'M4 4h6v16H4z M14 4h6v16h-6z',tick:'M4 12l5 5L20 6',right:'m9 5 7 7-7 7',swap:'M3 8h17l-4-4M21 16H4l4 4'};
const icon = name => glyphs[name]?'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+glyphs[name]+'"/></svg>': `<svg aria-hidden="true"><use href="/icons.svg#${name}"></use></svg>`;
const elapsed = n => !Number.isFinite(n) ? '—' : n < 1000 ? `${+n.toFixed(1)} ms` : `${(n / 1000).toFixed(2)} s`;
const count = n => Number(n || 0).toLocaleString('zh-CN');
const mobile = matchMedia('(max-width: 820px)');
const question = $('question'), reader = $('reader'), timeline = $('timeline');
const ui = {docs: [], sessions: [], runs: [], id: '', library: false, ready: false, busy: false};
const drafts = new Map();
let timer, reading, pending;

for (const el of document.querySelectorAll('[data-icon]')) {
  el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon));
}

function notify(message) {
  clearTimeout(timer);
  const toast = $('toast');
  (timeline.open ? timeline : reader.open ? reader : document.body).append(toast);
  toast.textContent = message;
  toast.hidden = false;
  timer = setTimeout(() => { toast.hidden = true; }, 5000);
}

async function request(path, body, signal) {
  const headers = body ? {'Content-Type': 'application/json', 'X-ZH-Client': 'local'} : {};
  // A different service can reuse the port while an old tab still promises local reading.
  if (body) {
    if (!ui.snapshot) throw new Error('服务尚未就绪，请刷新页面。');
    headers['X-ZH-Mode'] = ui.mode;
    headers['X-ZH-Snapshot'] = ui.snapshot;
  }
  let r;
  try {
    r = await fetch('/api/' + path, {
      method: body ? 'POST' : 'GET',
      headers,
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store', mode: 'same-origin', redirect: 'error', signal
    });
  } catch {
    throw new Error('连接中断，请检查本地服务并刷新。');
  }
  const data = await r.json().catch(() => null);
  if (!r.ok || !data) throw new Error(data?.error || '服务未返回有效结果，请刷新后重试。');
  return data;
}

function error(message = '') {
  $('error').textContent = message;
  $('error').hidden = !message;
}

function toggleNav(open) {
  document.body.classList.toggle('open', open);
  $('sidebar').inert = mobile.matches && !open;
  document.querySelector('main').inert = mobile.matches && open;
  document.querySelector('[data-act="nav"]').setAttribute('aria-expanded',
    mobile.matches ? open : !document.body.classList.contains('fold'));
}

function lock(busy) {
  ui.busy = busy;
  question.disabled = !ui.ready || !ui.docs.length;
  question.readOnly = busy;
  $('send').disabled = question.disabled || busy;
  $('ask').setAttribute('aria-busy', String(busy));
  for (const el of document.querySelectorAll('[data-act="clear"],[data-act="new"],[data-act="session"],[data-act="refresh"],[data-act="insert"],[data-act="place"],[data-act="timeline"]')) {
    el.disabled = busy;
  }
}

async function exclusive(job) {
  if (ui.busy) return;
  error();
  lock(true);
  try { await job(); }
  catch (e) { error(e.message); }
  finally { lock(false); }
}

const titleOf = d => d.title || d.project || d.source;
const docIndex = key => key ? ui.docs.findIndex(d => d.project === key || d.source === key) : -1;
function questionHint(active = false) {
  if (ui.offline) return active ? '试试「第四条原文」，或输入另一个文件名…' : '输入文件名，或从下方选择文件…';
  return active ? '继续追问这份文件，或选取其他文件…' : '输入文件名，或描述你想查的条款…';
}

function renderSessions(){
  $('sessionFilter').hidden=ui.sessions.length<=6;
  const query=$('sessionFilter').hidden?'':tidyText($('sessionQuery').value);
  let extra=0;
  const list=ui.sessions.map((s,i) => {
    if(query&&!tidyText(s.title).includes(query))return '';
    if(!query&&!ui.expanded&&i>=6&&s.id!==ui.id){extra++;return ''}
    return `<button data-act="session" data-i="${i}"
    aria-current="${ui.id === s.id && !ui.library}" title="${esc(s.title)}" ${ui.busy ? 'disabled' : ''}>
    ${icon('chat')}<span>${esc(s.title || '未命名会话')}</span><small>${s.turns?count(s.turns)+'轮':''}</small></button>`;
  }).join('');
  const toggle=!query&&ui.sessions.length>6&&(extra||ui.expanded);
  $('sessions').innerHTML=(list||'<p>'+(query?'没有匹配的会话。':'新对话会显示在这里。')+'</p>')+
    (toggle?'<button type="button" id="toggleSessions">'+icon(ui.expanded?'up':'down')+(ui.expanded?'收起会话':'更多会话 · '+count(extra))+'</button>':'');
  $('toggleSessions')?.addEventListener('click',()=>{ui.expanded=!ui.expanded;renderSessions()});
}
$('sessionQuery').addEventListener('input',renderSessions);
function renderMenu() {
  renderSessions();
  $('view-name').textContent = ui.library ? '文件库' : ui.id ?
    ui.sessions.find(s => s.id === ui.id)?.title || '当前会话' : '文档问答';
  document.querySelector('nav [data-act="docs"]').setAttribute('aria-current', String(ui.library));
  document.title = $('view-name').textContent + ' · 章衡';
}

function renderView(library = false) {
  ui.library = library;
  const chat = !library && ui.runs.length > 0;
  document.querySelector('[data-act="timeline"]').hidden = !chat;
  $('turn-count').textContent = count(ui.runs.length);
  $('hero').hidden = library || chat;
  $('conversation').hidden = !chat;
  $('dock').hidden = library;
  $('library').hidden = !library;
  if(library)listDocs();
  $('quickStart').hidden=library||chat||!ui.docs.length;
  $('hubs').hidden=library||chat;
  $('content').classList.toggle('chat', chat);
  $('content').classList.toggle('catalog', library);
  document.querySelector('[data-act="back"]').hidden = !library;
  question.rows = chat ? 2 : 3;
  menu();
  if (chat) {
    discardExpiredPrefix();
    memory();
    $('conversation').lastElementChild?.scrollIntoView({block: 'start'});
  } else {
    $('memory').hidden = true;
    question.placeholder = questionHint();
    $('content').scrollTop = 0;
  }
}

function session(id, runs) {
  if (ui.id !== id) {
    $('sessionQuery').value='';
    drafts.set(ui.id, {text: question.value, prefix: question.dataset.prefix});
    const saved = drafts.get(id);
    question.value = saved?.text || '';
    question.dataset.prefix = saved?.prefix || '';
  }
  ui.id = id;
  rememberTab();
  ui.runs = runs;
  $('conversation').innerHTML = runs.map(turn).join('');syncSaves();
  view();
}

async function load() {
  const [data, catalog, summary] = await Promise.all([api('state'), api('catalog'),api('note-summary')]).catch(e => {
    ui.ready = false;
    $('lamp').classList.remove('on');
    $('model').textContent = '连接中断';
    throw e;
  });
  const knownMode = (catalog.mode === 'offline' && catalog.model === '本地阅览模式') ||
    (catalog.mode === 'online' && catalog.model === 'glm-4-flashx-250414') ||
    (catalog.mode === 'local' && typeof catalog.model === 'string' &&
      catalog.model.length > 0 && catalog.model.length <= 320);
  if (!/^[0-9a-f]{32}$/.test(catalog.snapshot) || !knownMode) {
    ui.ready = false;
    throw new Error('无法确认服务模式，请检查本地服务。');
  }
  // A service restart invalidates every in-memory citation ID, even when the
  // replacement catalog has the same titles. Never rebind pending actions.
  if (ui.snapshot && ui.snapshot !== catalog.snapshot) {
    ui.ready = false;
    throw new Error('本机服务已重启，请重新加载页面后再操作。');
  }
  ui.snapshot = catalog.snapshot;
  ui.mode = catalog.mode;
  ui.offline = ui.mode === 'offline';
  ui.demo = catalog.demo === true;
  const storage = $('storage');
  storage.title = catalog.temporary ? '关闭服务后清除本次对话与笔记' : '关闭服务后仍保留对话和笔记';
  storage.innerHTML = icon('clock') + (catalog.temporary ? '临时模式' : '本机保存');
  $('version-warning').textContent = ui.demo ? '虚构样例 · 仅供演示' : '请核对原文及版本';
  $('getting-started').textContent = ui.offline
    ? '先打开文件看目录，再输入「第四条原文」或「下一条原文」。'
    : '打开文件查看概览和目录，或直接输入文件名和问题。';
  $('public-warning').innerHTML = icon('shield') + (ui.offline
    ? '本地阅览模式 · 可查条文、对照和记笔记。自由问答可选本机推理或在线模式。'
    : ui.mode === 'local'
    ? '本机推理 · 问题、必要的上文与候选原文将发送至本机模型服务。请确认该服务可信且不会外发。'
    : '仅限公开内容。在线问答会将问题、必要的上文与候选原文发送至智谱，可能计费。请勿输入隐私、密钥或内部资料。');
  ui.docs = catalog.docs;
  ui.sessions = data.sessions;
  ui.ready = true;
  $('lamp').classList.toggle('on', !ui.offline);
  $('model').textContent = (ui.offline ? '' : ui.mode === 'local' ? '本机推理 · ' : '在线 · ') + catalog.model;
  $('model').title = $('model').textContent;
  $('version').textContent = 'V' + catalog.version;
  $('doc-count').textContent = count(ui.docs.length);
  $('scope').innerHTML = `${icon('books')} ${count(ui.docs.length)} 份${ui.demo ? '虚构样例' : '本地文件'} <i></i>
     ${count(ui.docs.reduce((s,d) => s + Number(d.count || 0), 0))} 个可检索片段`;
  const g = $('groups'), prev = g.value;
  const groups = [...new Set(ui.docs.map(d => d.group).filter(Boolean))];
  g.replaceChildren(new Option('全部分组', ''), ...groups.map(name => new Option(name, name)));
  g.hidden = groups.length < 2;
  if (groups.includes(prev)) g.value = prev;
  applySummary(summary);
  quickLinks();
  if(ui.library)listDocs();
  menu();
  if(!ui.id && !ui.runs.length){
    const saved=lastTab();
    if(/^[a-f0-9]{32}$/.test(saved)&&ui.sessions.some(x=>x.id===saved)){
      const data=await api('sessions/'+saved);
      if(data.runs.length){session(saved,data.runs);return}
    }
  }
  if (!ui.id) question.placeholder = questionHint();
  if (ui.id) {
    const {runs} = await api('sessions/' + encodeURIComponent(ui.id));
    if (runs.length) session(ui.id, runs);
    else {
      session('', []);
      notify('原会话已结束，请重新选取文件。');
    }
  }
}

function unprefixedDraft() {
  const old = question.dataset.prefix;
  return old && question.value.startsWith(old) ? question.value.slice(old.length) : question.value;
}

function writeDraft(prefix, draft) {
  const value = prefix + draft;
  if (value.length > question.maxLength) return notify('问题过长，请缩短后再插入。');
  if (reader.open) reader.close();
  if (timeline.open) timeline.close();
  if (ui.library) view();
  question.value = value;
  question.dataset.prefix = prefix;
  if (ui.runs.length) memory();
  question.focus();
  question.setSelectionRange(value.length, value.length);
  return true;
}

function insert(d) {
  if (!d || !ui.ready || ui.busy) return;
  const draft = unprefixedDraft();
  writeDraft(draft.includes(d.project) ? '' : d.project + ' ', draft);
}

function selectedRun() {
  const prefix = /^回到第([1-9]\d*)轮，$/u.exec(question.dataset.prefix || '');
  if (!prefix || !question.value.startsWith(prefix[0])) return;
  const item = turnIndex().find(row => !row.blocked && row.n === +prefix[1]);
  if (item) return ui.runs[item.i];
}

function discardExpiredPrefix() {
  if (!/^回到第[1-9]\d*轮，$/u.test(question.dataset.prefix || '') || selectedRun()) return;
  question.value = unprefixedDraft();
  question.dataset.prefix = '';
}

function renderTimeline() {
  const terms = $('turn-search').value.trim().toLowerCase().split(/\s+/);
  const matches = turnIndex().filter(row => {
    const haystack = [row.question, row.project, row.meta, '第' + row.n + '轮'].join(' ').toLowerCase();
    return terms.every(t => haystack.includes(t));
  });
  $('turn-total').textContent = matches.length + ' / ' + ui.runs.length + ' 轮';
  $('turn-list').innerHTML = matches.map(({i, n, blocked, stop, meta, question:q}) => {
    const number = Number.isSafeInteger(n) && n > 0 ? '第 ' + n + ' 轮' : '记录';
    return `<div class="turn-row${stop ? ' limit' : ''}">
      <button data-act="review" data-i="${i}" title="${esc(q)}">
        <b>${number}</b><span>${esc(q)}</span><small>${esc(meta)}</small>
      </button>
      ${blocked ? `<small title="${esc(blocked)}" aria-label="仅查看，${esc(blocked)}">仅查看</small>` :
        `<button data-act="resume" data-i="${i}" data-n="${n}" aria-label="追问${number}">追问</button>`}
    </div>`;
  }).join('') || '<p class="empty">没有匹配的记录，请更换关键词。</p>';
  $('turn-list').scrollTop = 0;
}

function resume(i, n) {
  if (!ui.ready || ui.busy || !timeline.open) return;
  const item = turnIndex().find(t => t.i === i && t.n === n && !t.blocked);
  if (!item) return notify('该轮仅供查看，请重新选择文件。');
  const draft = unprefixedDraft();
  if (/第\s*[0-9０-９一二三四五六七八九十百千万零〇两]+\s*(?:个问题|次提问|轮|问|次问|条问题)/u.test(draft)) {
    return notify('草稿中已有轮次，请先核对或移除。');
  }
  if (ui.docs.some(d => d.project && d.project !== item.project && draft.includes(d.project))) {
    return notify('草稿中提到了其他文件，请先核对文件名。');
  }
  if (writeDraft('回到第' + n + '轮，', draft)) revealTurn($('conversation').children[i], false);
}

async function ask(clear = false, selection = '') {
  if (!ui.ready || !ui.docs.length) return;
  const q = clear ? '清除上下文' : selection || question.value.trim();
  if (!q) return question.focus();
  $('send').innerHTML = '<i class="spinner"></i>处理中';
  let r;
  try { r = await api('ask', {question: q, session_id: ui.id || undefined}); }
  finally { $('send').innerHTML = icon('send') + '发送'; }
  drafts.delete(ui.id);
  if (!clear && !selection) {
    question.value = '';
    question.dataset.prefix = '';
  }
  if (ui.id !== r.session_id) {
    ui.id = r.session_id;rememberTab();
    ui.runs = [];
    $('conversation').replaceChildren();
  }
  ui.runs.push(r);
  $('conversation').insertAdjacentHTML('beforeend', turn(r, ui.runs.length - 1));
  ui.sessions = [ui.sessions.find(s => s.id === ui.id) ||
    {id: ui.id, title: r.question.slice(0, 55)}, ...ui.sessions.filter(s => s.id !== ui.id)];
  ui.sessions[0].turns=r.context.turn;
  if(r.context.turn===1 && r.context.overview && /^打开文件编号/.test(r.question))
    ui.sessions[0].title=r.context.overview.doc.title;
  view();
  syncSaves();
  if (!reader.open && !mobile.matches) question.focus({preventScroll: true});
}

const origins = {
  explicit: '本轮指定', follow: '沿用上文', return: '回到前文', switch: '切换文件',
  none: '未指定文件', clear: '已清除上下文', clarify: '待确认'
};
const labels = {answered:'已回答', abstained:'证据不足', clarify:'待补充', conflict:'资料冲突', invalid:'输出未通过校验',
  rejected:'未通过', pending:'待审核', approved:'已通过'};
const nodeNames = {
  intake:'接收问题', remember:'识别上下文', partition:'拆解问题', gather:'检索原文',
  attribute:'逐项取证',validate:'校验原文',expand:'补全上下文',commit:'记录来源', reconcile:'局部复核', publish:'组织回答', verify:'核对引用',
  draft:'起草', checkpoint:'保存进度'
};

function renderMemory() {
  const selected = selectedRun();
  const c = (selected || ui.runs.at(-1))?.context;
  const key = activeFile();
  const active = !!key;
  const d = active ? ui.docs[docIndex(key)] : null;
  const summary = active ? [d ? titleOf(d) : key, c?.article].filter(Boolean).join(' · ') : '';
  $('memory').hidden = !active;
  question.placeholder = questionHint(active);
  if (!active) return;
  $('memory').innerHTML = `${icon('memory')}${selected ? '<small>第 ' + c.turn + ' 轮</small>' : '<span>当前文件</span>'}
    <button type="button" data-act="read" data-i="${docIndex(key)}" title="${esc(summary)}"
      aria-label="查阅上下文原文 ${esc(summary)}"
      ${d ? '' : 'disabled'}><b>${esc(summary)}</b></button>
    <button type="button" class="end" data-act="clear" title="停止沿用此前文件与条件">清除</button>`;
}

function context(c) {
  if (!c) return '';
  const base = Number.isInteger(c.based_on) && c.based_on > 0 && c.based_on < c.turn
    ? `<button data-act="jump" data-n="${c.based_on}">第 ${c.based_on} 轮${icon('up')}</button>` : '';
  const i = docIndex(c.project);
  const doc = i < 0 ? esc(c.project) : `<button data-act="read" data-i="${i}">${esc(titleOf(ui.docs[i]))}</button>`;
  const fields = [['文件', doc], ['条款', esc(c.article)], ['上文', esc(c.subject)], ['本轮关注', esc(c.focus)]];
  return `<div class="turn-context">
    <details><summary>${icon('memory')}${esc(origins[c.origin] || '上下文')}
      ${c.article ? '<b>' + esc(c.article) + '</b>' : ''}${icon('down')}</summary>
      <dl>${fields.filter(([,v]) => v).map(([k,v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')
        || '<dd>本轮没有可沿用的文件。</dd>'}</dl></details>${base}</div>`;
}

function citations(r) {
  const valid = new Map();
  const seen = new Set();
  for (const c of r.citations || []) {
    const n = Number(c?.n);
    if (!Number.isSafeInteger(n) || n < 1 || String(c.n) !== String(n)) continue;
    if (seen.has(n)) { valid.delete(n); continue; }
    seen.add(n);
    if (typeof c.source !== 'string' || !c.source || typeof c.text !== 'string' || !c.text.trim()) continue;
    if (c.excerpt != null && (typeof c.excerpt !== 'string' || !c.excerpt.trim() || !c.text.includes(c.excerpt))) continue;
    valid.set(n,c);
  }
  return valid;
}

function trace(r) {
  const nodes = r.nodes || [], events = r.trace || [];
  const peak = Math.max(1, ...(r.node_ms || []).filter(Number.isFinite));
  const steps = nodes.map((node,i) => {
    const time = r.node_ms?.[i];
    return `<li><span>${i+1}. ${esc(nodeNames[node] || node)}</span>
      <code>${esc(node)}</code><meter min="0" max="${peak}" value="${Number(time) || 0}"
        aria-label="相对最慢步骤的耗时"></meter>${elapsed(time)}</li>`;
  }).join('');
  const log = events.map(step =>
    `<li><b>${esc(step.tool)}</b> · ${elapsed(step.ms)}<p>${esc(step.detail)}</p></li>`).join('');
  return `<details class="trace"><summary>${icon('trace')}运行轨迹${icon('down')}</summary>
    <div>模型调用 ${esc(r.model_calls ?? '—')} 次 · ${esc(r.tokens ?? '未提供')} Token · 降级 ${esc(r.fallbacks ?? '—')} 次</div>
    <ol class="nodes">${steps}</ol>
    ${log ? `<details><summary>工具记录 · ${events.length} 条${icon('down')}</summary><ol>${log}</ol></details>` : ''}
    <small>运行 ID　${esc(r.id)}</small></details>`;
}

function reference(n, item = '') {
  return `<button class="ref" data-act="evidence" data-n="${n}" data-item="${item}" aria-label="查看原文 ${n}">[${n}]</button>`;
}

// Python measures offsets in Unicode code points. Split before slicing, then
// escape each piece independently. Do not look for the first equal phrase.
function coreText(chars, {a, b}, start = 0, end = chars.length) {
  const part = (i,j) => esc(chars.slice(i,j).join(''));
  const compact = b - a <= 10 && !/[\r\n\t]/.test(chars.slice(a,b).join(''));
  return part(start,a) + `<mark class="core${compact ? ' compact' : ''}" title="核心摘录，请结合前后文阅读">`
    + part(a,b) + '</mark>' + part(b,end);
}

// Accept a complete, unambiguous set of boundaries from the publishing trace.
// If the record is missing or inconsistent, leave the original answer intact.
function verifiedItems(r, refs) {
  if (r.status !== 'answered' || !Array.isArray(r.trace) || typeof r.answer !== 'string') return null;
  const events = r.trace.filter(e => e.tool === '原文边界');
  if (!events.length || events.length > 8) return null;
  const points = r.trace.filter(e => e.tool === '问点');
  if (points.length && points.length !== events.length) return null;
  const bounds = new Map();
  for (const e of events) {
    const m = /^第([1-8])项 · (.+) · 核心 (\d+)–(\d+) · 交付 (\d+)–(\d+)$/u.exec(e.detail);
    if (!m || bounds.has(+m[1]) || +m[1] > events.length) return null;
    const numbers = m.slice(3).map(Number);
    if (!numbers.every((n,i) => Number.isSafeInteger(n) && String(n) === m[i+3])) return null;
    const [a,b,start,end] = numbers;
    bounds.set(+m[1], {locator:m[2], a,b,start,end});
  }

  const ends = [...r.answer.matchAll(/ \[([1-9]\d*)\](?=\n\n|$)/g)];
  if (ends.length !== events.length) return null;
  const used = new Set(), items = [];
  let cursor = 0;
  for (const [i, token] of ends.entries()) {
    const n = Number(token[1]), c = refs.get(n), span = bounds.get(i+1);
    if (!c || String(n) !== token[1] || c.locator !== span.locator) return null;
    if (!used.has(n) && n !== used.size+1) return null;
    used.add(n);
    const {a,b,start,end} = span, chars = Array.from(c.text);
    if (!(start <= a && a < b && b <= end && end <= chars.length)) return null;
    const delivered = chars.slice(start,end).join('');
    const row = r.answer.slice(cursor,token.index);
    if (!row.endsWith(delivered)) return null;
    const prefix = row.slice(0,row.length-delivered.length);
    if (events.length === 1) {
      if (prefix) return null;
    } else {
      const sep = '　→　';
      if (!prefix.endsWith(sep) || prefix.length === sep.length) return null;
      let label = prefix.slice(0,-sep.length);
      if (r.projects?.length > 1) {
        if (!c.project || !label.startsWith(c.project + ' · ')) return null;
        label = label.slice(c.project.length + 3);
      }
      const point = Array.from(label).slice(0,120).join('');
      if (points.length && !String(points[i].detail).startsWith(point + ' · ')) return null;
    }
    cursor = token.index + token[0].length + 2;
    items.push({n, prefix, chars, span, expanded:start !== a || b !== end});
  }
  return used.size === refs.size && cursor === r.answer.length + 2 ? items : null;
}

function answerHtml(r, refs) {
  const items = verifiedItems(r, refs);
  if (!items) return esc(r.answer).replace(/\[([1-9]\d*)\]/g,
    (token, n) => refs.has(+n) ? reference(n) : token);
  return items.map(({n,prefix,chars,span,expanded}, i) => {
    const {start,end} = span;
    const value = expanded ? coreText(chars, span, start, end) : esc(chars.slice(start,end).join(''));
    return esc(prefix) + value + ' ' + reference(n, i+1);
  }).join('\n\n');
}

function highlight(value, term) {
  const s = String(value || '');
  if (!term) return esc(s);
  const search = new RegExp(term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'giu');
  let cursor = 0, html = '';
  for (const m of s.matchAll(search)) {
    html += esc(s.slice(cursor, m.index)) + '<mark>' + esc(m[0]) + '</mark>';
    cursor = m.index + m[0].length;
  }
  return html + esc(s.slice(cursor));
}

function sectionText(i, term = '') {
  const {chunks, citation, match} = reading;
  const c = chunks[i];
  const header = [c.locator, c.title].filter(Boolean).join(' · ');
  const quote = i === match && citation?.excerpt || '';
  const n = i === match ? '<strong>引文 [' + Number(citation.n) + ']</strong> ' : '';
  const body = i === match && !term && reading.core
    ? coreText(Array.from(c.text), reading.core) : highlight(c.text, term || quote);
  return `<small>${n}${highlight(header, term)}</small><p>${body}</p>${Number.isInteger(c.id)&&!reading.unverified?saveLink(c.id):""}`;
}

function locate(step = 0) {
  const {hits} = reading;
  const prev = reading.selected;
  if (prev != null) {
    const current = $('chunks').children[prev];
    current.classList.remove('active');
    current.innerHTML = sectionText(prev);
    reading.selected = null;
  }
  if (!hits.length) return;
  const pos = reading.pos = (reading.pos + step + hits.length) % hits.length;
  const i = reading.selected = hits[pos];
  const target = $('chunks').children[i];
  const term = $('find').value.trim();
  if (term) target.innerHTML = sectionText(i, term);
  target.classList.add('active');
  const el = target.querySelector('mark') || target;
  const scroll = $('chunks');
  scroll.scrollTop += el.getBoundingClientRect().top - scroll.getBoundingClientRect().top
    - Math.max(10, (scroll.clientHeight - el.getBoundingClientRect().height) / 2);
  if (term) $('matches').textContent = `${pos+1}/${hits.length}`;
}

// Build the document just once. Replacing every section for each keystroke
// makes common one-character searches in long statutes expensive.
function drawReader() {
  const {chunks, match} = reading;
  const term = $('find').value.trim(), lower = term.toLowerCase();
  const article=/^第?\s*[0-9０-９零〇一二三四五六七八九十百千两]+条(?:之[0-9０-９零〇一二三四五六七八九十百千两]+)?$/u.test(term)?articleKey(term):'';
  reading.hits = [];
  reading.pos = 0;
  if (!reading.searchable) {
    reading.searchable = chunks.map(c => [c.locator, c.title, c.text].join('\n').toLowerCase());
    $('chunks').innerHTML = chunks.map((c,i) =>
      `<section class="${i === match ? 'quoted' : ''}">${sectionText(i)}</section>`).join('');
  }
  reading.searchable.forEach((s, i) => {
    if (term ? article?[chunks[i].locator,chunks[i].title,chunks[i].text].some(x=>articleKey(x)===article):s.includes(lower) : i === reading.anchor) reading.hits.push(i);
  });
  $('matches').textContent = term ? '无匹配' : `${count(chunks.length)} 段`;
  for (const el of document.querySelectorAll('[data-act="prev"],[data-act="next"]')) {
    el.disabled = !term || reading.hits.length < 2;
  }
  locate();
  if (!reading.hits.length) $('chunks').scrollTop = 0;
}

// A saved citation is authoritative only when both its location and its text
// agree with this document version. Never substitute a similar paragraph.
function citedIndex(chunks, c) {
  return chunks.findIndex(p => p.text === c.text && (
    p.id != null && c.id != null ? p.id === c.id :
      c.locator != null && p.locator === c.locator
  ));
}

// Keep article matching local to navigation. It never changes the answer,
// the text of the source, or the context sent to the model.
function articleKey(s) {
  const m = /^(?:第\s*)?([0-9零〇一二三四五六七八九十百千两]+)\s*条(?:之([0-9零〇一二三四五六七八九十百千两]+))?/u
    .exec(String(s || '').normalize('NFKC').trim());
  if (!m) return '';
  const number = digits => {
    let total = 0, part = 0;
    for (const ch of digits.replaceAll('〇','零').replaceAll('两','二')) {
      const unit = {十:10,百:100,千:1000}[ch];
      if (unit) {
        total += (part || 1) * unit;
        part = 0;
      } else part = part * 10 + (Number.isInteger(+ch) ? +ch : '零一二三四五六七八九'.indexOf(ch));
    }
    return total + part;
  };
  return number(m[1]) + '/' + (m[2] ? number(m[2]) : 0);
}

function contextAnchor(chunks, run, source) {
  const refs = Array.from(citations(run).values()).filter(c => c.source === source);
  const key = articleKey(run.context?.article);
  const related = c => key && [c.title, c.locator, c.text].some(s => articleKey(s) === key);
  const matches = refs.map(c => citedIndex(chunks, c)).filter(i => i >= 0);
  const cited = matches.find(i => related(chunks[i]));
  if (cited != null) return cited;
  const article = key ? chunks.findIndex(related) : -1;
  return article >= 0 ? article : matches[0] ?? -1;
}

async function read(i, citation, run, core) {
  const d = ui.docs[i];
  if (!d && !citation) return;
  const source = citation?.source || d.source;
  pending?.abort();
  pending = new AbortController();
  const {signal} = pending;
  reading = {i, citation, core, chunks:[], match:-1, anchor:-1};
  $('reader-title').textContent = $('reader-title').title = d ? titleOf(d) : source;
  $('provenance').textContent = [source, citation?.version && `v${citation.version}`].filter(Boolean).join(' · ');
  $('find').value = '';
  $('find').disabled = true;
  $('matches').textContent = '';
  for (const action of ['prev','next']) document.querySelector(`[data-act="${action}"]`).disabled = true;
  document.querySelector('[data-act="place"]').hidden = !d;
  const locateButton = document.querySelector('[data-act="locate"]');
  locateButton.hidden = true;
  $('chunks').textContent = '正在读取原文…';
  reader.showModal();
  for (const el of reader.querySelectorAll('.reader-head,#reader-title,#provenance')) el.scrollTop = 0;
  let chunks, match = -1;
  try {
    const params = new URLSearchParams({name:source});
    if (citation?.version != null) params.set('version', citation.version);
    chunks = (await api('documents?' + params, undefined, signal)).chunks;
    if (!chunks?.length) throw new Error('该文档未返回可读片段。');
    if (citation) {
      match = citedIndex(chunks, citation);
      if (match < 0) throw new Error('无法精确定位到原文版本。');
    }
  } catch (e) {
    if (signal.aborted) return;
    if (!citation) {
      $('chunks').textContent = e.message;
      return;
    }
    reading.unverified=true;
    chunks = [citation];
    match = 0;
    $('provenance').append('　仅显示本轮保存的引文，未能核对全文。');
  }
  if (signal.aborted) return;
  const anchor = run ? contextAnchor(chunks, run, source) : match;
  Object.assign(reading, {chunks, match, anchor});
  locateButton.hidden = anchor < 0;
  locateButton.innerHTML = icon('target') + (citation ? '回到引文' : '回到上下文');
  $('find').disabled = false;
  drawReader();syncSaves();
}

function openLibrary() {
  toggleNav(false);
  view(true);
  $('search').focus();
  $('search').select();
}

function revealTurn(turn, focus = true) {
  if (!turn) return notify('该轮会话超出当前历史记录范围。');
  if (timeline.open) timeline.close();
  if (focus) turn.focus({preventScroll:true});
  turn.scrollIntoView({block:'start'});
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    turn.querySelector('.q').animate([{backgroundColor:'#f6dc99'}, {backgroundColor:'#e7f3ed'}], 1400);
  }
}

function handleClick(button) {
  const {act,i,n} = button.dataset;
  const r = ui.runs[button.closest('article')?.dataset.index];
  if (button.closest('#sidebar')) toggleNav(false);
  switch (act) {
    case 'nav':
      if (mobile.matches) {
        toggleNav(true);
        document.querySelector('[data-act="close-nav"].mobile').focus();
      } else {
        document.body.classList.toggle('fold');
        toggleNav(false);
        $('sidebar').inert = document.body.classList.contains('fold');
      }
      break;
    case 'close-nav': toggleNav(false); break;
    case 'new':
      session('', []);
      error();
      question.focus();
      break;
    case 'refresh': exclusive(load); break;
    case 'session':
      exclusive(async () => {
        const sid = ui.sessions[i].id;
        const {runs} = await api('sessions/' + encodeURIComponent(sid));
        session(sid, runs);
      });
      break;
    case 'docs': openLibrary(); break;
    case 'timeline':
      if (ui.busy || !ui.runs.length) break;
      $('turn-search').value = '';
      timeline.showModal();
      drawTimeline();
      if (!mobile.matches) $('turn-search').focus();
      break;
    case 'dismiss': timeline.close(); break;
    case 'resume': resume(Number(i), Number(n)); break;
    case 'back': view(); break;
    case 'clear': confirmClear();break;
    case 'insert': insert(ui.docs[i]); break;
    case 'read': read(Number(i), null, button.closest('#memory') ? selectedRun() || ui.runs.at(-1) : r); break;
    case 'workspaceContext': workspaceShowLinked(r,button);break;case 'evidence': {
      const refs = citations(r), c = refs.get(Number(n));
      const item = button.dataset.item && verifiedItems(r, refs)?.[Number(button.dataset.item) - 1];
      const group=button.dataset.item?.startsWith('g')?sourceGroups(r,refs)?.[Number(button.dataset.item.slice(1))]:null;
                const core = group?.n===Number(n)?group.span:(item?.n === Number(n) && item.expanded ? item.span : null);
      if (c) read(docIndex(c.source), c, null, core);
      break;
    }
    case 'review': revealTurn($('conversation').children[Number(i)]); break;
    case 'jump': revealTurn(document.querySelector(`article[data-turn="${Number(n)}"]`)); break;
    case 'copy':
      if (!navigator.clipboard) return notify('当前浏览器不支持复制，请选择文本后复制。');
      navigator.clipboard.writeText(r.answer).then(() => notify('已复制回答。'), () => notify('请允许剪贴板访问或手动复制。'));
      break;
    case 'locate':
      if (reading.chunks.length) {
        $('find').value = '';
        drawReader();
      }
      break;
    case 'next': locate(1); break;
    case 'prev': locate(-1); break;
    case 'place': { const i=reading.i;reader.close();exclusive(()=>selectDoc(i));break; }
    case 'close': reader.close(); break;
  }
}

$('search').addEventListener('input', listDocs);
$('turn-search').addEventListener('input', drawTimeline);
timeline.addEventListener('close', () => {
  if (timeline.open) return;
  $('turn-list').replaceChildren();
  if (timeline.contains($('toast'))) $('toast').hidden = true;
});
question.addEventListener('input', () => {
  if (question.dataset.prefix && !question.value.startsWith(question.dataset.prefix)) {
    question.dataset.prefix = '';
    if (ui.runs.length) memory();
  }
});
$('groups').addEventListener('change', listDocs);
$('find').addEventListener('input', drawReader);
$('ask').addEventListener('submit', e => {
  e.preventDefault();
  exclusive(() => ask());
});
reader.addEventListener('close', () => {
  if (reader.open) return;
  pending?.abort();
  reading = null;
  $('chunks').replaceChildren();
});
document.addEventListener('click', e => {
  const button = e.target.closest('[data-act]');
  if (button && !button.disabled) click(button);
  if (e.target === reader && e.clientX < reader.getBoundingClientRect().left) reader.close();
});
document.addEventListener('keydown', e => {
  if (e.isComposing || e.keyCode === 229) return;
  if (reader.open && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f' && !$('find').disabled) {
    e.preventDefault();
    $('find').focus();
    $('find').select();
  }
  if (e.key === 'Escape' && !document.querySelector('dialog[open]')) {
    if (document.body.classList.contains('open')) toggleNav(false);
    else if (ui.library && !$('search').value) view();
  }
  if (e.key === 'Enter' && e.target === question && !e.shiftKey) {
    e.preventDefault();
    if (!ui.busy) $('ask').requestSubmit();
  }
  if (e.key === 'Enter' && e.target === $('find') && e.target.value.trim()) locate(e.shiftKey ? -1 : 1);
});
mobile.addEventListener('change', () => toggleNav(false));
toggleNav(false);

// Collapse only byte-identical excerpts with the same reference number.
// The raw answer stream remains intact for replay, export and scoring.
function sourceGroups(run,refs) {
  if(run.status!=='answered')return null;
  const map=new Map();
  const items=run.answer.split('\n\n');
  for (const [i,row] of items.entries()){
    const parts=row.match(/^([\s\S]+) \[([1-9]\d*)\]$/u);
    if(!parts)return null;
    const n=Number(parts[2]), cite=refs.get(n);
    if(!cite || cite.project!==run.context?.project)return null;
    const cut=parts[1].indexOf('　→　');
    const label=cut<0?'':parts[1].slice(0,cut);
    const text=cut<0?parts[1]:parts[1].slice(cut+3);
    const off=cite.text.indexOf(text);
    if(!text||off<0)return null;
    const key=JSON.stringify([n,text]);
    if(!map.has(key)){
      const start=Array.from(cite.text.slice(0,off)).length, end=start+Array.from(text).length;
      const span=cite.text.lastIndexOf(text)===off?{start,end,a:start,b:end}:null;
      map.set(key,{text,n,labels:[],seq:[],span});
    }
    const item=map.get(key);
    item.seq.push(i+1);
    if(label)item.labels.push(label);
  }
  return [...map.values()];
}

function sourceView(run,refs){
  const groups=sourceGroups(run,refs);
  if(!groups)return answerHtml(run,refs);
  const cards=groups.map(({text,n,labels,seq},i)=>{
    const cite=refs.get(n);
    const name=labels.length?labels.map(esc).join('　/　'):(groups.length===1?'原文摘录':'第 '+seq.join('、')+' 项');
    const location=[cite.locator].filter(Boolean).map(esc).join(' · ');
    return '<div class="workspaceSource"><div class="workspacePoint">'+name+'</div>'+esc(text)+' '+reference(n,'g'+i)+'<div class="workspaceOrigin">'+location+saveLink(cite.id)+'</div>'+((run.table_context?.[n]||run.context?.evidence?.[n-1]?.paragraph)?'<details class="workspaceDetail"><summary>核对依据'+icon('down')+'</summary>'+workspaceCellContext(run,n)+workspaceProof(run,n)+'</details>':'')+'</div>';
  });
  return cards.join('');
}

function workspaceProof(run,n){
  const m=run.context?.evidence?.[n-1]
  if(!m || !m.paragraph)return ''
  const cell=m.cell
  const location=m.pdf_page?'PDF 第 '+m.pdf_page+' 页，提取文本第 '+m.pdf_line+' 行':'原文第 '+m.paragraph+' 段'
  const coord=[location,'规范化字符区间 ['+m.span.join(', ')+')']
  if(cell)coord.push('表 '+cell[0]+' · 第 '+cell[1]+' 行第 '+cell[2]+' 列')
  if(m.toc_page)coord.push('目录标注第 '+m.toc_page+' 页')
  const types={SUBJECT:'主体',MONEY:'金额',TIME:'时间',CONDITION:'条件',EXCEPTION:'例外'}
  const terms=(m.terms||[]).map(([k,v])=>'<span class="workspacePill">'+esc(types[k]||k)+' · '+esc(v)+'</span>').join('')
  const links={path:'章节',xref:'关联条款',lead:'前置语境',table:'表头与行名',children:'下属原文'}
  const lines=Object.entries(m.links||{}).flatMap(([k,v])=>v.map(i=>'<button type="button" aria-expanded="false" data-act="workspaceContext" data-n="'+Number(n)+'" data-line="'+Number(i)+'">'+esc(links[k]||k)+' · 第 '+Number(i)+' 行</button>'))
  return '<details class="workspaceProof"><summary>查看章节、原文坐标与条件</summary>'+
    (m.path?.length?'<div><b>'+m.path.map(esc).join(' › ')+'</b></div>':'')+
    '<div>'+coord.map(esc).join(' · ')+'</div>'+
    (lines.length?'<div class="workspaceNav">'+lines.join(' ')+'</div><div role="status" class="workspaceRelated" hidden></div>':'')+
    (terms?'<div>'+terms+'</div><small>小模型抽取的是候选信息，请以引用原文为准。</small>':'')+'</details>'
}

async function workspaceShowLinked(r,button){
  const p=button.closest('.workspaceProof'),target=p.querySelector('.workspaceRelated')
  const n=Number(button.dataset.n),line=Number(button.dataset.line),c=citations(r).get(n)
  const anchor=r.context?.evidence?.[n-1]
  if(!anchor||!c||!Object.values(anchor.links||{}).some(a=>a.includes(line)))return
  const opened=button.getAttribute('aria-expanded')==='true'
  for(const b of p.querySelectorAll('.workspaceNav button'))b.setAttribute('aria-expanded','false')
  if(opened){target.hidden=true;target.replaceChildren();return}
  button.setAttribute('aria-expanded','true')
  target.hidden=false;target.textContent='正在核对文件版本…'
  try{
    const args=new URLSearchParams({name:c.source})
    if(c.version!=null)args.set('version',c.version)
    const {chunks}=await api('documents?'+args)
    if(button.getAttribute('aria-expanded')!=='true')return
    if(citedIndex(chunks,c)<0)throw Error()
    const base='第'+line+'行'
    const entries=chunks.filter(x=>x.locator===base||x.locator?.startsWith(base+'（PDF 第'))
    if(entries.length!==1)throw Error()
    target.textContent=button.textContent+'　'+entries[0].text
  }catch{
    if(button.getAttribute('aria-expanded')==='true')target.textContent='未能核对相同版本中的位置，请通过引文查看原件。'
  }
}

function workspaceCellContext(run,n){
  const grid=run.table_context?.[n]
  if(!grid)return ''
  const name='表 '+Number(grid.table)+' · 第 '+Number(grid.row)+' 行第 '+Number(grid.col)+' 列'
  const one=x=>'<div'+(x.selected?' class="active"':'')+'><span>'+Number(x.row)+' 行 '+Number(x.col)+' 列</span><b>'+esc(x.text)+'</b></div>'
  const band=(title,list)=>list.length?'<h5>'+title+'</h5>'+list.map(one).join(''):''
  return '<details class="table_context"><summary>'+name+' · 核对行列</summary>'+
    band('候选列头',grid.heads)+band('合并行名',grid.inherited)+band('本行原文',grid.cells)+
    (grid.omitted?'<small>仅展示最接近引用位置的 16 个片段</small>':'')+
    '<small>高亮为引用位置。其他内容供对照，不参与回答。</small></details>'
}

// Read only the graph's plan. An answer may quote one passage for several points.
function workspaceQuestions(c){
  if(!c || c.origin==='clear')return ''
  const axes=Array.isArray(c.question_facets)?c.question_facets.filter(x=>typeof x==='string' && x.trim()):[]
  const state=[c.is_correction?'已改口 · 重新检索':'',c.inherited_facets?'沿用问点':''].filter(Boolean)
  if(!state.length && axes.length<2)return ''
  if(axes.length)state.push('问点 '+axes.length+' 项')
  const name=state.join('　·　')
  if(!axes.length)return '<div class="workspacePlan">'+name+'</div>'
  const items=axes.map(x=>'<li>'+esc(x)+'</li>').join('')
  return '<details class="workspacePlan"><summary>'+name+'</summary><ol>'+items+'</ol></details>'
}

;

// 研究工具的导航、编辑、历史边界和提交事件
const workspaceDesk = {mode:'',q:'',topic:'',notes:[],first:'',second:'',section:'',term:'',offset:0,center:null,cmp:'',hist:'',before:0};
const panel=$('studio'), workspaceEdit=$('workspaceEdit');
const workspaceWrap=(text,fn)=>'<button type="button" data-tool="'+fn+'">'+text+'</button>';
const workspaceCtl=(label,to,k='',v='',cl='')=>`<button type="button" class="${cl}" data-tool="${to}" ${k?'data-'+k+'="'+esc(v)+'"':''}>${label}</button>`;
const workspaceParams=data=>new URLSearchParams(Object.entries(data).filter(([k,v])=>v!==null&&v!==undefined));
const workspaceGet=(url,data={})=>api(url+'?'+workspaceParams(data));
const D=workspaceDesk;
const workspaceBounds=new Map(), workspaceParked=new Map();
const workspaceRef=/^回到第([1-9]\d*)轮，$/u;
const workspaceRestore=document.createElement('button');
workspaceRestore.type='button';workspaceRestore.dataset.tool='workspaceRestore';workspaceRestore.hidden=true;
workspaceRestore.textContent='恢复清空前的草稿';
$('memory').after(workspaceRestore);
function workspaceDraft(sid){
  return sid===ui.id?{text:question.value,prefix:question.dataset.prefix}:drafts.get(sid);
}
function workspacePin(sid){
  const d=workspaceDraft(sid);
  return d?.prefix&&d.text.startsWith(d.prefix)?Number(workspaceRef.exec(d.prefix)?.[1]||0):0;
}
function workspaceUpdateBounds(sid,floor,total,submitted=''){
  const old=workspaceBounds.get(sid);
  if(old&&floor>old.floor){
    // Preserve the user's words separately. Never put an expired follow-up
    // back in the composer without its original scope and without consent.
    const d=workspaceDraft(sid);
    const text=workspacePin(sid)?d.text.slice(d.prefix.length):d?.text;
    if(text?.trim()&&text.trim()!==submitted)workspaceParked.set(sid,text);
    drafts.delete(sid);
    if(sid===ui.id){question.value='';question.dataset.prefix='';D.hist='';D.before=0}
  }
  workspaceBounds.set(sid,{floor,total});
  workspaceRestore.hidden=!workspaceParked.has(ui.id);
}
async function api(path,body,signal){
  const page=/^sessions\/([a-f0-9]{32})(?:\?|$)/.exec(path);
  if(page&&!path.includes('?')&&workspacePin(page[1]))path+='?pin='+workspacePin(page[1]);
  if(path==='ask'&&body?.session_id&&ui.runs.length)
    body={...body,expected_turn:ui.runs.at(-1).context.turn};
  const result=await request(path,body,signal);
  if(page&&Number.isInteger(result.floor))workspaceUpdateBounds(page[1],result.floor,result.total);
  if(path==='ask'&&result.context){
    const sid=result.session_id,c=result.context;
    workspaceUpdateBounds(sid,c.origin==='clear'?c.turn:workspaceBounds.get(sid)?.floor||0,c.turn,body.question);
  }
  return result;
};
function memory(){
  renderMemory();
  const latest=ui.runs.at(-1)?.context?.turn||0;
  if(!selectedRun()&&latest<=(workspaceBounds.get(ui.id)?.floor||0)){
    $('memory').hidden=true;question.placeholder=questionHint();
  }
};
function drawTimeline(){
  renderTimeline();
  const total=workspaceBounds.get(ui.id)?.total||ui.runs.length;
  const p=timeline.querySelector('p');
  p.innerHTML=total>ui.runs.length
    ?'当前已载入 '+ui.runs.length+' / '+total+' 轮。'+workspaceCtl('搜索全部轮次','allturns')
    :'点击问题查看记录。「追问」只在草稿前插入轮次。';
};
function workspaceResetPage(){
  D.mode='';panel.hidden=true;$('content').hidden=false;
  document.querySelectorAll('nav [data-tool]').forEach(b=>b.removeAttribute('aria-current'));
}
function view(x=false){
  workspaceResetPage();renderView(x);$('hubs').hidden=x||!!ui.runs.length;
  workspaceRestore.hidden=!workspaceParked.has(ui.id);
  syncSaves();
  $('turn-count').textContent=count(workspaceBounds.get(ui.id)?.total||ui.runs.length);
};
function menu(){
  renderMenu();
  if(!ui.sessions.length)$('sessions').innerHTML='<p>发出第一个问题后，可在这里继续会话。</p>';
};

function turnIndex(){
  const out=[];let barrier='';
  const floor=workspaceBounds.get(ui.id)?.floor||0;
  for(let i=ui.runs.length-1;i>=0;i--){
    const r=ui.runs[i],c=r.context||{},n=c.turn;
    const stop=c.origin==='clear'?'已清除上下文':'';
    if(stop||n<=floor)barrier='已清除上下文';
    const blocked=barrier||(r.status!=='answered'||!c.project||r.projects?.length!==1?'没有可核验的单文件记忆':'');
    out.push({i,n,blocked,stop,meta:[c.project,c.article,labels[r.status]].filter(Boolean).join(' · '),question:r.question,project:c.project});
  }
  return out;
};
function click(b){
  if(ui.busy&&['docs','back','new','place'].includes(b.dataset.act))return;
  if(b.dataset.act==='jump'&&!document.querySelector('article[data-turn="'+Number(b.dataset.n)+'"]')){
    exclusive(()=>workspacePast(+b.dataset.n,false));return;
  }
  if(b.dataset.act==='refresh'&&D.mode){
    const mode=D.mode;exclusive(async()=>{await load();await workspaceRender(mode)});return;
  }
  return handleClick(b);
};

function workspaceText(id,title,val,placeholder=''){
  return `<label class="workspaceQuery">${title}<input id="${id}" type="search" autocomplete="off" value="${esc(val)}" placeholder="${esc(placeholder)}" maxlength="120"></label>`;
}
function workspaceHighlight(str,spans){
  if(!spans?.length)return esc(str);
  let at=0,html='';const xs=Array.from(str);
  for(const [a,b]of spans){html+=esc(xs.slice(at,a).join(''))+'<mark>'+esc(xs.slice(a,b).join(''))+'</mark>';at=b}
  return html+esc(xs.slice(at).join(''));
}
function workspaceExcerpt(r,spans,search=''){
  if(!r)return '';
  const head=[r.locator,r.path].filter(Boolean).join(' · ');
  let txt=workspaceHighlight(r.text,spans);
  if(search.trim()){
    const term=search.trim().split(/\s+/)[0];
    const head=r.text.match(/^第\s*[零〇一二两三四五六七八九十百千万0-9０-９]+\s*条(?:之[零〇一二两三四五六七八九十百千万0-9０-９]+)?/u)?.[0];
    txt=highlight(r.text,head&&articleKey(term)===articleKey(head)?head:term);
  }
  return `<div class="workspaceFragment ${r.id===D.center&&D.mode==='browse'?'workspaceCenter':''}" data-workspaceRef="${r.id}">
    <small>${esc(head||'片段 '+r.position)}</small><p>${txt}</p>
    <div class="workspaceRow">${saveLink(r.id)}${D.mode==='browse'&&!D.term?'':workspaceCtl('看上下文','locate','row',r.id)}${workspaceCtl('追问','discuss','row',r.id)}</div></div>`;
}
function workspacePager(result){
  const a=result.offset, b=a+result.rows.length;
  return `<div class="workspaceRow workspacePager"><span>${result.total?count(a+1)+' – '+count(b):'0'} / ${count(result.total)}</span>
    ${a?workspaceCtl('上一页','page','offset',Math.max(0,a-24)):''}${b<result.total?workspaceCtl('下一页','page','offset',b):''}</div>`;
}

async function workspacePast(n,resume){
  let runs=ui.runs;
  if(!runs.find(r=>r.context?.turn===n)){
    const data=await workspaceGet('sessions/'+encodeURIComponent(ui.id),{before:n+1});
    const map=new Map([...data.runs,...ui.runs].map(r=>[r.context.turn,r]));
    runs=Array.from(map.values()).sort((a,b)=>a.context.turn-b.context.turn);
    session(ui.id,runs);
  }else view();
  const target=$('conversation').querySelector('[data-turn="'+n+'"]');
  if(resume){
    const item=turnIndex().find(r=>r.n===n), draft=unprefixedDraft();
    if(!item||item.blocked)return notify('该轮仅供查看，请重新选择文件。');
    if(/第\s*[0-9０-９一二三四五六七八九十百千万零〇两]+\s*(?:个问题|次提问|轮|问|次问|条问题|条消息|次对话)/u.test(draft))
      return notify('草稿中已有轮次，请先核对或移除。');
    if(ui.docs.some(d=>d.project!==item.project&&[d.project,d.title].some(t=>t&&draft.includes(t))))
      return notify('草稿中提到了其他文件，请先核对文件名。');
    if(!writeDraft('回到第'+n+'轮，',draft))return;
  }
  revealTurn(target,!resume);
}
let workspaceModal;
function workspaceEditor(title,html,save,callback){
  $('editBody').innerHTML='<h2 id="editTitle">'+esc(title)+'</h2>'+html;
  $('workspaceSave').textContent=save;$('editWarning').textContent='';workspaceModal=callback;
  workspaceEdit.showModal();workspaceEdit.scrollTop=0;
  workspaceEdit.querySelector('input,textarea')?.focus({preventScroll:true});
}

$('noteForm').addEventListener('submit',async e=>{
  e.preventDefault();if($('workspaceSave').disabled)return;
  $('workspaceSave').disabled=true;$('editWarning').textContent='';
  try{const msg=await workspaceModal();workspaceEdit.close();if(msg)notify(msg)}catch(e){$('editWarning').textContent=e.message}finally{$('workspaceSave').disabled=false}
});

panel.addEventListener('submit',e=>{
  if(!['workspaceLookup','workspaceFilter','workspacePast'].includes(e.target.id))return;
  e.preventDefault();
  if(e.target.id==='workspaceLookup'){D.term=$('workspaceTerm').value.trim();D.center=null;D.offset=0}
  if(e.target.id==='workspaceFilter'){D.q=$('noteQ').value;D.topic=$('workspaceTopic').value}
  if(e.target.id==='workspacePast'){D.hist=$('pastQ').value;D.before=0}
  exclusive(()=>workspaceRender(D.mode));
});
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-tool]');
  if(!b||b.disabled)return;
  const {tool,mode,row,n,i,fmt}=b.dataset;
  if(tool==='abort'){if(!$('workspaceSave').disabled)workspaceEdit.close();return}
  exclusive(async()=>{
    if(tool==='allturns'){
      D.hist=$('turn-search').value.trim().slice(0,120);D.before=0;
      timeline.close();return workspaceRender('mem')
    }
    if(tool==='workspaceRestore'){
      if(question.value.trim())return notify('请先处理输入框里的草稿。');
      const saved=workspaceParked.get(ui.id);
      if(saved&&writeDraft('',saved)){
        workspaceParked.delete(ui.id);workspaceRestore.hidden=true;
        notify('已恢复草稿。请核对文件和条件后再发送。');
      }
      return;
    }
    if(tool==='open')return openMode(mode);
    if(tool==='selectDoc')return selectDoc(+i);
    if(tool==='useChoice')return selectDoc(docIndex(b.dataset.p),b.dataset.cmd);
    if(tool==='moreDocs')return listDocs(true);
    if(tool==='pickRead')return showBook(b.dataset.p);
    if(tool==='chooseStudy')return showBook('');
    if(tool==='pickPair'){window.compare.reset(b.dataset.p);return workspaceRender('compare')}
    if(tool==='resetNotes'){D.q=D.topic='';return workspaceRender('notes')}
    if(tool==='fromNote'){if(reader.open)reader.close();D.q=D.topic='';return workspaceRender('notes')}
    if(tool==='reloadNote'){workspaceEdit.close();return workspaceCollect(+row)}
    if(tool==='addNote'){workspaceEdit.close();return workspaceCollect(+row,null,true)}
    if(tool==='toSession'){
      const sid=ui.sessions[+i]?.id;
      if(sid){session(sid,(await api('sessions/'+sid)).runs); D.hist='';D.before=0;return workspaceRender('mem')}
    }
    if(tool==='moreMem'){D.before=0;D.hist='';return workspaceRender('mem')}
    if(tool==='enableSearch'){
      view();question.focus();return
    }

    if(tool==='home'){view();if(!mobile.matches)question.focus({preventScroll:true});return}
    if(tool==='nickname')return workspaceEditor('设置会话简称','<p>'+esc(b.dataset.p)+'</p><label>简称<input id="workspaceNickname" autocomplete="off" maxlength="12" minlength="2" required placeholder="本会话内使用，2 到 12 个字"></label>','保存',async()=>{
      await api('alias',{sid:ui.id,action:'save',project:b.dataset.p,name:$('workspaceNickname').value.trim()});await workspaceRender('mem')
    });
    if(tool==='forget'){await api('alias',{sid:ui.id,action:'remove',project:b.dataset.p,name:b.dataset.k});return workspaceRender('mem')}
    if(tool==='recent'){const sid=ui.sessions[0].id;session(sid,(await api('sessions/'+sid)).runs);return workspaceRender('mem')}
    if(tool==='collect')return workspaceCollect(+row);
    if(tool==='locate'||tool==='chapter'){
      const r=await workspaceGet('row',{id:row});
      D.section=r.doc.key;D.center=r.id;D.term='';D.offset=0;return workspaceRender('browse')
    }
    if(tool==='whole'||tool==='page'){
      if(tool==='whole')D.term='';D.offset=Number(b.dataset.offset||0);D.center=null;
      return workspaceRender('browse')
    }
    if(tool==='comparethis'){window.compare.reset(D.section);return workspaceRender('compare')}
    if(tool==='fileask')return selectDoc(docIndex(D.section));
    if(tool==='discuss'){
      const r=tool==='discuss'?await workspaceGet('row',{id:row}):null;
      const pref='《'+(r?.doc.key||D.section)+'》'+(r?.article||(r?'关于“'+Array.from(r.text).slice(0,32).join('')+'”，':''));
      view();writeDraft(pref,unprefixedDraft());return
    }
    if(tool==='edit')return workspaceCollect(D.notes[i].row.id,D.notes[i]);
    if(tool==='remove')return workspaceEditor('移除笔记','<p>'+esc(D.notes[i].row.doc.title)+'</p><p>将移除这条摘录及注释，保留原文和会话。</p>','确认移除',async()=>{
      const n=D.notes[i];await api('notes',{action:'remove',id:n.id,expected:n.updated_at});await refreshSummary();if(!D.topics.includes(D.topic))D.topic='';await workspaceRender('notes')
    });
    if(tool==='export'){
      const res=await fetch('/api/export?'+workspaceParams({fmt,q:D.q,topic:D.topic}));
      if(!res.ok)throw Error((await res.json()).error);
      const url=URL.createObjectURL(await res.blob()),a=document.createElement('a');
      a.download='章衡-证据摘录.'+fmt;a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),30000);return
    }
    if(tool==='earlier'){D.before=Number(n);return workspaceRender('mem')}
    if(tool==='workspaceResume'||tool==='past')return workspacePast(Number(n),tool==='workspaceResume');
    if(tool==='rename')return workspaceEditor('重命名会话','<label>标题<input id="chatTitle" maxlength="60" required value="'+esc(ui.sessions.find(s=>s.id===ui.id)?.title)+'"></label>','保存',async()=>{
      ui.sessions=(await api('rename',{sid:ui.id,title:$('chatTitle').value})).sessions;menu();await workspaceRender('mem')
    });
    if(tool==='workspaceClear')return confirmClear()
    if(tool==='workspaceDelete')return workspaceEditor('删除本机会话','<p>将删除本次对话、记忆、摘要与历史索引，无法撤销。独立保存的证据笔记会保留。</p>','确认删除',async()=>{
      const key=ui.id;ui.sessions=(await api('delete',{sid:key})).sessions;session('',[]);drafts.delete(key);
      workspaceBounds.delete(key);workspaceParked.delete(key);D.hist='';D.before=0;
    });
  });
});

function workspaceEvidence(r){
  const c=r.context||{}, g=c.table_focus;
  if(!g && !c.reference_turn && !c.evidence_format)return '';
  const path=({'matrix':'表格行列','extract':'多项原文','legacy':'常规原文','direct':'本地查阅'})[c.evidence_format]||'取证';
  const meta=[path];
  if(c.reference_turn)meta.push('可回指第 '+Number(c.reference_turn)+' 轮提问');
  if(r.model_calls===2)meta.push('已扩大范围复核');
  if(!g||r.status!=='answered')return '<div class="workspaceInspect">'+esc(meta.join(' · '))+'</div>';
  return '<details class="workspaceInspect"><summary>'+esc(meta.join(' · '))+' · 查看行列依据</summary><div>表内行号 '+esc(g.rows.join('、'))+'　列号 '+esc(g.cols.join('、'))+'</div><div>行标题　'+esc(g.labels.join(' / '))+'</div><div>列标题　'+esc(g.headers.join(' / '))+'</div><small>按本次工作表坐标展示。每项数值与引文以回答中的对应项为准。</small></details>';
}

;

// 目录、选文、笔记、会话记忆和初始化
// Selection is a server turn, shared by free text, the catalog and the reader.
// Only the tab's session ID is remembered here, never a title inferred by the client.
function rememberTab(){
  try { if(ui.id) sessionStorage.setItem('zh.active',ui.id); else sessionStorage.removeItem('zh.active'); }catch{}
}
function lastTab(){try{return sessionStorage.getItem('zh.active')}catch{return ''}}
function activeFile(){
  const r=selectedRun() || ui.runs.at(-1),c=r?.context;
  if(c?.origin==='clear')return '';
  const key=c?.scope_decision?.retained_project || (c?.origin!=='none'&&c?.origin!=='clarify'?c?.project:'');
  return key&&docIndex(key)>=0?key:'';
}
async function selectDoc(i,command){
  const doc=ui.docs[i];
  if(!doc)throw Error('未在当前版本中找到这份文件，请从文件库重新选择。');
  const draft=unprefixedDraft();
  if(draft&&ui.docs.some(d=>d.project!==doc.project&&draft.includes(d.project)))
    return notify('草稿中已点名另一份文件。请先核对草稿或新建对话。');
  const text=command || doc.project;
  await ask(false,text);
  question.value=tidyText(draft)===tidyText(text)?'':draft;
  question.dataset.prefix='';
  memory();
  question.focus({preventScroll:true});
}
const tidyText=s=>String(s||'').normalize('NFKC').toLowerCase().replace(/[《》\s]/gu,'').replace(/\.(docx?|pdf)$/u,'');
function searchFiles(query,group=''){
  const parts=query.trim().split(/\s+/u).map(tidyText);
  const exact=tidyText(query);
  const matches=[];
  ui.docs.forEach((d,i)=>{
    if(group&&group!==d.group)return;
    const title=tidyText(titleOf(d));
    const all=title+' '+tidyText([d.project,d.group,d.source,d.id].join('|'));
    if(parts.every(t=>all.includes(t)))matches.push({i,score:!exact?0:title===exact?3:title.startsWith(exact)?2:title.includes(exact)?1:0});
  });
  return matches.sort((a,b)=>b.score-a.score).map(x=>x.i);
}
function quickLinks() {
  const sample = ui.docs.slice(0, 3);
  $('quickStart').innerHTML = '<small>试着打开</small>' + sample.map((doc, i) =>
    workspaceCtl(esc(titleOf(doc)), 'selectDoc', 'i', i)).join('');
  $('quickStart').hidden = ui.library || !!ui.runs.length || !sample.length;
}
function listDocs(more=false){
  const results=searchFiles($('search').value,$('groups').value);
  D.shown=more===true?(D.shown||0)+36:36;
  $('resultCount').textContent=`共 ${count(results.length)} 份文件 · 点标题选定并查看目录`;
  $('list').innerHTML=results.slice(0,D.shown).map(i=>{
    const d=ui.docs[i];
    const meta=[d.group,d.id, count(d.count)+' 个片段'].filter(Boolean).join(' · ');
    return `<div class="doc-row">
      <button class="filename" data-tool="selectDoc" data-i="${i}" title="选择并查看目录">${icon('file')}<span><b>${esc(titleOf(d))}</b><small>${esc(meta)}</small></span></button>
      ${workspaceCtl(icon('book')+'研读','pickRead','p',d.project)}
      ${workspaceCtl('选定'+icon('right'),'selectDoc','i',i,'insert')}</div>`;
  }).join('')+(D.shown<results.length?workspaceCtl('加载更多文件','moreDocs','','','workspaceMore'):'')||'<p class="empty">没有匹配的文件。试试缩短名称，或切换到全部分组。</p>';
}
function overviewCard(card){
  const {doc,excerpt,outline,total}=card;
  const i=docIndex(doc.key),meta=[card.sections?card.sections+' 个章节':'',card.articles?'识别到 '+card.articles+' 条':'',count(doc.count)+' 个片段'].filter(Boolean).join(' · ');
  const gaps=card.gaps||[];
  const gapInfo=gaps.length?'<p class="workspaceGap">收录目录的条号不连续（'+gaps.map(([a,b])=>'第'+Number(a)+'条后为第'+Number(b)+'条').join('、')+'），请核对原件。</p>':'';
  const link=x=>workspaceCtl(esc(x.title)+icon('right'),'chapter','row',x.id,'depth'+Math.min(4,Number(x.level)||1));
  const visible=outline.length<=6?outline.length:4,rest=outline.slice(visible);
  return `<section class="overview">
    <div class="bookName">${icon('book')}<div><h3>${esc(doc.title)}</h3><small>${esc(meta)}</small></div></div>
    ${excerpt?`<div class="workspaceLead"><span>原文摘录</span> ${esc(excerpt.text)} ${reference(1)} ${saveLink(excerpt.id)}</div>`:''}
    ${gapInfo}
    <div class="tocTitle">${card.outlineType==='rows'?'表格行预览':card.outlineType==='preview'?'正文导航':'目录'}<small>${count(total)} 项</small></div>
    <div class="workspaceJump">${outline.slice(0,visible).map(link).join('')}</div>
    ${rest.length?`<details><summary>展开其余 ${rest.length} 项${icon('down')}</summary><div class="workspaceJump">${rest.map(link).join('')}</div></details>`:''}
    <div class="workspaceRow">${workspaceCtl(icon('book')+(total>outline.length?'查看完整目录':'研读全文'),'pickRead','p',doc.key)}
       ${workspaceCtl(icon('split')+'加入对照','pickPair','p',doc.key)}
       <small>直接在下方追问，无需重复文件名</small></div></section>`;
}
function turn(r,i){
  const refs=citations(r), c=r.context||{}, card=r.status==='answered'&&c.overview;
  const reset=c.origin==='clear', num=Number(c.turn)||i+1;
  const choices=(c.document_choices||[]).map((d,j)=>`<button type="button" data-tool="useChoice" data-p="${esc(d.key)}" data-cmd="${esc(d.command)}">${j+1}. ${esc(d.title)}<small>${esc(d.code)}</small>${icon('right')}</button>`).join('');
  const group=!card&&refs.size&&sourceGroups(r,refs);
  const details=Array.from(refs,([n,v])=>`<div class="refLine">
      <button data-act="evidence" data-n="${n}"><b>[${n}]</b> ${esc([v.project||v.source,v.locator].filter(Boolean).join(' · '))}</button>
      ${saveLink(v.id)}</div>`).join('');
  const debug=c.recall;
  const related=(c.related_articles||[]).map(item=>workspaceCtl(icon('book')+'核对'+esc(item.article),'chapter','row',item.id)).join('');
  const priorTitle=r.status==='clarify'&&!c.document_choices&&!reset?ui.docs.findIndex(d=>d.project===r.question.trim()):-1;
  const recovery=priorTitle>=0?workspaceCtl(icon('book')+'打开文件和目录','selectDoc','i',priorTitle):
    ['abstained','invalid'].includes(r.status)&&docIndex(c.project)>=0?workspaceCtl(icon('search')+'在这份文件中查原文','pickRead','p',c.project):'';
  const info=debug?`<p>${debug.ref?'定位到第 '+Number(debug.ref)+' 轮 · ':''}${debug.reset?'已重置条件 · ':''}主题提示 ${Number(debug.historyChars)||0} / ${Number(debug.budget)||0} 字</p>`:'';
  const fallback=!card&&!group&&refs.size?`<div class="workspaceRow directSave">${Array.from(refs,([n,v])=>saveLink(v.id,refs.size>1?' ['+n+']':'')).join('')}</div>`:'';
  return `<article data-index="${i}" data-turn="${num}" tabindex="-1">
    ${reset?'<div class="reset">已清除上下文，之前的记录仅供查看</div>':''}
    <div class="q">${esc(card&&/^打开文件编号/.test(r.question)?card.doc.title:r.question)}</div>
    <div class="byline"><img src="/mark.svg" width="25" height="25" alt=""><strong>章衡</strong>
      <span>第 ${num} 轮</span><span class="${reset||r.status==='answered'?'ok':'warn'}">${card?'已选定文件':reset?'已清除':esc(labels[r.status]||r.status)}</span>
      <small class="end">${elapsed(r.elapsed_ms)}</small></div>
    ${card?overviewCard(card):`<div class="answer">${sourceView(r,refs)}</div>${choices?'<div class="document_choices">'+choices+'</div>':''}${fallback}`}
    ${r.status==='invalid'&&recovery?'<small>可以先查原文，或直接输入条号继续核对。</small>':''}
    ${related||recovery?'<div class="workspaceRow directSave">'+related+recovery+'</div>':''}
    <div class="workspaceBottom">
      ${refs.size&&!card?`<details class="sources"><summary>${icon('book')}原文依据 · ${refs.size}${icon('down')}</summary>${details}</details>`:''}
      <details class="workspaceProcess"><summary>${icon('trace')}处理详情${icon('down')}</summary><div class="workspaceInside">
        ${context(c)}${workspaceQuestions(c)}${workspaceEvidence(r)}${info}${trace(r)}
      </div></details>
      <button data-act="copy" class="end" aria-label="复制回答" title="复制回答">${icon('copy')}</button>
    </div></article>`;
}
function activeStudy(key){
  D.section=key;D.term='';D.center=null;D.offset=0;
}
function showBook(key){activeStudy(key);return workspaceRender('browse')}
function bookHits(term){
  const hits=searchFiles(term);
  return hits.slice(0,24).map(i=>workspaceCtl(icon('file')+esc(titleOf(ui.docs[i]))+'<small>'+esc(ui.docs[i].id)+'</small>'+icon('right'),'pickRead','p',ui.docs[i].project)).join('')||'<p class="empty">没有匹配文件，试试标题中的几个字。</p>';
}
function bookChooser(){
  return `<section class="workspaceBox bookPick"><h3>先选一份文件</h3><label>查找文件<input id="chooseDocTerm" type="search" placeholder="输入标题关键词或编号" maxlength="120"></label><div id="bookHits">${bookHits('')}</div></section>`;
}
function studyOutline(items){
  const link=(o,chap=false)=>{
    const label=o.title.length>32?o.title.slice(0,31)+'…':o.title;
    return workspaceCtl(esc(chap?'定位本章':label),'chapter','row',o.id,'depth'+Math.min(o.level,4)+(o.id===D.center?' chosen':''));
  };
  const sections=[],pre=[];
  for(const item of items){
    if(/^第\s*[一二三四五六七八九十百千万零〇两0-9０-９]+\s*(?:编|章|部分|篇)/u.test(item.title))
      sections.push({item,children:[]});
    else if(sections.length)sections.at(-1).children.push(item);
    else pre.push(item);
  }
  if(sections.length<2)return items.map(o=>link(o)).join('');
  return pre.map(o=>link(o)).join('')+sections.map(({item,children},i)=>{
    const open=D.center===item.id||children.some(x=>x.id===D.center)||(D.center==null&&!D.term&&i===0);
    if(!children.length)return link(item);
    return '<details '+(open?'open':'')+'><summary>'+esc(item.title)+icon('down')+'</summary>'+link(item,true)+children.map(o=>link(o)).join('')+'</details>';
  }).join('');
}
async function workspaceBrowse(){
  if(!D.section)return bookChooser();
  const res=await workspaceGet('browse',{key:D.section,q:D.term,offset:D.offset,center:D.center});
  const menu=studyOutline(res.outline);
  const pages=workspacePager(res);
  return `<div class="workspaceBox studyHead"><div class="workspaceRow"><h3>${esc(res.doc.title)}</h3>${workspaceCtl(icon('swap')+'换文件','chooseStudy')}</div>
      <form id="workspaceLookup" class="workspaceSearch">${workspaceText('workspaceTerm','正文或条号',D.term,'输入第 19 条或关键词')}<button class="solid">检索原文</button>${D.term||D.center!==null?workspaceCtl('返回全文','whole'):''}</form>
      <div class="workspaceRow workspaceFoot"><span>${count(res.doc.count)} 个片段</span>${workspaceCtl(icon('split')+'加入对照','comparethis')}${workspaceCtl(icon('chat')+'选定并提问','fileask')}</div></div>
    <div class="workspaceReader"><aside class="workspaceToc"><b>目录 · ${res.outline.length}</b>${menu||'<p>未识别到目录，可直接检索正文。</p>'}</aside><div class="workspaceBody">
    ${pages}${res.rows.map(r=>workspaceExcerpt(r,null,D.term)).join('')||'<p class="workspaceBlank">正文中没有匹配结果。试试缩短关键词或返回全文。</p>'}${res.rows.length>3?pages:''}</div></div>`;
}
function saveLink(id,suffix=''){
  if(!Number.isSafeInteger(id))return '';
  return `<button type="button" class="noteSave" data-tool="collect" data-row="${id}" data-suffix="${esc(suffix)}">${saveText(id,suffix)}</button>`;
}
function saveText(id,suffix){
  const saved=D.saved?.has(id);
  return icon(saved?'tick':'bookmark')+(saved?'已存笔记':'存到笔记')+esc(suffix||'');
}
function syncSaves(){
  for(const btn of document.querySelectorAll('.noteSave')){
    const id=Number(btn.dataset.row), saved=!!D.saved?.has(id);
    if(btn.dataset.done===String(saved))continue;
    btn.dataset.done=String(saved);
    btn.innerHTML=saveText(id,btn.dataset.suffix);
    btn.title=saved?'编辑这条笔记':'摘录本段原文，添加主题和注释';
  }
}
function applySummary(data){
  D.topics=data.topics;D.saved=new Map(data.rows.map(n=>[n.row_id,n]));
  $('noteCount').textContent=count(data.total);
  $('quickNote').textContent=data.total?'已收藏 '+count(data.total)+' 条原文':'收藏引文，导出 Word';
  syncSaves();
}
async function refreshSummary(){applySummary(await api('note-summary'))}
async function workspaceCollect(id,existing=null,another=false){
  if(!existing){
    await refreshSummary();
    if(D.saved.has(id)&&!another){
      const records=(await workspaceGet('notes',{q:id})).items.filter(x=>x.row_id===id);
      existing=records[0];
    }
  }
  const r=existing?.row||await workspaceGet('row',{id});
  const value=existing?.topic??'';
  workspaceEditor(existing?'编辑证据笔记':'存到证据笔记',`<small>${esc(r.doc.title)} · ${esc(r.locator)}</small>
    <blockquote>${esc(r.text)}</blockquote>
    <label>主题（可选）<input id="nt" maxlength="80" list="workspaceTopics" value="${esc(value)}" placeholder="选择已有主题或新建"></label>
    <datalist id="workspaceTopics">${(D.topics||[]).map(t=>'<option>'+esc(t)+'</option>').join('')}</datalist>
    <label>我的注释（可选）<textarea id="nn" rows="3" maxlength="4000" placeholder="写下疑问或核对结论，仅保存在本机">${esc(existing?.note||'')}</textarea></label>
    ${existing?workspaceCtl('另存到其他主题','addNote','row',r.id):''}`,'保存笔记',async()=>{
    const v={topic:$('nt').value,note:$('nn').value};
    await api('notes',existing?{action:'edit',id:existing.id,expected:existing.updated_at,...v}:{action:'add',row:r.id,...v});
    await refreshSummary();
    if(D.mode==='notes'){if(!D.topics.includes(D.topic))D.topic='';await workspaceRender('notes')}
    notify('已保存到证据笔记');
    $('toast').append(Object.assign(document.createElement('button'),{textContent:'查看笔记'}));
    $('toast').lastChild.dataset.tool='fromNote';
  });
}
function confirmClear(){
  const mem=D.mode==='mem';
  workspaceEditor('清除当前上下文？','<p>后续提问将不再沿用此前的文件、条件和简称。会话记录和证据笔记仍可查看。</p>','确认清除',async()=>{
    await exclusive(async()=>{await ask(true);if(mem)await workspaceRender('mem')});
  });
}
async function workspaceNotes(){
  const [data]=await Promise.all([workspaceGet('notes',{q:D.q,topic:D.topic}),refreshSummary()]);
  D.notes=data.items;
  const filter=`<form id="workspaceFilter" class="workspaceSearch">${workspaceText('noteQ','搜索笔记',D.q,'文件、原文或注释')}
     <label>主题<select id="workspaceTopic"><option value="">全部主题</option>${data.topics.map(x=>`<option ${x===D.topic?'selected':''}>${esc(x)}</option>`).join('')}</select></label>
     <button class="solid">筛选</button>${D.q||D.topic?workspaceCtl('重置','resetNotes'):''}</form>`;
  if(!data.total)return `<section class="workspaceBlank emptyPane">${icon('bookmark')}<h3>把有用的原文存到这里</h3><p>在回答、研读或对照里，点引文旁的「存到笔记」。你可以按主题收藏，加上自己的注释，再导出 Word。</p><div class="workspaceRow">${workspaceCtl('去研读原文','open','mode','browse','solid')}${workspaceCtl(ui.id?'返回对话':'开始提问','home')}</div></section>`;
  return `<section class="workspaceBox notesTop">${filter}<div class="workspaceRow workspaceFoot"><span>显示 ${count(data.count)} / ${count(data.total)} 条 · 仅导出筛选结果</span>
    ${data.count?workspaceCtl('导出 HTML','export','fmt','html')+workspaceCtl('导出 Word','export','fmt','docx','solid'):''}</div></section>
    ${D.notes.map((n,i)=>`<section class="workspaceBox workspaceRecord"><div class="workspaceRow"><b class="workspaceTag">${esc(n.topic||'未分组')}</b><small>${esc(n.row.locator)}${n.stale?' · 已失效':''}</small>
     ${workspaceCtl('编辑笔记','edit','i',i,'end')}</div><h3>${esc(n.row.doc.title)}</h3>
     <blockquote>${esc(n.row.text)}</blockquote>${n.note?'<p>'+esc(n.note)+'</p>':''}
     <div class="workspaceRow">${n.stale?'':workspaceCtl(icon('book')+'查看原文','locate','row',n.row.id)+workspaceCtl(icon('chat')+'追问','discuss','row',n.row.id)}${workspaceCtl('移除','remove','i',i,'end workspaceDanger')}</div></section>`).join('')||'<p class="workspaceBlank">没有匹配的笔记。重置筛选即可查看全部笔记。</p>'}`;
}

'use strict';
function memoryFile(c,x,active=false){
  const aliases=x.aliases.filter(a=>a.project===c.project);
  const tags=[...new Set([c.article,...(c.slots?.actor||[]),...(c.slots?.conditions||[])].filter(Boolean))];
  const about=c.origin==='overview'?'已打开目录，还没有指定问题':c.focus||'仅沿用这份文件';
  return `<section class="memFile ${active?'isCurrent':''}">
    <div class="workspaceRow"><b class="workspaceTag">${active?'当前文件':'第 '+c.turn+' 轮'}</b>${active?'<small>第 '+c.turn+' 轮</small>':''}
      ${aliases.map(a=>`<button type="button" data-tool="forget" data-p="${esc(a.project)}" data-k="${esc(a.name)}" title="解除简称">${esc(a.name)} ${icon('close')}</button>`).join('')}</div>
    <h3>${esc(c.project)}</h3><p>${esc(about)}</p>
    ${tags.length?`<div class="workspaceTags">${tags.map(v=>'<span>'+esc(v)+'</span>').join('')}</div>`:''}
    ${c.question_facets?.length>1?`<details><summary>已记录的 ${c.question_facets.length} 个问点 ${icon('down')}</summary><ol>${c.question_facets.map(a=>'<li>'+esc(a)+'</li>').join('')}</ol></details>`:''}
    <div class="workspaceRow">${active?workspaceCtl(icon('chat')+'继续提问','home','','','solid'):workspaceCtl('回到这一轮','workspaceResume','n',c.turn)}
      ${workspaceCtl('看原文','pickRead','p',c.project)}${workspaceCtl('设置简称','nickname','p',c.project)}</div>
  </section>`;
}
function memoryStatus(x){
  const doc=x.scopeOnly||'';
  const state=x.pending_scope?.count?'有 '+x.pending_scope.count+' 份候选文件，请补充标题或来源。':doc?'仅沿用《'+doc+'》的范围，上一轮的答案和条件不会带入。':x.floor===x.turns?'已清除此前的文件和条件。':'上一轮未确认唯一文件。';
  return `<section class="memFile"><b class="workspaceTag">${doc?'限定文件范围':'等待选定文件'}</b><p>${esc(state)}</p>
    <div class="workspaceRow">${workspaceCtl('返回对话','home','','','solid')}<button data-act="docs">选择文件</button></div></section>`;
}
async function workspaceMemo(){
  if(!ui.id)return `<section class="workspaceBlank emptyPane">${icon('memory')}<h3>先打开一段对话</h3><p>每段对话分别记录文件和追问，你可以从某一轮继续。</p>
    <div class="workspaceRow">${workspaceCtl('开始对话','home','','','solid')}<button data-act="docs">选择文件</button></div></section>
    ${ui.sessions.length?'<h3>已有会话</h3>':''}${ui.sessions.map((item,i)=>workspaceCtl(icon('chat')+esc(item.title)+icon('right'),'toSession','i',i,'sessionPick')).join('')}`;
  const x=await workspaceGet('memory',{sid:ui.id,q:D.hist,before:D.before}),l=x.limits;
  if(x.turns!==ui.runs.at(-1)?.context?.turn){
    const page=await api('sessions/'+ui.id);
    if(!page.runs.length){session('',[]);return workspaceMemo()}
    session(ui.id,page.runs);
    return workspaceMemo();
  }
  workspaceUpdateBounds(ui.id,x.floor,x.turns);
  const current=!x.blocked&&x.files.find(f=>f.project===activeFile());
  if(x.blocked&&!x.scopeOnly)x.scopeOnly=ui.runs.at(-1)?.context?.scope_decision?.retained_project;
  const others=x.files.filter(f=>f!==current);
  const moreAliases=x.aliases.filter(a=>!x.files.some(c=>c.project===a.project));
  const history=x.items.map(i=>`<div class="workspaceEvent">
    <button type="button" data-tool="past" data-n="${i.turn}" title="查看第 ${i.turn} 轮"><small>第 ${i.turn} 轮${i.project&&i.project!==i.question?' · '+esc(i.project):''}</small><span>${esc(i.question)}</span></button>
    ${i.eligible?workspaceCtl('追问','workspaceResume','n',i.turn):'<small>仅查看</small>'}</div>`).join('');
  return `<div class="memoTop workspaceRow"><b>${esc(ui.sessions.find(item=>item.id===ui.id)?.title||'当前会话')}</b>
    <small>共 ${count(x.turns)} 轮</small>${workspaceCtl('重命名','rename','','','end')}</div>
    <div class="memoBody">
      <div class="memoAside">
        ${current?memoryFile(current,x,true):memoryStatus(x)}
        ${others.length?`<details class="workspaceBox memOthers"><summary>此前的文件 · ${others.length} ${icon('down')}</summary>${others.map(c=>memoryFile(c,x)).join('')}</details>`:''}
        <details class="workspaceBox memTech"><summary>记忆如何使用 ${icon('down')}</summary>
          <p>回答时会重新找原文。一般追问最多使用 ${l.focus} 字的主题线索，整组追问或重答最多 ${l.hint} 字。已核实的最近 ${l.recent} 轮和 ${l.files} 份文件优先读取，较早的内容按需查找。</p>
          <p>本轮范围依据 · ${esc(x.scope_basis)}。候选文件最多保留 ${l.pending} 轮，换标题或清空后停止沿用。</p>
          ${moreAliases.map(a=>`<button data-tool="forget" data-p="${esc(a.project)}" data-k="${esc(a.name)}">解除 ${esc(a.name)} · ${esc(a.project)}</button>`).join('')}
          ${x.blocks.map(b=>`<details><summary>第 ${b.start} 至 ${b.end} 轮摘要 ${icon('down')}</summary>${b.items.map(c=>workspaceCtl('第 '+c.turn+' 轮　'+esc(c.project)+' · '+esc(c.topic),'past','n',c.turn)).join('')}</details>`).join('')}
        </details>
        <details class="workspaceBox workspaceManage"><summary>清除记忆或删除会话 ${icon('down')}</summary>
          <p>清除后仍可查看历史记录，删除会话后无法恢复。证据笔记独立保留。</p>
          <div class="workspaceRow">${workspaceCtl('清除上下文','workspaceClear')}${workspaceCtl('删除会话','workspaceDelete','','','workspaceDanger')}</div></details>
      </div>
      <section class="workspaceBox workspaceHistory"><h3>从哪一轮继续？</h3><small>点问题查看原回答，点「追问」带入当时的文件和话题。</small>
        ${x.floor?'<p class="workspaceHint">第 '+x.floor+' 轮已清空，更早的记录仅供查看。</p>':''}
        <form id="workspacePast" class="workspaceSearch">${workspaceText('pastQ','查找历史',D.hist,'输入问题关键词或文件名')}<button class="solid">搜索</button></form>
        ${history||'<p class="empty">没有匹配的历史记录。</p>'}
        <div class="workspaceRow">${D.hist||D.before?workspaceCtl('回最新','moreMem'):''}${x.items.length===40?workspaceCtl('更早记录','earlier','n',x.items.at(-1).turn):''}</div>
      </section>
    </div>`;
}
async function openMode(mode){
  const key=activeFile();
  if(mode==='mem'){D.hist='';D.before=0}
  if(mode==='browse'&&(D.studySid!==ui.id||key&&D.section!==key||D.mode==='browse')){
    activeStudy(key);D.studySid=ui.id;
  }
  if(mode==='compare'&&(D.pairSid!==ui.id||D.pairSource!==key)){
    window.compare.reset(key);D.pairSid=ui.id;D.pairSource=key;
  }
  if(mode==='notes'){D.topic='';D.q=''}
  return workspaceRender(mode);
}
async function workspaceRender(mode){
  if(!ui.ready)return;
  toggleNav(false);
  const name={browse:'原文研读',mem:'会话记忆',compare:'条款对照',notes:'证据笔记'}[mode];
  const prev=D.mode;D.mode=mode;
  let content;
  try{content=await ({browse:workspaceBrowse,compare:window.compare,notes:workspaceNotes,mem:workspaceMemo}[mode])()}
  catch(e){D.mode=prev;throw e}
  D.mode=mode;
  if(mode==='browse')D.studySid=ui.id;
  if(mode==='compare'){D.pairSid=ui.id;D.pairSource=activeFile()}
  panel.dataset.mode=mode;
  panel.innerHTML=`<div class="workspacePaper"><div class="workspaceRow workspaceHeading"><h2>${name}</h2>${workspaceCtl(icon('left')+'返回问答','home','','','end')}</div>${content}</div>`;
  $('content').hidden=true;panel.hidden=false;$('view-name').textContent='研究工具';
  $('sidebar').querySelectorAll('[aria-current]').forEach(b=>b.removeAttribute('aria-current'));
  document.querySelector('nav [data-mode="'+mode+'"]').setAttribute('aria-current','true');
  document.title=name+' · 章衡';
  panel.scrollTop=0;syncSaves();
  if(mode==='browse'&&D.center!==null){
    const toc=panel.querySelector('.workspaceToc'),item=toc?.querySelector('.chosen');
    if(item)toc.scrollTop+=item.getBoundingClientRect().top-toc.getBoundingClientRect().top-48;
    panel.querySelector('.workspaceCenter')?.scrollIntoView({block:'center'});
  }
}
panel.addEventListener('input',e=>{
  if(e.target.id==='chooseDocTerm')$('bookHits').innerHTML=bookHits(e.target.value);
});
panel.addEventListener('change',e=>{
  if(e.target.id==='workspaceTopic')$('workspaceFilter').requestSubmit();
});
workspaceEdit.addEventListener('cancel',e=>{
  if($('workspaceSave').disabled)e.preventDefault();
  else if([...workspaceEdit.querySelectorAll('input,textarea')].some(x=>x.value!==x.defaultValue)){
    e.preventDefault();$('editWarning').textContent='还没保存。点击「取消」可放弃修改。';
  }
});
document.addEventListener('DOMContentLoaded',()=>exclusive(load));

;

// 条款对照与差异高亮
/* Side-by-side passages. No pair is fabricated to fill an empty column. */
;(() => {
  const slot = i => i ? 'second' : 'first';
  const key = i => D[slot(i)] || '';
  const files = () => [key(0), key(1)];
  const file = i => ui.docs.find(d => d.project === key(i));
  const letter = i => i ? 'B' : 'A';
  const norm = s => String(s || '').normalize('NFKC').toLowerCase().replace(/[《》\s]/gu,'');
  const short = (s,n=70) => {
    const xs = Array.from(String(s));
    return xs.length > n ? xs.slice(0,n).join('')+'…' : s;
  };
  const empty = () => ({q:'',offset:0,row:null,filename:''});
  let sides=[empty(),empty()], manual=false, offset=0, known=['',''];
  function reset(first='') {
    D.first=first; D.second=D.cmp=''; known=files();
    manual=false; offset=0; sides=[empty(),empty()];
  }
  function select(i,project){
    if(key(i)===project)return;
    D[slot(i)]=project;
    sides[i]=empty();
    D.cmp=''; offset=0;
    if(!manual && project && key(1-i)===project){
      D[slot(1-i)]=''; sides[1-i]=empty();
    }
    known=files();
  }
  const cmd=(label,action,i=0,k='',css='') =>
    '<button type="button" class="'+css+'" data-cp="'+action+'" data-side="'+i+'" data-val="'+esc(k)+'">'+label+'</button>';
  const glyph=i=>'<span class="cp-tag cp-'+i+'">'+letter(i)+'</span>';
  const iconPath = path => '<svg viewBox="0 0 24 24" aria-hidden="true" stroke="currentColor" stroke-width="1.75" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="'+path+'"/></svg>';
  const searchIcon = iconPath('M17.5 17.5 22 22 M19 11a8 8 0 1 1-16 0 8 8 0 0 1 16 0');
  const swapIcon = iconPath('M3 7h17l-4-4 M21 17H4l4 4');
  const penIcon = iconPath('M4 20l1-5L17 3l4 4L9 19z M14 6l4 4');
  const compareIcon = iconPath('M12 3v18 M3 6h6v12H3z M15 6h6v12h-6z');
  const terms = s => s.trim().split(/\s+/).map(norm);
  // Similar titles only suggest choices. Never infer a version or auto-run a pair.
  const grams = title => {
    const s=norm(title).replace(/[^\p{L}\p{N}]/gu,'');
    return new Set(Array.from({length:Math.max(0,s.length-1)},(_,i)=>s.slice(i,i+2)));
  };
  function similar(doc, other) {
    if (!other) return 0;
    const a=grams(titleOf(doc)), b=grams(titleOf(other));
    let same=0;
    for(const g of a) if(b.has(g)) same++;
    return same>=2 ? 2*same/(a.size+b.size) : 0;
  }
  // Before either selection, avoid two identical lists. Offer actual title pairs
  // from this catalog so a first-time visitor can open a comparison in one step.
  function suggestions(){
    const output=[],used=new Set();
    const all=ui.docs.map(d=>grams(titleOf(d)));
    for(let i=0;i<all.length && output.length<3;i++){
      if(used.has(i))continue;
      let best=-1,score=.48;
      for(let j=i+1;j<all.length;j++){
        if(used.has(j))continue;
        let shared=0;
        for(const g of all[i])if(all[j].has(g))shared++;
        const s=2*shared/(all[i].size+all[j].size||1);
        if(shared>=4&&s>score){best=j;score=s}
      }
      if(best===-1)continue;
      used.add(i);used.add(best);
      const label=n=>'<span>'+esc(short(titleOf(ui.docs[n]),32))+'</span>';
      output.push(cmd(label(i)+label(best),'example',i,best,'cp-option cp-example'));
    }
    return output.length?'<div class="cp-sub">同类文件 · 一键对照两份</div>'+output.join(''):'';
  }
  function options(i,q=''){
    const parts=terms(q), other=file(1-i), ranked=[];
    if(!manual && i===0 && !q.trim() && !other){
      const examples=suggestions();
      if(examples)return examples;
    }
    ui.docs.forEach((d,n)=>{
      if(!manual && d.project===other?.project)return;
      const title=titleOf(d);
      if(!parts.every(k=>norm([title,d.project,d.id].join(' ')).includes(k)))return;
      const score=q.trim() ? Number(norm(q)===norm(title)||norm(q)===norm(d.id)) : similar(d,other);
      ranked.push({n,d,score});
    });
    ranked.sort((a,b)=>b.score-a.score||a.n-b.n);
    const suggested=!q.trim()&&other&&ranked.some(r=>r.score>=.23);
    const show=suggested?ranked.filter(x=>x.score>=.23).slice(0,5):ranked.slice(0,q.trim()?24:5);
    const label=q.trim()?'找到 '+ranked.length+' 份'+(ranked.length>24?'，显示前 24 份，请缩小范围':''):
      suggested?'与文件 '+letter(1-i)+' 标题相似':'可选文件';
    return '<div class="cp-sub">'+label+'</div>'+show.map(({n,d})=>cmd(
      '<span>'+esc(titleOf(d))+'</span><small>'+esc(d.id)+'</small>','file',i,n,'cp-option')).join('')+
      (show.length?'':'<p class="cp-muted">未找到文件，试试更短的标题关键词。</p>');
  }
  function picker(i){
    const doc=file(i);
    const head=glyph(i)+'<b>文件 '+letter(i)+'</b>';
    if(doc) return '<div class="cp-pick"><div class="cp-row">'+head+
      cmd('更换','replace',i,'','cp-quiet cp-end')+'</div><strong>'+esc(titleOf(doc))+
      '</strong><small>'+esc(doc.id)+'　·　'+count(doc.count)+' 个片段</small></div>';
    return '<div class="cp-pick"><div class="cp-row">'+head+'</div>'+
      '<label class="cp-search">'+searchIcon+'<input type="search" autocomplete="off" aria-label="查找文件 '+letter(i)+'" placeholder="搜索文件名或编号" maxlength="140" data-file="'+i+'" value="'+esc(sides[i].filename)+'"></label>'+
      '<div id="cp-options-'+i+'" class="cp-options" aria-live="polite">'+options(i,sides[i].filename)+'</div></div>';
  }
  function start(){
    const full=!!(file(0)&&file(1));
    return '<div class="cp-row cp-top"><div class="cp-tabs" role="group" aria-label="对照方式">'+
      [compareIcon+'自动匹配',penIcon+'手选条文'].map((t,n)=>
        '<button type="button" data-cp="mode" data-side="'+n+'" aria-pressed="'+(manual===!!n)+'">'+t+'</button>').join('')+
      '</div>'+(full?cmd(swapIcon+'交换两侧','swap',0,'','cp-end cp-quiet'):'')+
      (file(0)||file(1)?cmd('重选文件','reset',0,'','cp-quiet'):'')+'</div>'+
      (!full?'<p class="cp-tip">'+(manual?'选好文件后，两侧可分别搜索条号或原文。同一份文件也能对照不同条款。':
        '选择两份文件，自动查找措辞相近的段落并标出差异。')+'</p>':'')+
      '<div class="cp-grid cp-select">'+picker(0)+picker(1)+'</div>';
  }
  function autoSearch(){
    return '<div class="cp-row cp-filter"><label class="cp-search">'+searchIcon+
      '<input id="cp-topic" type="search" maxlength="150" placeholder="共同关键词或条号，可留空" autocomplete="off" aria-label="共同关键词或条号" value="'+esc(D.cmp)+'"></label>'+
      cmd('对照条款','search',0,'','solid')+(D.cmp?cmd('查看全部','all'):'')+'</div>';
  }
  async function choose(i){
    const s=sides[i], cap='文件 '+letter(i);
    if(s.row)return '<div class="cp-pick"><div class="cp-row">'+glyph(i)+'<b>已选原文</b>'+
      cmd('重选条文','unpick',i,'','cp-end')+'</div><p>'+esc(short(s.row.text,140))+'</p></div>';
    const data=await workspaceGet('browse',{key:key(i),q:s.q,offset:s.offset});
    s.hits=data.rows;
    const to=s.offset+data.rows.length;
    return '<div class="cp-pick"><div class="cp-row">'+glyph(i)+'<b>选择条文</b></div>'+
      '<div class="cp-row cp-filter"><label class="cp-search">'+searchIcon+
      '<input type="search" maxlength="150" autocomplete="off" placeholder="条号或原文关键词" aria-label="'+cap+' 条号或原文关键词" data-find="'+i+'" value="'+esc(s.q)+'"></label>'+
      cmd('查找','find',i)+'</div><div class="cp-row cp-muted">'+
      (data.total?(s.offset+1)+'–'+to+' / '+data.total:'无匹配，试试缩短关键词')+
      (s.offset?cmd('上一页','list',i,Math.max(0,s.offset-data.limit),'cp-quiet'):'')+
      (to<data.total?cmd('下一页','list',i,to,'cp-quiet'):'')+'</div>'+
      '<div class="cp-options cp-hits">'+data.rows.map((r,k)=>cmd(
        '<small>'+esc([r.locator||'片段 '+r.position,r.path].filter(Boolean).join(' · '))+'</small><span>'+esc(short(r.text,120))+'</span>',
        'pick',i,k,'cp-option')).join('')+'</div></div>';
  }
  function piece(i,row,spans) {
    return '<div class="cp-side cp-'+i+'"><div class="cp-row">'+glyph(i)+
      '<span title="'+esc(row.doc.title)+'">'+esc(short(row.doc.title,40))+'</span></div>'+
      (row.lead?'<details class="cp-parent"><summary>查看'+esc(row.article)+'开头</summary><p>'+esc(row.lead.text)+'</p></details>':'')+
      workspaceExcerpt(row,spans)+'</div>';
  }
  function pair(item,k){
    const changed=item.status!=='same';
    const label=manual?'手选原文':'第 '+(offset+k+1)+' 组';
    const clipped=[item.left,item.right].map(r=>r.article||r.locator||'片段 '+r.position).join(' ⇄ ');
    const hint=esc(short(item.left.text,44));
    return '<details class="cp-pair"'+(k===0?' open':'')+'><summary class="cp-row cp-banner"><b>'+label+'</b>'+
      '<span>'+esc(clipped)+'</span><span>'+(changed?'文字有差异':'文字相同')+'</span>'+
      '<small class="cp-end">字面相似 '+Math.round(100*item.similarity)+'%</small>'+
      iconPath('M6 9l6 6 6-6')+'<span class="cp-preview">'+hint+'</span></summary><div class="cp-grid">'+
      piece(0,item.left,item.left_spans)+piece(1,item.right,item.right_spans)+'</div></details>';
  }
  function residual(r,i){
    const side=i?'right':'left',rows=r['unmatched_'+side],n=r[side+'_candidates']-r.total;
    if(!rows.length)return '';
    return '<details class="cp-extra"><summary>文件 '+letter(i)+' · '+n+' 个未匹配片段'+
      (n>rows.length?'（预览前 '+rows.length+' 个）':'')+'</summary>'+
      rows.map(row=>workspaceExcerpt(row,[])).join('')+cmd('手选其他条文','mode',1)+'</details>';
  }
  function results(r){
    const countText=r.total?'共 '+r.total+' 组　·　'+(r.total-r.same_count)+' 组有差异　·　'+r.same_count+' 组相同':'';
    const zero=!r.left_hits&&!r.right_hits?'两份文件都未命中关键词':!r.left_hits||!r.right_hits?
      '文件 '+(r.left_hits?'B':'A')+' 未命中关键词':'未找到足够相似的段落';
    const more=offset+r.pairs.length;
    const pager=r.total>r.limit?'<div class="cp-row cp-pages">'+
      (offset?cmd('上一页','page',0,Math.max(0,offset-r.limit)):'')+
      (offset+1)+'–'+more+' / '+r.total+(more<r.total?cmd('下一页','page',0,more):'')+'</div>':'';
    const legend='<p class="cp-tip">'+
      (!manual&&similar(file(0),file(1))<.23?'两份标题相似度较低，请先核对适用对象。':'')+
      '高亮显示两侧不同文字。对照仅供核读，不代表条款增删或效力变化。'+
      (r.sampled?'长文按间隔抽样，每侧最多 800 个候选。请用关键词缩小范围。':'')+'</p>';
    return '<div id="cp-results" tabindex="-1">'+
      (manual?'<div class="cp-row">'+cmd('重选 A 条文','unpick',0)+cmd('重选 B 条文','unpick',1)+'</div>':
        '<div class="cp-row cp-count"><b>'+countText+'</b><small class="cp-end">命中片段　A '+r.left_hits+'　/　B '+r.right_hits+'</small></div>')+
      (!r.total?'<div class="cp-empty"><b>'+zero+'</b><p>可以分别选择两侧的条文，'+
         (D.cmp?'也可以清除关键词后在全文中匹配。':'对照不同的表述。')+'</p>'+
         cmd('手选条文','mode',1,'','solid')+'</div>':legend+r.pairs.map(pair).join('')+pager)+
      (manual?'':residual(r,0)+residual(r,1))+'</div>';
  }
  async function render(){
    if(files().some((k,i)=>k!==known[i])){
      known=files();sides=[empty(),empty()];offset=0;D.cmp='';manual=false;
    }
    const base='<div class="workspaceCp">'+start();
    if(!file(0)||!file(1))return base+'</div>';
    const args={left:key(0),right:key(1),limit:8};
    if(manual){
      if(!sides.every(x=>x.row)){
        return base+'<div class="cp-grid cp-manual">'+(await Promise.all([choose(0),choose(1)])).join('')+'</div></div>';
      }
      args.a=sides[0].row.id; args.b=sides[1].row.id;
    }else{
      args.q=D.cmp;args.offset=offset;
    }
    const data=await workspaceGet('compare',args);
    return base+(manual?'':autoSearch())+results(data)+'</div>';
  }
  render.reset=reset;
  window.compare=render;
  panel.addEventListener('input',e=>{
    const i=e.target.dataset.file;
    if(i!==undefined){
      sides[i].filename=e.target.value;
      $('cp-options-'+i).innerHTML=options(+i,e.target.value);
    }
  });
  panel.addEventListener('keydown',e=>{
    if(e.isComposing||e.key!=='Enter'||!e.target.closest('.workspaceCp')||!e.target.matches('input'))return;
    e.preventDefault();
    if(e.target.dataset.file!==undefined){
      const list=$('cp-options-'+e.target.dataset.file).querySelectorAll('button');
      if(list.length===1)list[0].click();
      else list[0]?.focus();
      return;
    }
    e.target.closest('.cp-filter')?.querySelector('button')?.click();
  });
  panel.addEventListener('click',e=>{
    const btn=e.target.closest('.workspaceCp [data-cp]');
    if(!btn||btn.disabled)return;
    const {cp,side,val}=btn.dataset,i=+side;
    exclusive(async()=>{
      const prev={file:files(),q:D.cmp,manual,offset,sides:sides.map(s=>({...s}))};
      let focus='';
      panel.querySelectorAll('[data-find]').forEach(input=>{
        const s=sides[+input.dataset.find];
        if(s && s.q!==input.value.trim()){
          s.q=input.value.trim();s.offset=0;
        }
      });
      if(cp==='mode'){
        if(manual===!!i)return;
        manual=!!i;
        if(!manual && key(0)===key(1))select(1,'');
        if(manual&&D.cmp)for(const s of sides)if(!s.q&&!s.row)s.q=D.cmp;
      }
      if(cp==='reset')reset();
      if(cp==='example'){select(0,ui.docs[i].project);select(1,ui.docs[+val].project)}
      if(cp==='replace'){select(i,'');focus='[data-file="'+i+'"]'}
      if(cp==='file'){select(i,ui.docs[+val].project);if(!key(1-i))focus='[data-file="'+(1-i)+'"]'}
      if(cp==='swap'){[D.first,D.second]=[D.second,D.first];sides.reverse();known=files();offset=0}
      if(cp==='search'||cp==='all'){D.cmp=cp==='all'?'':$('cp-topic').value.trim();offset=0}
      if(cp==='page'){offset=+val;focus='#cp-results'}
      if(cp==='unpick'){sides[i].row=null;focus='[data-find="'+i+'"]'}
      if(cp==='list'||cp==='find'){
        const input=panel.querySelector('[data-find="'+i+'"]');
        sides[i].q=input.value.trim();
        sides[i].offset=cp==='list'&&sides[i].q===prev.sides[i].q?+val:0;
        focus='[data-find="'+i+'"]';
      }
      if(cp==='pick'){
        const row=sides[i].hits[+val];
        if(sides[1-i].row?.id===row.id)return notify('请选择另一条原文。');
        sides[i].row=row;
        focus=sides[1-i].row?'#cp-results':'[data-find="'+(1-i)+'"]';
      }
      try{
        await workspaceRender('compare');
        if(focus)panel.querySelector(focus)?.focus();
      }catch(err){
        [D.first,D.second]=prev.file;known=files();D.cmp=prev.q;
        sides=prev.sides;manual=prev.manual;offset=prev.offset;
        throw err;
      }
    });
  });
})();
