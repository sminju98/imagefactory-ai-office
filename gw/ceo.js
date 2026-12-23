/* 대표 말씀 분류 보기: 안건별(화이트보드)·대상자별·시간순. 시간순은 office.py 원래 화면 그대로예요. 회사마다 다른 값은 CFG에서 읽어요. */
(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  function reEsc(s) { return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  var CEO = cfg('ceo.label', '대표');
  var SAY = cfg('screens.ceo', CEO + ' 말씀');
  var HIDE_NAMES = cfg('hide.names', []);
  var CLIENT_DIR = cfg('hide.client_dir', '');
  var CLIENT_SKIP = cfg('hide.client_dir_skip', []);
  var CLIENT_RE = CLIENT_DIR ? new RegExp('^' + reEsc(CLIENT_DIR) + '/([^/]+)/') : null;
  var MASK_RE = cfg('hide.mask_words', []).filter(Boolean).map(function (w) { return new RegExp('[가-힣A-Za-z0-9]*' + reEsc(w), 'g'); });
  var SWEAR = cfg('hide.swear_words', []).filter(Boolean);
  var SWEAR_RE = SWEAR.length ? new RegExp(SWEAR.map(reEsc).join('|'), 'g') : null;
  var KEY = 'gw_ceo_mode', SEEN = 'gw_ceo_seen', LIMIT = 30, MEMO = 8, WIN = 150;
  var MODES = [['board', '안건별'], ['who', '대상자별'], ['time', '시간순']];
  var COLS = [
    { k: 'run', t: '진행 중', mk: '#1D4ED8', pi: '#FEF3A0' },
    { k: 'wait', t: CEO + ' 확인 대기', mk: '#C81E1E', pi: '#FBD0E4' },
    { k: 'done', t: '완료', mk: '#15803D', pi: '#C7F2D4' },
    { k: 'rej', t: '반려', mk: '#374151', pi: '#E2E6EC' }
  ];
  var BADGE = { run: '진행', wait: '대기', done: '완료', rej: '반려' };
  var FIL = [['', '전체'], ['run', '진행'], ['wait', '대기'], ['done', '완료'], ['rej', '반려']];

  function ls(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) {} return null; }
  function pref() { var m = ls(KEY); return m === 'who' || m === 'time' ? m : 'board'; }
  S.gw_ceo_mode = pref(); S.gw_ceo_sel = null; S.gw_ceo_f = ''; S.gw_ceo_more = {}; S.gw_ceo_memo = MEMO;
  S.gw_ceo_who = null; S.gw_ceo_pane = 'list'; S.gw_ceo_win = {};
  // 안 읽은 수는 이 브라우저에서 처음 연 때를 기준으로 세요. 그 전 말씀은 읽은 것으로 봐요.
  var SN = null;
  try { SN = JSON.parse(ls(SEEN) || 'null'); } catch (e) { SN = null; }
  if (!SN || typeof SN.base !== 'number') { SN = { base: Date.now(), k: {} }; ls(SEEN, JSON.stringify(SN)); }
  if (!SN.k) SN.k = {};
  function seenOf(k) { return SN.k[k] || SN.base; }
  function markSeen(k, t) { if (t > seenOf(k)) { SN.k[k] = t; ls(SEEN, JSON.stringify(SN)); } }

  // 분류는 approval.js(전자결재)와 같아요. 기획 중(보류)은 진행 칸에 넣어요.
  function st(c) {
    var s = String(c.status || '').replace(/^[*_\s]+/, '');
    if (/^(취소|반려)/.test(s)) return 'rej';
    if (c.col === '확인 대기') return 'wait';
    if (c.col === '완료' || c.col === '상시 원칙') return 'done';
    return 'run';
  }

  var blockCache = { n: -1, list: [] };
  function blocks() {
    var L = (S.d.docs && S.d.docs.list) || [];
    if (blockCache.n === L.length) return blockCache.list;
    var seen = {}, out = HIDE_NAMES.filter(Boolean);
    L.forEach(function (x) {
      var m = CLIENT_RE && CLIENT_RE.exec(x.p);
      if (m && CLIENT_SKIP.indexOf(m[1]) < 0 && !seen[m[1]]) { seen[m[1]] = 1; out.push(m[1]); }
    });
    out.sort(function (a, b) { return b.length - a.length; });
    blockCache = { n: L.length, list: out };
    return out;
  }
  // gw/README.md: 고객사 이름·금액·메일·거친 말은 화면에 내지 않아요. approval.js와 같은 규칙이에요.
  function mask(s) {
    s = String(s == null ? '' : s);
    blocks().forEach(function (b) { s = s.split(b).join('고객사'); });
    MASK_RE.forEach(function (re) { s = s.replace(re, '고객사'); });
    s = s
      .replace(/[\w.+-]+@[\w-]+\.[\w.]+/g, '[가림]')
      .replace(/\d[\d,.]*\s*(?:만|천|억)?\s*원(?![문장본인가칙래리룸형천])/g, '[금액]');
    return SWEAR_RE ? s.replace(SWEAR_RE, '○○') : s;
  }
  function title(c, n) {
    var q = plain(mask(c.quote)).replace(/^\s*\d{1,2}-\d{2}\s+/, '').replace(/^\([^)]*\)\s*/, '');
    q = q.replace(/^\s*["“]([^"”]{8,})["”][\s\S]*$/, '$1');
    return cut(q.replace(/^["“'\s]+|["”'\s]+$/g, ''), n);
  }
  function rot(no) { var h = 0, s = String(no); for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 997; return ((h % 9) - 4) / 2; }
  function ceoMsgs() { var r = S.rooms && S.rooms['ceo-all']; return r ? r.list : []; }
  function body(m, ws) { var x = mask(m.x); if (isLong(x)) x = cutLong(x); return ws && ws.length ? escMark(x, ws) : esc(x); }
  function chips(m) { return (m.led || []).map(function (n) { return '<a href="#" class="chip led" data-act="card" data-no="' + esc(n) + '">지시사항 ' + esc(n) + '번</a>'; }).join(''); }
  function wide() { try { return typeof matchMedia === 'function' && matchMedia('(min-width:721px)').matches; } catch (e) { return false; } }

  // 말씀과 안건은 말씀의 led(서버가 말씀 글과 장부 원문 조각을 대조해 붙인 지시사항 번호)로 이어요.
  function model(ws) {
    var cards = (S.d.board && S.d.board.cards) || [], by = {}, none = [];
    cards.forEach(function (c) { by[c.no] = { c: c, st: st(c), ms: [], last: 0, fresh: false, hit: !ws.length }; });
    ceoMsgs().forEach(function (m) {
      var led = (m.led || []).filter(function (n) { return by[n]; });
      if (!led.length) { if (!ws.length || has(m.x, ws)) none.push(m); return; }
      var hit = ws.length && has(m.x, ws);
      led.forEach(function (n) { var g = by[n]; g.ms.push(m); if (m.t > g.last) g.last = m.t; if (S.fresh[m.id]) g.fresh = true; if (hit) g.hit = true; });
    });
    var groups = cards.map(function (c) {
      var g = by[c.no];
      if (!g.hit) g.hit = has(c.no + '번 ' + c.quote + ' ' + (c.owner || '') + ' ' + (c.status || ''), ws);
      return g;
    }).filter(function (g) { return g.hit; });
    groups.sort(function (a, b) { return b.last - a.last || (parseFloat(b.c.no) || 0) - (parseFloat(a.c.no) || 0); });
    return { groups: groups, none: none.slice().reverse(), by: by };
  }

  function bar() {
    var mode = S.gw_ceo_mode;
    var h = '<div class="ce-bar"><div class="ce-seg" role="group" aria-label="보기 고르기">' + MODES.map(function (x) {
      return '<button class="' + (mode === x[0] ? 'on' : '') + '" data-act="ce-mode" data-id="' + x[0] + '" aria-pressed="' + (mode === x[0]) + '">' + x[1] + '</button>';
    }).join('') + '</div>';
    if (mode !== 'time') h += '<input class="fin ce-q" data-in="gw_ceo_q" placeholder="' + esc(SAY) + '에서 찾기" aria-label="' + esc(SAY) + '에서 찾기" value="' + esc(S.inq) + '">';
    return h + '</div>';
  }

  /* ── 안건별: 화이트보드 ── */
  function note(g, ws) {
    var c = g.c, on = S.gw_ceo_sel === c.no;
    var who = c.owners && c.owners.length ? avs(c.owners, 24) : '<span class="ce-own">' + esc(cut(c.owner, 14) || '담당 안 적힘') + '</span>';
    return '<button class="ce-pi' + (on ? ' on' : '') + '" style="--r:' + rot(c.no) + 'deg" data-act="ce-pick" data-no="' + esc(c.no) + '" aria-pressed="' + on + '">' +
      '<span class="ce-pno">' + esc(c.no) + '번' + (g.fresh ? '<em>새 말씀</em>' : '') + '</span>' +
      '<span class="ce-pt">' + (ws.length ? escMark(title(c, 64), ws) : esc(title(c, 64))) + '</span>' +
      '<span class="ce-pf">' + who + '<span class="ce-pc">' + (g.ms.length ? '말씀 ' + g.ms.length + '건 · ' + shortT(g.last) : '말씀 없음') + '</span></span></button>';
  }
  function column(col, list, ws) {
    var lim = S.gw_ceo_more[col.k] || LIMIT, rest = list.length - lim;
    return '<section class="ce-col" style="--mk:' + col.mk + ';--pi:' + col.pi + '"><h3 class="ce-mk">' + col.t + '<span>' + list.length + '</span></h3>' +
      '<div class="ce-colb" data-keep="ce-' + col.k + '">' +
      (list.length ? list.slice(0, lim).map(function (g) { return note(g, ws); }).join('') : '<p class="ce-none">' + (ws.length ? '맞는 안건이 없어요.' : '아직 없어요.') + '</p>') +
      (rest > 0 ? '<button class="ce-more" data-act="ce-more" data-id="' + col.k + '">' + rest + '장 더 보기</button>' : '') + '</div></section>';
  }
  function memo(none, ws) {
    var n = S.gw_ceo_memo, rest = none.length - n;
    return '<section class="ce-col ce-memo" style="--mk:#6D28D9"><h3 class="ce-mk">메모<span>' + none.length + '</span></h3>' +
      '<div class="ce-colb" data-keep="ce-memo"><p class="ce-mh">안건에 안 붙은 말씀이에요.</p>' +
      (none.length ? none.slice(0, n).map(function (m) {
        return '<button class="ce-ml" data-act="ce-go" data-id="' + esc(m.id) + '"><small>' + dt(m.t) + ' · ' + esc(nm(m.o)) + '에게</small>' + (ws.length ? escMark(cut(mask(m.x), 120), ws) : esc(cut(mask(m.x), 120))) + '</button>';
      }).join('') : '<p class="ce-none">' + (ws.length ? '맞는 말씀이 없어요.' : '아직 없어요.') + '</p>') +
      (rest > 0 ? '<button class="ce-more" data-act="ce-memo">' + Math.min(rest, 20) + '줄 더 보기 · 남은 ' + rest + '줄</button>' : '') + '</div></section>';
  }
  function panel(g, ws) {
    var c = g.c, ms = g.ms.slice().sort(function (a, b) { return a.t - b.t; });
    return '<aside class="ce-pn" aria-label="지시사항 ' + esc(c.no) + '번 말씀"><div class="ce-pnh"><span class="ce-bd ce-b-' + g.st + '">' + BADGE[g.st] + '</span><b>지시사항 ' + esc(c.no) + '번</b>' +
      '<button class="ce-x" data-act="ce-close" aria-label="닫기">×</button></div>' +
      '<div class="ce-pnb scroll" data-keep="ce-pn"><p class="ce-pq">' + esc(plain(mask(c.quote))) + '</p>' +
      '<div class="ce-pm">' + (c.owners && c.owners.length ? avs(c.owners, 24) + ' ' : '') + esc(c.owner || '담당 안 적힘') + '</div>' +
      (c.status ? '<div class="ce-pm">상태: ' + esc(cut(plain(mask(c.status)), 140)) + '</div>' : '') +
      '<button class="link" data-act="card" data-no="' + esc(c.no) + '">지시사항 자세히 보기</button>' +
      '<h4>' + esc(SAY) + ' ' + ms.length + '건</h4>' +
      (ms.length ? ms.map(function (m) {
        return '<button class="ce-say" data-act="ce-go" data-id="' + esc(m.id) + '"><small>' + dt(m.t) + ' · ' + esc(nm(m.o)) + '에게</small>' + body(m, ws) + '</button>';
      }).join('') : '<p class="ce-none">이 안건에 이어진 말씀이 아직 없어요.</p>') +
      '</div></aside>';
  }
  function boardView() {
    var ws = words(S.inq), M = model(ws), f = S.gw_ceo_f, cnt = { '': M.groups.length };
    M.groups.forEach(function (g) { cnt[g.st] = (cnt[g.st] || 0) + 1; });
    var sel = S.gw_ceo_sel && M.by[S.gw_ceo_sel] ? M.by[S.gw_ceo_sel] : null;
    var h = '<div class="ce-fil" role="group" aria-label="상태로 거르기">' + FIL.map(function (x) {
      return '<button class="' + (f === x[0] ? 'on' : '') + '" data-act="ce-f" data-id="' + x[0] + '">' + x[1] + ' ' + (cnt[x[0]] || 0) + '</button>';
    }).join('') + '</div>';
    var cols = COLS.filter(function (c) { return !f || c.k === f; });
    h += '<div class="ce-wbwrap' + (sel ? ' has-pn' : '') + '"><div class="ce-wb"><div class="ce-cols" style="--n:' + cols.length + '">' +
      cols.map(function (col) { return column(col, M.groups.filter(function (g) { return g.st === col.k; }), ws); }).join('') +
      memo(M.none, ws) + '</div><div class="ce-tray" aria-hidden="true"><i style="--c:#1D4ED8"></i><i style="--c:#C81E1E"></i><i style="--c:#15803D"></i><i style="--c:#111827"></i><b></b></div></div>' +
      (sel ? panel(sel, ws) : '') + '</div>';
    return h;
  }

  /* ── 대상자별: 받은 부서 ── */
  function whoView() {
    var ws = words(S.inq), dep = {};
    ceoMsgs().forEach(function (m) {
      var k = m.o || 'all', d = dep[k] || (dep[k] = { k: k, all: 0, un: 0, last: 0, ms: [] });
      d.all++; if (m.t > d.last) d.last = m.t; if (m.t > seenOf(k)) d.un++;
      if (!ws.length || has(m.x, ws)) d.ms.push(m);
    });
    var order = Object.keys(dep).map(function (k) { return dep[k]; }).filter(function (d) { return !ws.length || d.ms.length; })
      .sort(function (a, b) { return b.last - a.last; });
    if (!order.length) return empty(ws.length ? '찾는 말씀이 없어요.' : '아직 받은 말씀이 없어요.');
    var cur = S.gw_ceo_who && dep[S.gw_ceo_who] && (!ws.length || dep[S.gw_ceo_who].ms.length) ? dep[S.gw_ceo_who] : order[0];
    if (!ws.length && (S.gw_ceo_pane === 'main' || wide())) { markSeen(cur.k, cur.last); cur.un = 0; }
    var list = '<aside class="ce-wl"><div class="ce-wlh">받은 부서 ' + order.length + '부서</div><div class="ce-wls scroll" data-keep="ce-wl">' + order.map(function (d) {
      return '<button class="ce-wr' + (d === cur ? ' on' : '') + '" data-act="ce-who" data-id="' + esc(d.k) + '">' + av(d.k, 36) +
        '<span class="ce-wn"><b>' + esc(nm(d.k)) + '</b><small>말씀 ' + (ws.length ? d.ms.length + ' / ' : '') + d.all + '개 · ' + shortT(d.last) + '</small></span>' +
        (d.un ? '<span class="bd" title="안 읽은 말씀">' + d.un + '</span>' : '') + '</button>';
    }).join('') + '</div></aside>';
    var ms = cur.ms, win = S.gw_ceo_win[cur.k] || WIN, from = Math.max(0, ms.length - win), last = 0, rows = '';
    if (from > 0) rows += '<button class="more" data-act="ce-older" data-id="' + esc(cur.k) + '">이전 말씀 ' + from + '개 더 보기</button>';
    for (var i = from; i < ms.length; i++) {
      var m = ms[i], d = dkey(m.t);
      if (d !== last) { rows += '<div class="day">' + dlabel(m.t) + '</div>'; last = d; }
      rows += '<div class="ce-wmr"><div class="ce-wmh"><span>' + tm(m.t) + '</span>' + (S.fresh[m.id] ? '<span class="new">새 글</span>' : '') + chips(m) + '</div>' +
        '<button class="ce-wmx" data-act="ce-go" data-id="' + esc(m.id) + '" title="메신저에서 보기">' + body(m, ws) + '</button></div>';
    }
    var main = '<section class="ce-wmain"><div class="ce-wmhd"><button class="ce-back" data-act="ce-back" aria-label="부서 목록으로">' + svg('back', 20) + '</button>' + av(cur.k, 32) +
      '<b>' + esc(nm(cur.k)) + '</b><span>이 부서가 받은 말씀 ' + ms.length + '개</span></div><div id="ce-wm" class="ce-wm scroll" data-keep="ce-wm">' + rows + '</div></section>';
    return '<div class="ce-two ' + (S.gw_ceo_pane === 'main' ? 'show-main' : 'show-list') + '">' + list + main + '</div>';
  }

  function inner() { return S.gw_ceo_mode === 'who' ? whoView() : boardView(); }
  function toEnd() { var el = document.getElementById('ce-wm'); if (el) el.scrollTop = el.scrollHeight; }

  var origCeo = ceoHtml;
  ceoHtml = function () {
    if (S.gw_ceo_mode === 'time') return '<div class="ce ce-time">' + bar() + '<div class="ce-tl">' + origCeo() + '</div></div>';
    return '<div class="ce ce-' + S.gw_ceo_mode + '">' + bar() + '<div class="ce-body" id="ce-body">' + inner() + '</div></div>';
  };
  // 다른 화면(지시사항 창·찾기·사무실)에서 대표 말씀방의 한 줄로 갈 때는 그 줄이 있는 시간순으로 열어요.
  var origGo = goMsg;
  goMsg = function (id, room) { if (room === 'ceo-all') S.gw_ceo_mode = 'time'; return origGo(id, room); };
  var origView = goView;
  goView = function (v) { if (v === 'ceo') S.gw_ceo_mode = pref(); return origView(v); };
  // 말씀이 그대로여도 장부 카드 상태가 바뀌면 보드를 다시 그려요.
  var origChanged = changedFor, lastSig = '';
  changedFor = function (view, n) {
    var r = origChanged(view, n);
    if (view !== 'ceo' || !S.d || !S.d.board) return r;
    var sig = S.d.board.cards.map(function (c) { return c.no + c.col + st(c) + c.owners.join(',') + (c.quote || '').length; }).join('|');
    var ch = sig !== lastSig; lastSig = sig;
    return r || (ch && S.gw_ceo_mode !== 'time');
  };

  document.addEventListener('input', function (e) {
    var t = e.target;
    if (!t || !t.getAttribute || t.getAttribute('data-in') !== 'gw_ceo_q') return;
    S.inq = t.value;
    var b = document.getElementById('ce-body');
    if (b) { b.innerHTML = inner(); if (S.gw_ceo_mode === 'who') toEnd(); }
  });

  ACT['ce-mode'] = function (t) {
    var m = t.getAttribute('data-id');
    S.gw_ceo_mode = m; ls(KEY, m);
    render({ bottom: m === 'time' });
    if (m === 'who') toEnd();
  };
  ACT['ce-f'] = function (t) { S.gw_ceo_f = t.getAttribute('data-id'); render({ keep: true }); };
  ACT['ce-pick'] = function (t) {
    var no = t.getAttribute('data-no');
    S.gw_ceo_sel = S.gw_ceo_sel === no ? null : no;
    render({ keep: true });
    var p = document.querySelector('.ce-pnb'); if (p) p.scrollTop = 0;
  };
  ACT['ce-close'] = function () { S.gw_ceo_sel = null; render({ keep: true }); };
  ACT['ce-more'] = function (t) { var k = t.getAttribute('data-id'); S.gw_ceo_more[k] = (S.gw_ceo_more[k] || LIMIT) + 60; render({ keep: true }); };
  ACT['ce-memo'] = function () { S.gw_ceo_memo += 20; render({ keep: true }); };
  ACT['ce-go'] = function (t) { var m = S.byId[t.getAttribute('data-id')]; if (m) goMsg(m.id, 'dm:' + m.o); };
  ACT['ce-who'] = function (t) { S.gw_ceo_who = t.getAttribute('data-id'); S.gw_ceo_pane = 'main'; render({ bottom: false }); toEnd(); };
  ACT['ce-back'] = function () { S.gw_ceo_pane = 'list'; render({ keep: true }); };
  ACT['ce-older'] = function (t) {
    var k = t.getAttribute('data-id'), el = document.getElementById('ce-wm'), h = el ? el.scrollHeight : 0;
    S.gw_ceo_win[k] = (S.gw_ceo_win[k] || WIN) + 200;
    render({ keep: true });
    el = document.getElementById('ce-wm'); if (el) el.scrollTop = el.scrollHeight - h;
  };
})();
