/* 전자결재·결재함. 결재 문서 = 대표 지시사항 카드(S.d.board.cards). 회사마다 다른 값은 CFG(company.json)에서 읽어요. */
(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  function reEsc(s) { return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  var LEDGER = cfg('docs.ledger', '보고/지시사항.md');
  var LEDGER_NAME = LEDGER.split('/').pop();
  var CEO = cfg('ceo.label', '대표');
  var DOC_PREFIX = cfg('approval.doc_prefix', '지시');
  var TABS = [['wait', '대기'], ['run', '진행'], ['done', '완료'], ['rej', '반려']];
  var LINE = cfg('approval.line', ['담당', '팀장', '본부장', '대표']);
  if (LINE.length < 2) LINE = ['담당', CEO];
  var HIDE_NAMES = cfg('hide.names', []);
  var CLIENT_DIR = cfg('hide.client_dir', '');
  var CLIENT_SKIP = cfg('hide.client_dir_skip', []);
  var CLIENT_RE = CLIENT_DIR ? new RegExp('^' + reEsc(CLIENT_DIR) + '/([^/]+)/') : null;
  var MASK_RE = cfg('hide.mask_words', []).filter(Boolean).map(function (w) { return new RegExp('[가-힣A-Za-z0-9]*' + reEsc(w), 'g'); });
  var SWEAR = cfg('hide.swear_words', []).filter(Boolean);
  var SWEAR_RE = SWEAR.length ? new RegExp(SWEAR.map(reEsc).join('|'), 'g') : null;
  var CEO_NAMES = cfg('ceo.names', []).concat([CEO]).filter(Boolean).map(reEsc).join('|');
  var BADGE = { wait: '대기', run: '진행', done: '완료', rej: '반려', hold: '보류' };
  var CHECK = '<svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  var CROSS = '<svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/></svg>';
  // 장부에 대표가 직접 결론을 냈다고 적힌 경우만 대표 칸에 도장을 찍어요. "대표 확인 전", "대표 결정 대기"는 아니에요.
  var CEO_OK = new RegExp('(?:' + CEO_NAMES + ')\\s*(결론|확정|승인)|(?:' + CEO_NAMES + ')\\s*결정(?!\\s*(대기|전|중))|(?:' + CEO_NAMES + ')\\s*확인(?!\\s*(전|중|대기))');

  function st(c) {
    var s = String(c.status || '').replace(/^[*_\s]+/, '');
    if (/^(취소|반려)/.test(s)) return 'rej';
    if (c.col === '확인 대기') return 'wait';
    if (c.col === '완료' || c.col === '상시 원칙') return 'done';
    if (c.col === '기획 중') return 'hold';
    return 'run';
  }
  function tabOf(k) { return k === 'hold' ? 'run' : k; }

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
  // 고객사 이름·금액·메일·거친 말은 화면에 내지 않아요(조사 문서 5절).
  function mask(s) {
    s = String(s == null ? '' : s);
    blocks().forEach(function (b) { s = s.split(b).join('고객사'); });
    MASK_RE.forEach(function (re) { s = s.replace(re, '고객사'); });
    s = s
      .replace(/[\w.+-]+@[\w-]+\.[\w.]+/g, '[가림]')
      .replace(/\d[\d,.]*\s*(?:만|천|억)?\s*원(?![문장본인가칙래리룸형천])/g, '[금액]');
    return SWEAR_RE ? s.replace(SWEAR_RE, '○○') : s;
  }

  function said(c) {
    return (c.said || []).map(function (id) { return S.byId && S.byId[id]; }).filter(Boolean).sort(function (a, b) { return a.t - b.t; });
  }
  function ymd(ms) { var d = new Date(ms); return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
  function md(ms) { var d = new Date(ms); return pad2(d.getMonth() + 1) + '/' + pad2(d.getDate()); }
  function stDate(s) {
    var m = /(?:^|[^\d-])(1[0-2]|0?[1-9])-([0-3]\d)(?![\d-])/.exec(String(s || ''));
    return m ? pad2(+m[1]) + '/' + m[2] : '';
  }
  function dept(k) {
    if (!k) return '';
    if (k === 'all') return '전 부서';
    var p = P(k);
    if (p.kind === 'vendor') return '외주';
    return String(p.full || p.n || '').replace(/장$/, '');
  }
  function drafter(k) { if (!k || k === 'all') return ''; var p = P(k); return p.full || p.n || ''; }
  function title(c) { return cut(plain(mask(c.quote)).replace(/^["“'\s]+|["”'\s]+$/g, ''), 80); }
  function docNo(c) { var ss = said(c); return DOC_PREFIX + '-' + new Date(ss.length ? ss[0].t : S.d.now).getFullYear() + '-' + c.no; }

  // 결재 칸: 처음은 기안, 끝은 대표, 사이는 검토. {k:'stamp'|'pend'|'slash', t:도장 글자, d:날짜, ceo}
  function line(c) {
    var k = st(c), col = c.col, ss = said(c), d0 = ss.length ? md(ss[0].t) : '', sd = stDate(c.status);
    var has = c.owners && c.owners.length, last = LINE.length - 1, i;
    var P_ = { k: 'pend' }, S_ = function (j, d, t) { return { k: 'stamp', t: t || LINE[j], d: d || '', ceo: j === last && !t }; };
    var cells = LINE.map(function () { return P_; });
    if (has) cells[0] = S_(0, d0);
    if (k === 'rej') { cells[last] = S_(last, sd, '반려'); return cells; }
    if (k === 'hold') return cells;
    if (col === '받음') { if (sd && has) cells[0].d = cells[0].d || sd; return cells; }
    if (col === '상시 원칙') { for (i = 1; i < last; i++) cells[i] = S_(i); cells[last] = S_(last, d0); return cells; }
    if (last > 1) cells[1] = S_(1, col === '하는 중' ? sd : '');
    if (col === '하는 중' || col === '분류 안 됨') return cells;
    for (i = 2; i < last; i++) cells[i] = S_(i, col === '확인 대기' && i === last - 1 ? sd : '');
    if (col === '확인 대기') return cells;
    if (CEO_OK.test(c.status + ' ' + (c.note || ''))) { cells[last] = S_(last, sd); return cells; }
    if (last > 1) cells[last - 1] = S_(last - 1, sd, '전결');
    cells[last] = { k: 'slash' };
    return cells;
  }

  function badge(k) {
    return '<span class="ap-badge ap-b-' + k + '">' + (k === 'done' ? CHECK : k === 'rej' ? CROSS : '<i></i>') + BADGE[k] + '</span>';
  }
  function rot(no, i) { var h = 0, s = no + ':' + i; for (var j = 0; j < s.length; j++) h = (h * 31 + s.charCodeAt(j)) >>> 0; return (h % 17) - 8; }
  function stampHtml(cell, no, i, n) {
    var t = cell.t, ceo = !!cell.ceo;
    var inner = ceo ? '<b>' + esc(t) + '</b>' : t.split('').map(function (ch) { return '<i>' + esc(ch) + '</i>'; }).join('');
    return '<span class="ap-stamp' + (ceo ? ' ap-ceo' : '') + (t.length > 2 ? ' ap-s3' : '') + (t === '반려' ? ' ap-rejs' : '') + '" style="--r:' + rot(no, i) + 'deg;--d:' + (n * 0.22).toFixed(2) + 's">' + inner + '</span>';
  }
  function lineHtml(c, anim) {
    var cells = line(c), n = 0;
    var h = '<table class="ap-line' + (anim ? ' ap-anim' : '') + '"><tr><th rowspan="3" class="ap-lbl"><span>결</span><span>재</span></th>';
    h += LINE.map(function (r) { return '<th>' + r + '</th>'; }).join('') + '</tr><tr>';
    h += cells.map(function (x, i) {
      if (x.k === 'stamp') { var s = stampHtml(x, c.no, i, n); n++; return '<td class="ap-hit" style="--d:' + ((n - 1) * 0.22).toFixed(2) + 's">' + s + '</td>'; }
      if (x.k === 'slash') return '<td class="ap-slash" aria-label="전결로 생략"></td>';
      return '<td><span class="ap-pend">미결</span></td>';
    }).join('') + '</tr><tr class="ap-dt">';
    h += cells.map(function (x) { return '<td>' + esc(x.d || '') + '</td>'; }).join('') + '</tr></table>';
    return h;
  }
  function dots(c) {
    return '<span class="ap-dots" title="결재 칸 넷 중 도장이 찍힌 칸이에요">' + line(c).map(function (x) {
      return '<i class="' + (x.k === 'stamp' ? (x.t === '반려' ? 'r' : 'on') : x.k === 'slash' ? 'sl' : '') + '"></i>';
    }).join('') + '</span>';
  }

  function cards() { return (S.d && S.d.board && S.d.board.cards) || []; }
  function byTab() {
    var out = { wait: [], run: [], done: [], rej: [] };
    cards().forEach(function (c) { out[tabOf(st(c))].push(c); });
    Object.keys(out).forEach(function (k) { out[k].sort(function (a, b) { return (+b.no) - (+a.no); }); });
    return out;
  }
  function find(no) { var r = null; cards().forEach(function (c) { if (c.no === String(no)) r = c; }); return r; }

  function rowHtml(c) {
    var k = st(c), ss = said(c), o0 = (c.owners || [])[0];
    var meta = [docNo(c), dept(o0), ss.length ? mdd(ss[0].t) : ''].filter(Boolean).map(esc).join(' · ');
    return '<button class="ap-row' + (S.gw_ap_doc === c.no ? ' on' : '') + '" data-act="ap-open" data-no="' + esc(c.no) + '">' + badge(k) +
      '<span class="ap-rm"><span class="ap-rt">' + esc(title(c)) + '</span><span class="ap-rs">' + meta + '</span></span>' +
      '<span class="ap-rr">' + prioChip(c.prio) + dots(c) + '</span></button>';
  }

  var EMPTY = { wait: CEO + ' 결재를 기다리는 문서가 없어요.', run: '진행 중인 문서가 없어요.', done: '완료된 문서가 없어요.', rej: '반려된 문서가 없어요.' };
  function listHtml() {
    var g = byTab(), tab = S.gw_ap_tab || 'wait';
    var h = '<div class="tabs ap-tabs">' + TABS.map(function (t) {
      return '<button class="tab' + (tab === t[0] ? ' on' : '') + '" data-act="ap-tab" data-id="' + t[0] + '">' + t[1] + ' <span class="ap-n' + (t[0] === 'wait' && g.wait.length ? ' hot' : '') + '">' + g[t[0]].length + '</span></button>';
    }).join('') + '</div>';
    var rows = g[tab];
    return h + '<div class="ap-list scroll" data-keep="ap-list">' + (rows.length ? rows.map(rowHtml).join('') : empty(EMPTY[tab])) + '</div>';
  }

  function docLinks(c) {
    var out = [], seen = {}, idx = S.docIdx || {};
    function add(p) { if (p && idx[p] && !seen[p]) { seen[p] = 1; out.push(p); } }
    var src = (c.status || '') + ' ' + (c.note || '');
    (src.match(/[^\s`'"()<>\[\]·,]+\.md/g) || []).forEach(function (tok) {
      tok = tok.replace(new RegExp('^' + String(typeof DOCS_NAME === 'string' && DOCS_NAME ? DOCS_NAME : '팀문서').replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '/'), '');
      if (idx[tok]) return add(tok);
      var hit = null;
      Object.keys(idx).forEach(function (p) { if (!hit && (p === tok || p.slice(-tok.length - 1) === '/' + tok)) hit = p; });
      add(hit);
    });
    add(LEDGER);
    return out;
  }

  /* ── 첨부 결과물: 보기만 해요 ── */
  var ATT_ICON = { image: 'brush', code: 'terminal', report: 'doc', table: 'chart' };
  function attList(c) { return Array.isArray(c.attach) ? c.attach.filter(function (a) { return a && ATT_ICON[a.type]; }) : []; }
  function imgSrc(s) { s = String(s || ''); return /^\s*javascript:/i.test(s) ? '' : s; }
  function attImage(a, key) {
    var items = (Array.isArray(a.items) ? a.items : []).filter(function (x) { return x && x.src; });
    return '<div class="ap-ig' + (items.length > 1 ? ' two' : '') + '">' + items.map(function (x, j) {
      return '<figure class="ap-if"><button class="ap-ib" data-act="ap-att-img" data-k="' + esc(key + ':' + j) + '" aria-label="크게 보기"><img src="' + esc(imgSrc(x.src)) + '" alt="' + esc(mask(x.caption || a.title || '')) + '" loading="lazy"></button>' +
        (x.caption ? '<figcaption>' + esc(mask(x.caption)) + '</figcaption>' : '') + '</figure>';
    }).join('') + '</div>';
  }
  function attCode(a) {
    function side(cls, label, src) { return '<div class="ap-cb ' + cls + '"><div class="ap-cl">' + label + '</div><pre><code>' + esc(mask(src || '')) + '</code></pre></div>'; }
    return '<div class="ap-cd">' + side('ap-cb-b', '바꾸기 전', a.before) + side('ap-cb-a', '바꾼 뒤', a.after) + '</div>';
  }
  function attReport(a, key) {
    var src = mask(a.md || ''), open = !!(S.gw_ap_open && S.gw_ap_open[key]);
    if (open) return '<div class="ap-rp mdb">' + mdRender(src, LEDGER) + '</div><button class="ap-rpb" data-act="ap-att-rp" data-k="' + esc(key) + '">접기</button>';
    var lines = src.split('\n').map(function (l) { return plain(l.replace(/^\s*(#{1,6}\s+|[-*]\s+|\d+\.\s+|>\s*)/, '')).trim(); }).filter(Boolean).slice(0, 3);
    return '<div class="ap-rpv">' + lines.map(function (l) { return '<p>' + esc(l) + '</p>'; }).join('') + '</div><button class="ap-rpb" data-act="ap-att-rp" data-k="' + esc(key) + '">펼쳐 읽기</button>';
  }
  function attTable(a) {
    var cols = Array.isArray(a.cols) ? a.cols : [], rows = Array.isArray(a.rows) ? a.rows : [];
    return '<div class="ap-tw"><table class="ap-tb">' + (cols.length ? '<tr>' + cols.map(function (x) { return '<th>' + esc(mask(x)) + '</th>'; }).join('') + '</tr>' : '') +
      rows.map(function (r) { return '<tr>' + (Array.isArray(r) ? r : [r]).map(function (x) { return '<td>' + esc(mask(x)) + '</td>'; }).join('') + '</tr>'; }).join('') + '</table></div>';
  }
  function attHtml(c) {
    var A = attList(c);
    if (!A.length) return '';
    return '<div class="ap-sec">첨부 결과물 <small>' + A.length + '건</small></div><div class="ap-att">' + A.map(function (a, i) {
      var key = c.no + ':' + i, t = a.type;
      var body = t === 'image' ? attImage(a, key) : t === 'code' ? attCode(a) : t === 'report' ? attReport(a, key) : attTable(a);
      return '<section class="ap-ac ap-ac-' + t + '"><div class="ap-at">' + svg(ATT_ICON[t], 15) + '<b>' + esc(mask(a.title || '')) + '</b>' + (t === 'code' && a.lang ? '<span class="ap-lang">' + esc(a.lang) + '</span>' : '') + '</div>' + body + '</section>';
    }).join('') + '</div>';
  }
  function zoomHtml(c) {
    var z = S.gw_ap_zoom, p = z ? String(z).split(':') : [];
    if (!c || p.length !== 3 || p[0] !== String(c.no)) return '';
    var a = attList(c)[+p[1]], x = a && a.type === 'image' && Array.isArray(a.items) ? a.items[+p[2]] : null;
    if (!x || !x.src) return '';
    return '<div class="ap-zoom" data-act="ap-att-zoom" role="dialog" aria-label="크게 보기"><figure><img src="' + esc(imgSrc(x.src)) + '" alt="' + esc(mask(x.caption || a.title || '')) + '">' +
      (x.caption ? '<figcaption>' + esc(mask(x.caption)) + '</figcaption>' : '') + '</figure></div>';
  }

  function docHtml(c) {
    var anim = S.gw_ap_anim === c.no;
    if (anim) S.gw_ap_anim = null;
    var k = st(c), ss = said(c), o0 = (c.owners || [])[0];
    var h = '<div class="ap-bar"><button class="ap-back" data-act="ap-back">' + svg('back', 18) + '<span>목록</span></button></div>';
    h += '<article class="ap-paper"><div class="ap-top"><div class="ap-tl"><div class="ap-form">업무 지시서</div>' + badge(k) + prioChip(c.prio) + '</div>' + lineHtml(c, anim) + '</div>';
    h += '<table class="ap-head"><tr><th>문서번호</th><td>' + esc(docNo(c)) + '</td><th>기안부서</th><td>' + esc(dept(o0)) + '</td></tr>' +
      '<tr><th>기안자</th><td>' + esc(drafter(o0)) + '</td><th>기안일</th><td>' + esc(ss.length ? ymd(ss[0].t) : '') + '</td></tr>' +
      '<tr><th>제목</th><td colspan="3" class="ap-ttl">' + esc(title(c)) + '</td></tr></table>';
    h += '<div class="ap-sec">' + esc(CEO) + ' 원문</div><div class="ap-quote">' + inline(mask(c.quote), LEDGER) + '</div>';
    h += '<table class="ap-body"><tr><th>상태</th><td>' + inline(mask(c.status || '안 적혔어요'), LEDGER) + '</td></tr>' +
      '<tr><th>담당</th><td>' + (c.owners && c.owners.length ? avs(c.owners, 22) + ' ' : '') + esc(mask(c.owner || '안 적혔어요')) + '</td></tr>' +
      (c.note ? '<tr><th>비고</th><td class="ap-note">' + inline(mask(c.note), LEDGER) + '</td></tr>' : '') + '</table>';
    if (ss.length) {
      h += '<div class="ap-sec">결재 의견 <small>' + ss.length + '건</small></div><div class="ap-op">' + ss.map(function (m) {
        return '<button class="ap-opr" data-act="gomsg" data-id="' + esc(m.id) + '" data-room="ceo-all"><span class="ap-opw">' + esc(CEO) + ' → ' + esc(nm(m.o)) + ' · ' + esc(dt(m.t)) + '</span><span class="ap-opx">' + esc(cut(mask(m.x), 160)) + '</span></button>';
      }).join('') + '</div>';
    }
    h += attHtml(c);
    var links = docLinks(c);
    h += '<div class="ap-sec">원본 문서</div><div class="ap-links">' + links.map(function (p) {
      var x = S.docIdx[p];
      return '<button class="ap-link" data-act="ap-doc" data-p="' + esc(p) + '">' + svg('doc', 16) + '<span>' + esc(mask((x && x.title) || p)) + '</span></button>';
    }).join('') + '</div>';
    h += '<div class="ap-src">' + esc(LEDGER_NAME) + ' ' + esc(c.line || '') + '번째 줄' + (c.sec ? ' · ' + esc(c.sec) : '') + '</div></article>';
    return h + zoomHtml(c);
  }

  function html() {
    var sel = S.gw_ap_doc ? find(S.gw_ap_doc) : null;
    var main = sel ? docHtml(sel) : (S.gw_ap_doc ? empty('이 문서를 장부에서 찾지 못했어요.') : empty('목록에서 문서를 고르면 여기에 열려요.'));
    return '<div class="ap-wrap' + (S.gw_ap_doc ? ' has-doc' : '') + '"><aside class="ap-side">' + listHtml() + '</aside><section class="ap-main scroll" id="ap-main" data-keep="ap-main">' + main + '</section></div>';
  }

  var TITLE_ = cfg('screens.approval', '전자결재');
  gwReg('approval', {
    title: TITLE_,
    menu: cfg('menu.labels.approval', TITLE_),
    icon: 'clipboard',
    html: html,
    badge: function () { if (!S.d) return 0; var n = 0; cards().forEach(function (c) { if (st(c) === 'wait') n++; }); return n; },
    sig: function () {
      return (S.gw_ap_tab || 'wait') + '|' + (S.gw_ap_doc || '') + '|' + blocks().length + '|' + (S.gw_ap_zoom || '') + '|' + Object.keys(S.gw_ap_open || {}).join(',') + '|' + cards().map(function (c) {
        return [c.no, c.col, c.status, c.note, c.owner, c.prio, c.quote, said(c).length, attList(c).map(function (a) { return a.type + ':' + (a.title || ''); }).join(',')].join('\u0001');
      }).join('\u0002');
    },
    act: {
      'ap-tab': function (el) { S.gw_ap_tab = el.getAttribute('data-id'); render({ bottom: false }); },
      'ap-open': function (el) {
        var no = el.getAttribute('data-no');
        S.gw_ap_doc = no; S.gw_ap_anim = no; S.gw_ap_zoom = null;
        render({ keep: true });
        var m = document.getElementById('ap-main'); if (m) m.scrollTop = 0;
      },
      'ap-back': function () { S.gw_ap_doc = null; S.gw_ap_zoom = null; render({ keep: true }); },
      'ap-doc': function (el) { openDoc(el.getAttribute('data-p')); },
      'ap-att-img': function (el) { S.gw_ap_zoom = el.getAttribute('data-k'); render({ keep: true }); },
      'ap-att-zoom': function () { S.gw_ap_zoom = null; render({ keep: true }); },
      'ap-att-rp': function (el) {
        var k = el.getAttribute('data-k'), o = S.gw_ap_open || (S.gw_ap_open = {});
        if (o[k]) delete o[k]; else o[k] = true;
        render({ keep: true });
      }
    }
  });
  if (typeof document !== 'undefined') document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && S.gw_ap_zoom && S.view === 'approval') { S.gw_ap_zoom = null; render({ keep: true }); }
  });
})();
