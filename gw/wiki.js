/* 사내 위키: 사내 규정·온보딩·부서별 업무절차·양식을 한 페이지 트리로 묶어요. 실제 있는 문서만 걸고, 고객사 폴더 아래 문서는 넣지 않아요. 회사마다 다른 값은 CFG에서 읽어요. */
(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  function reEsc(s) { return String(s).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
  var README = cfg('docs.readme', 'README.md');
  var ROLE_DOC = cfg('docs.role_doc', '운영/역할.md');
  var SYS_DOC = cfg('docs.workflow', '운영/문서_규칙.md');
  var GLOSSARY = cfg('docs.glossary', '운영/용어집.md');
  var ORG_DOC = cfg('docs.org_chart', '');
  var PROPOSAL_DIR = cfg('docs.proposal_dir', '보고/제안/');
  var NOTICE_DIR = cfg('docs.notice_dir', '공지/');
  var PROC = cfg('docs.team_procedure', '업무절차.md');
  var FORMS = cfg('docs.team_forms_dir', '양식/');
  var TEAM_LIST = cfg('docs.team_list', '문서목록.md');
  // [경로, 제목, 아이콘] 순서대로 걸어요. 없는 문서는 건너뛰어요.
  var COMMON = cfg('wiki.common_docs', []);
  // {head: '## 3.', title, h, note, icon} 업무 규칙 문서의 한 절을 양식 모음에 따로 걸어요
  var HANDOVER = cfg('wiki.handover', {});
  // gw/onboard.js 와 같은 표예요. 팀 이름에서 폴더 이름이 바로 나오지 않는 팀만 적어요.
  var ALIAS = cfg('org.team_dirs', {});
  var ROLE_ALIAS = cfg('org.title_aliases', {});
  var RANKS = cfg('org.ranks', [['본부장', '본부'], ['실장', '실'], ['팀장', '팀']]);
  var STATES = cfg('docs.state_names', { '초안': '기안', '확인됨': '검토 완료', '확정': '결재 완료', '낡음': '폐기' });
  // state_names 순서대로 기안·검토 완료·결재 완료·폐기 색을 써요
  var STATE = Object.keys(STATES).map(function (k, i) {
    return [new RegExp('^(' + reEsc(k) + '|' + reEsc(STATES[k]).replace(/\s+/g, '\\s*') + ')'), STATES[k], ['warn', 'wk-ok', 'run', 'off'][i] || 'warn'];
  });
  var CLIENT_EXTRA = cfg('hide.names', []).concat(cfg('hide.mask_words', [])).filter(Boolean);
  var CLIENT_DIR = cfg('hide.client_dir', '');
  var CLIENT_SKIP = cfg('hide.client_dir_skip', []);
  var CO = cfg('company.name', '');
  var WIKI = CO ? CO + ' 위키' : cfg('screens.wiki', '사내 위키');

  S.gw_wiki_page = 'home';
  S.gw_wiki_open = {};
  S.gw_wiki_q = '';
  S.gw_wiki_side = false;

  function docOf(p) { return (S.docIdx && S.docIdx[p]) || null; }
  function baseOf(name) {
    return String(name || '').replace(/(팀장|본부장|실장)$/, function (m) { return m === '본부장' ? '본부' : (m === '실장' ? '실' : ''); }).replace(/·/g, '');
  }
  function deptOf(name) { return String(name || '').replace(/장$/, ''); }
  function rankDept(role) {
    for (var i = 0; i < RANKS.length; i++) { var r = RANKS[i]; if (role.length > r[0].length && role.slice(-r[0].length) === r[0]) return role.slice(0, -r[0].length) + r[1]; }
    return '';
  }
  function norm(s) { return String(s || '').replace(/[\s·]/g, ''); }

  function clientNames() {
    var seen = {}, out = CLIENT_EXTRA.slice(), pre = CLIENT_DIR + '/';
    if (CLIENT_DIR) S.d.docs.list.forEach(function (d) {
      if (d.p.indexOf(pre) !== 0) return;
      var n = d.p.slice(pre.length).split('/');
      if (n.length > 1 && n[0] && CLIENT_SKIP.indexOf(n[0]) < 0 && !seen[n[0]]) { seen[n[0]] = 1; out.push(n[0]); }
    });
    return out.sort(function (a, b) { return b.length - a.length; });
  }
  function mask(s, cl) {
    s = String(s == null ? '' : s);
    (cl || []).forEach(function (c) { s = s.split(c).join('고객사'); });
    return s;
  }
  function plainTxt(s) { return String(s || '').replace(/\*\*|`/g, '').replace(/\n.*/g, '').trim(); }

  function teams() {
    var o = S.d.org, out = [], seen = {};
    function add(key, name) {
      if (!key || seen[key]) return;
      seen[key] = 1;
      var base = baseOf(name), al = ALIAS[base] || {};
      out.push({ key: key, name: name, dept: deptOf(name), base: base, dir: al.dir || base, al: al });
    }
    if (o && o.root) {
      (function walk(n) {
        if (n.key !== o.root.key && !/부$/.test(n.name) && n.plan !== '예정') add(n.key, n.name);
        (n.kids || []).forEach(walk);
      })(o.root);
      (o.unlisted || []).forEach(function (u) { add(u.key, u.name); });
    }
    (S.d.sessions || []).forEach(function (s) { add(s.key, s.title); });
    return out;
  }

  /* ── 페이지 트리 ── */
  function build() {
    var map = {}, byP = {}, list = [], cl = clientNames(), tm8 = teams();
    function node(id, o, parent) {
      if (map[id]) return null;
      o.id = id; o.kids = []; o.parent = parent ? parent.id : null; o.depth = parent ? parent.depth + 1 : 0;
      map[id] = o; list.push(o);
      if (parent) parent.kids.push(o);
      if (o.p && !byP[o.p]) byP[o.p] = id;
      return o;
    }
    function docNode(p, title, icon, parent, extra) {
      var d = docOf(p);
      if (!d) return null;
      var o = { kind: 'doc', p: p, title: title || mask(d.title, cl), icon: icon || 'doc' };
      if (extra) Object.keys(extra).forEach(function (k) { o[k] = extra[k]; });
      return node('d:' + p, o, parent);
    }
    var home = node('home', { kind: 'home', title: '위키 홈', icon: 'building' }, null);

    var start = node('s:start', { kind: 'group', title: '시작하기', icon: 'rocket', desc: '처음 온 직원이 먼저 읽는 페이지예요.' }, null);
    if (GW.onboard) node('onboard', { kind: 'onboard', title: '온보딩', icon: 'rocket' }, start);
    docNode(GLOSSARY, '사내 용어집', 'library', start);
    if (ORG_DOC) docNode(ORG_DOC, '조직도와 직급', 'org', start);

    var rules = node('s:rules', { kind: 'group', title: '회사 규정', icon: 'rules', desc: '회사 전체가 같이 지키는 규칙이에요.' }, null);
    if (S.d.rules) node('rules', { kind: 'rules', title: '사내 규정', icon: 'shield' }, rules);
    docNode(SYS_DOC, '업무분장 및 문서관리 규정', 'rules', rules);
    docNode(ROLE_DOC, '직무기술서(R&R)', 'person', rules);
    docNode(README, '팀 문서 규칙', 'doc', rules, { tpl: true });

    var proc = node('s:proc', { kind: 'group', title: '부서별 업무절차', icon: 'clipboard', desc: '부서마다 일을 받고, 하고, 넘기는 순서예요. 업무절차가 아직 없는 부서는 처음 낸 제안 문서를 걸어 뒀어요.', unit: '부서' }, null);
    tm8.forEach(function (t) {
      var pd = docOf(t.dir + '/' + PROC), pp = docOf(PROPOSAL_DIR + (t.al.prop || t.base) + '.md');
      var main = pd || pp;
      if (!main) return;
      var n = docNode(main.p, t.dept, 'people', proc, { dept: t.dept, tag: pd ? '' : '제안' });
      if (!n) return;
      if (pd && pp) docNode(pp.p, '처음 낸 제안', 'bulb', n, { dept: t.dept });
      var lp = t.al.list ? docOf(t.al.list) : (docOf(t.dir + '/' + TEAM_LIST) || docOf(t.dir + '/README.md'));
      if (lp) docNode(lp.p, '팀 문서 목록', 'library', n, { dept: t.dept });
    });

    var forms = node('s:forms', { kind: 'group', title: '양식 모음', icon: 'box', desc: '부서별 제출 양식과 인수인계서예요. 빈 양식이라 상태 표시는 하지 않아요.' }, null);
    if (HANDOVER.head && HANDOVER.title && docOf(SYS_DOC)) node('x:handover', { kind: 'sec', p: SYS_DOC, sec: HANDOVER.head, title: HANDOVER.title, icon: HANDOVER.icon || 'chat', h: HANDOVER.h || HANDOVER.title, note: HANDOVER.note || '' }, forms);
    var dirs = [], dirSeen = {};
    tm8.forEach(function (t) { if (!dirSeen[t.dir]) { dirSeen[t.dir] = 1; dirs.push({ dir: t.dir, dept: t.dept }); } });
    dirs.forEach(function (x) {
      var pre = x.dir + '/' + FORMS;
      var fl = S.d.docs.list.filter(function (d) { return d.p.indexOf(pre) === 0; });
      if (!fl.length) return;
      var readme = docOf(pre + 'README.md');
      var title = x.dept + ' 양식';
      var g = readme ? docNode(readme.p, title, 'box', forms, { dept: x.dept }) : node('f:' + x.dir, { kind: 'group', title: title, icon: 'box', dept: x.dept }, forms);
      if (!g) return;
      fl.filter(function (d) { return d.p !== pre + 'README.md'; })
        .sort(function (a, b) { return a.p.localeCompare(b.p, 'ko', { numeric: true }); })
        .forEach(function (d) { docNode(d.p, mask(d.title, cl), 'doc', g, { dept: x.dept, tpl: true }); });
    });

    var common = node('s:common', { kind: 'group', title: '공용 문서', icon: 'board', desc: '회사 전체가 같이 보는 현황과 공지예요.' }, null);
    COMMON.forEach(function (x) { if (Array.isArray(x) && x[0]) docNode(x[0], x[1] || '', x[2] || 'doc', common); });
    var notices = NOTICE_DIR ? S.d.docs.list.filter(function (d) { return d.p.indexOf(NOTICE_DIR) === 0; }).sort(function (a, b) { return b.mt - a.mt; }) : [];
    if (notices.length) {
      var ng = node('g:notice', { kind: 'group', title: '사내 공지', icon: 'megaphone', desc: '공지 폴더에 올라온 글이에요.' }, common);
      notices.forEach(function (d) { docNode(d.p, mask(d.title, cl), 'megaphone', ng); });
    }

    [start, rules, proc, forms, common].forEach(function (s) { if (!s.kids.length) { delete map[s.id]; list.splice(list.indexOf(s), 1); } });
    var roots = list.filter(function (n) { return n.depth === 0 && n.id !== 'home' && map[n.id]; });
    return { map: map, byP: byP, list: list, roots: roots, home: home, cl: cl, teams: tm8 };
  }

  function chain(T, id) { var out = [], n = T.map[id]; while (n) { out.unshift(n); n = n.parent ? T.map[n.parent] : null; } return out; }
  function isOpen(T, n) {
    var v = S.gw_wiki_open[n.id];
    if (v != null) return v;
    if (n.depth === 0) return true;
    return chain(T, S.gw_wiki_page).indexOf(n) >= 0;
  }
  function pages(T) { return T.list.filter(function (n) { return n.kind !== 'group' && n.kind !== 'home'; }).length; }

  /* ── 상태·부서·시각 ── */
  function stateOf(n) {
    if (n.kind !== 'doc' || n.tpl) return null;
    var d = docOf(n.p), s = plainTxt(d && d.props ? d.props['상태'] : '');
    if (!s) return null;
    for (var i = 0; i < STATE.length; i++) if (STATE[i][0].test(s)) return { t: STATE[i][1], c: STATE[i][2] };
    return null;
  }
  function badge(n) { var s = stateOf(n); return s ? '<span class="chip wk-st ' + s.c + '">' + esc(s.t) + '</span>' : ''; }
  function teamDept(T, role) {
    var k = norm(role).replace(/(팀장|본부장|실장)$/, ''), hit = '';
    T.teams.forEach(function (t) { if (!hit && (norm(t.base) === k || norm(t.dir) === k)) hit = t.dept; });
    return hit;
  }
  function authorOf(T, n) {
    var d = docOf(n.p);
    if (!d) return n.dept || '';
    var role = plainTxt(((d.props || {})['책임자·확인일'] || '')).split(/\s*[,·(/]\s*|\s+마지막/)[0].trim();
    if (!role || role.length > 14 || /YYYY|^[<(]|이름/.test(role)) role = plainTxt((d.listed && d.listed.owner) || '');
    if (role) {
      role = ROLE_ALIAS[role] || role;
      if (rankDept(role)) return rankDept(role);
      var td = teamDept(T, role);
      if (td) return td;
    }
    if (n.dept) return n.dept;
    var dir = d.p.split('/')[0];
    return d.p.indexOf('/') > 0 ? (teamDept(T, dir) || (ROLE_ALIAS[dir] ? rankDept(ROLE_ALIAS[dir]) : '')) : '';
  }
  function maxMt(T, n) {
    var m = 0;
    (function walk(x) { var d = x.p ? docOf(x.p) : null; if (d && d.mt > m) m = d.mt; x.kids.forEach(walk); })(n);
    return m;
  }
  function onboardMt() {
    var m = 0;
    [README, SYS_DOC, ROLE_DOC, GLOSSARY, ORG_DOC].forEach(function (p) { var d = p && docOf(p); if (d && d.mt > m) m = d.mt; });
    S.d.docs.list.forEach(function (d) { if ((d.p.indexOf('/' + PROC) >= 0 || d.p.indexOf('/' + FORMS) >= 0) && d.mt > m) m = d.mt; });
    return m;
  }

  /* ── 사이드바 ── */
  function chev(open) {
    return '<svg class="wk-cv' + (open ? ' open' : '') + '" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>';
  }
  function row(T, n) {
    var on = S.gw_wiki_page === n.id, open = n.kids.length && isOpen(T, n);
    var h = '<div class="wk-row' + (on ? ' on' : '') + (n.depth === 0 ? ' top' : '') + '" style="padding-left:' + (4 + n.depth * 14) + 'px">' +
      (n.kids.length ? '<button class="wk-tg" data-act="wk-tg" data-id="' + esc(n.id) + '" aria-label="' + esc(n.title) + (open ? ' 접기' : ' 펼치기') + '" aria-expanded="' + (open ? 'true' : 'false') + '">' + chev(open) + '</button>' : '<span class="wk-tg none"></span>') +
      '<button class="wk-lk" data-act="wk-go" data-id="' + esc(n.id) + '" title="' + esc(n.title) + '"><span class="wk-ic">' + svg(n.icon, 15) + '</span><span class="wk-tn">' + esc(n.title) + '</span>' + (n.tag ? '<em class="wk-tag">' + esc(n.tag) + '</em>' : '') + '</button></div>';
    if (open) n.kids.forEach(function (k) { h += row(T, k); });
    return h;
  }
  function treeHtml(T) {
    T = T || build();
    var ws = words(S.gw_wiki_q);
    if (ws.length) {
      var hits = T.list.filter(function (n) {
        var d = n.p ? docOf(n.p) : null;
        return n.kind !== 'home' && has(n.title + ' ' + (d ? mask(d.title, T.cl) + ' ' + d.p : '') + ' ' + chain(T, n.id).map(function (x) { return x.title; }).join(' '), ws);
      });
      if (!hits.length) return '<div class="wk-none">맞는 페이지가 없어요.</div>';
      return '<div class="wk-sec">찾은 페이지 ' + hits.length + '개</div>' + hits.map(function (n) {
        var path = chain(T, n.id).slice(0, -1).map(function (x) { return x.title; }).join(' / ');
        return '<button class="wk-hit' + (S.gw_wiki_page === n.id ? ' on' : '') + '" data-act="wk-go" data-id="' + esc(n.id) + '"><span class="wk-ic">' + svg(n.icon, 15) + '</span><span class="wk-hb"><b>' + escMark(n.title, ws) + '</b><small>' + esc(path || '위키') + '</small></span></button>';
      }).join('');
    }
    var h = '<div class="wk-row' + (S.gw_wiki_page === 'home' ? ' on' : '') + ' top" style="padding-left:4px"><span class="wk-tg none"></span><button class="wk-lk" data-act="wk-go" data-id="home"><span class="wk-ic">' + svg('building', 15) + '</span><span class="wk-tn">위키 홈</span></button></div>';
    h += '<div class="wk-sec">페이지</div>';
    T.roots.forEach(function (n) { h += row(T, n); });
    return h;
  }

  /* ── 오른쪽 페이지 ── */
  function crumb(T, n) {
    var c = chain(T, n.id), h = '<button data-act="wk-go" data-id="home">위키</button>';
    c.forEach(function (x, i) {
      if (x.id === 'home') return;
      h += '<span class="wk-sep">/</span>' + (i === c.length - 1 ? '<span class="wk-cur">' + esc(x.title) + '</span>' : '<button data-act="wk-go" data-id="' + esc(x.id) + '">' + esc(x.title) + '</button>');
    });
    return '<nav class="wk-crumb" aria-label="위치">' + h + '</nav>';
  }
  function loc(h) { return String(h).replace(/data-act="doc"/g, 'data-act="wk-doc"'); }
  function meta(parts) { return '<div class="wk-meta">' + parts.filter(Boolean).join('<span class="wk-dot">·</span>') + '</div>'; }
  function head(n, title, metaHtml) {
    return '<header class="wk-ph"><span class="wk-pi">' + svg(n.icon, 30, 'var(--accent)') + '</span><h1>' + esc(title) + '</h1>' + metaHtml + '</header>';
  }
  function kidRow(T, k) {
    var d = k.p ? docOf(k.p) : null, mt = d ? d.mt : maxMt(T, k), who = k.kind === 'doc' ? authorOf(T, k) : '';
    var sub = k.kind === 'group' ? '하위 페이지 ' + k.kids.length + '개' : (k.kind === 'onboard' ? '부서별 첫날 읽을 문서' : (k.kind === 'rules' ? '규칙 파일과 내부통제' : (d ? mask(d.title, T.cl) : '')));
    return '<button class="wk-kid" data-act="wk-go" data-id="' + esc(k.id) + '"><span class="wk-ic">' + svg(k.icon, 17) + '</span><span class="wk-kb"><b>' + esc(k.title) + (k.tag ? '<em class="wk-tag">' + esc(k.tag) + '</em>' : '') + '</b><small>' + esc(cut(sub, 70)) + '</small></span>' +
      '<span class="wk-kr">' + badge(k) + (who ? '<small>' + esc(who) + '</small>' : '') + (mt ? '<small>' + esc(ago(mt)) + '</small>' : '') + '</span></button>';
  }
  function kidsBlock(T, n, label) {
    if (!n.kids.length) return '';
    return '<section class="wk-kids"><h2 class="wk-h2">' + esc(label || '하위 페이지') + '</h2>' + n.kids.map(function (k) { return kidRow(T, k); }).join('') + '</section>';
  }

  function bodyOf(T, n) {
    var d = docOf(n.p), b = S.bodies[n.p];
    if (!b) return empty(S.snap ? '이 저장본에는 이 글의 본문이 들어 있지 않아요.' : '글을 읽는 중이에요.');
    if (b.err) return empty(b.err);
    var lines = String(b.body).replace(/\r/g, '').split('\n');
    if (n.kind === 'sec') {
      var s = -1, e = lines.length;
      lines.forEach(function (l, i) { if (s < 0 && l.indexOf(n.sec) === 0) s = i; else if (s >= 0 && e === lines.length && i > s && /^##\s/.test(l)) e = i; });
      if (s >= 0) lines = lines.slice(s + 1, e);
      return '<div class="mdb wk-md">' + loc(mdRender(mask(lines.join('\n'), T.cl), n.p)) + '</div>';
    }
    var skip = {}, first = true;
    if (!n.tpl) (d.skip || []).forEach(function (i) { skip[i] = 1; });
    var body = lines.filter(function (l, i) { if (skip[i]) return false; if (first && /^#\s+/.test(l) && i < 40) { first = false; return false; } return true; }).join('\n');
    return '<div class="mdb wk-md">' + loc(mdRender(mask(body, T.cl), n.p)) + '</div>';
  }
  function propsBlock(T, n) {
    var d = docOf(n.p), pr = d.props || {};
    if (n.tpl) return '';
    var h = '';
    if (pr['결론']) h += '<div class="wk-call"><span class="wk-ci">' + svg('bulb', 18, 'var(--accent)') + '</span><div>' + loc(inline(mask(pr['결론'], T.cl), n.p)).replace(/\n/g, '<br>') + '</div></div>';
    var rows = [['결재 요청 사항', '대표가 정할 것'], ['상태', '상태'], ['책임자·확인일', '책임자·확인일'], ['출처 확인', '출처 확인']].filter(function (x) { return pr[x[1]]; });
    if (rows.length) {
      var key = 'wk:props';
      h += '<details class="wk-props"' + (S.det[key] ? ' open' : '') + ' data-det="' + key + '"><summary>문서 정보 ' + rows.length + '칸</summary><div class="wk-pl">' + rows.map(function (x) {
        return '<div class="wk-pr"><span>' + esc(x[0]) + '</span><div>' + loc(inline(mask(pr[x[1]], T.cl), n.p)).replace(/\n/g, '<br>') + '</div></div>';
      }).join('') + '</div></details>';
    }
    return h;
  }

  function docPageHtml(T, n) {
    var d = docOf(n.p);
    if (!d) return empty('이 문서를 찾지 못했어요. 왼쪽에서 다시 골라 주세요.');
    var who = authorOf(T, n);
    var title = n.kind === 'sec' ? n.h : mask(d.title, T.cl);
    var m = meta([
      esc(dt(d.mt)) + ' 고침',
      who ? '작성 ' + esc(who) : '<span class="wk-mute">작성 부서 기록 없음</span>',
      n.kind === 'sec' ? '' : badge(n),
      '<button class="wk-src" data-act="doc" data-p="' + esc(d.p) + '" title="자료실에서 열어요">' + esc(d.p) + '</button>'
    ]);
    var h = head(n, title, m);
    if (n.note) h += '<div class="wk-call soft"><span class="wk-ci">' + svg('rules', 18, 'var(--sub)') + '</span><div>' + esc(n.note) + '</div></div>';
    if (n.kind === 'doc') h += propsBlock(T, n);
    h += bodyOf(T, n);
    h += kidsBlock(T, n);
    return '<article class="wk-page">' + h + '</article>';
  }

  function groupPageHtml(T, n) {
    var mt = maxMt(T, n);
    var cnt = n.unit === '부서' ? n.kids.length + '부서' : '하위 페이지 ' + n.kids.length + '개';
    var h = head(n, n.title, meta([cnt, mt ? '최근 수정 ' + esc(dt(mt)) : '', n.dept ? '작성 ' + esc(n.dept) : '']));
    if (n.desc) h += '<p class="wk-lead">' + esc(n.desc) + '</p>';
    h += kidsBlock(T, n, '페이지');
    return '<article class="wk-page">' + h + '</article>';
  }

  function onboardPageHtml(T, n) {
    var mt = onboardMt();
    var h = head(n, '온보딩', meta(['부서 자료에서 바로 모아요', mt ? '근거 문서 최근 수정 ' + esc(dt(mt)) : '']));
    var inner = loc(GW.onboard.html()).replace(/data-act="view" data-id="rules"/g, 'data-act="wk-go" data-id="rules"');
    return '<article class="wk-page wide">' + h + '<div class="wk-embed">' + inner + '</div></article>';
  }
  function rulesPageHtml(T, n) {
    var c = S.d.rules.counts || {};
    var h = head(n, '사내 규정', meta(['규칙 파일 ' + (c.rules || 0) + '개', '내부통제 ' + (c.hooks || 0) + '개', '규칙 파일에서 바로 읽어요']));
    return '<article class="wk-page wide">' + h + '<div class="wk-embed">' + rulesHtml() + '</div></article>';
  }

  function homeHtml(T) {
    var n = T.home;
    var h = '<header class="wk-ph"><span class="wk-pi">' + svg('library', 30, 'var(--accent)') + '</span><h1>' + esc(WIKI) + '</h1>' + meta(['페이지 ' + pages(T) + '개', '실제 문서만 걸어요']) + '</header>';
    h += '<p class="wk-lead">' + esc(WIKI) + '에 오신 걸 환영해요. 회사 규정, 온보딩, 부서별 업무절차와 양식을 한곳에 모았어요.</p>';
    var picks = ['onboard', 'rules', 'd:' + GLOSSARY, 'd:' + SYS_DOC, 'd:' + ORG_DOC, 'd:' + ROLE_DOC].map(function (id) { return T.map[id]; }).filter(Boolean);
    var sub = { onboard: '부서를 고르면 첫날 읽을 문서가 나와요.', rules: '규칙 파일과 내부통제를 층별로 봐요.' };
    if (picks.length) h += '<h2 class="wk-h2">주요 페이지</h2><div class="wk-cards">' + picks.map(function (k) {
      var d = k.p ? docOf(k.p) : null;
      var line = sub[k.id] || (d && d.props && d.props['결론'] ? cut(plainTxt(mask(d.props['결론'], T.cl)), 64) : (d ? mask(d.title, T.cl) : ''));
      return '<button class="wk-card" data-act="wk-go" data-id="' + esc(k.id) + '"><span class="wk-ci2">' + svg(k.icon, 20, 'var(--accent)') + '</span><b>' + esc(k.title) + '</b><small>' + esc(line) + '</small>' + (badge(k) ? '<span class="wk-cb">' + badge(k) + '</span>' : '') + '</button>';
    }).join('') + '</div>';
    h += '<h2 class="wk-h2">페이지 묶음</h2><div class="wk-secs">' + T.roots.map(function (r) {
      return '<button class="wk-sc" data-act="wk-go" data-id="' + esc(r.id) + '"><span class="wk-ic">' + svg(r.icon, 17) + '</span><b>' + esc(r.title) + '</b><small>' + (r.unit === '부서' ? r.kids.length + '부서' : '페이지 ' + r.kids.length + '개') + '</small></button>';
    }).join('') + '</div>';
    var seen = {}, recent = T.list.filter(function (k) {
      if (k.kind !== 'doc' || seen[k.p]) return false;
      seen[k.p] = 1; return true;
    }).sort(function (a, b) { return docOf(b.p).mt - docOf(a.p).mt; }).slice(0, 8);
    if (recent.length) h += '<section class="wk-kids"><h2 class="wk-h2">최근 고친 페이지</h2>' + recent.map(function (k) { return kidRow(T, k); }).join('') + '</section>';
    return '<article class="wk-page">' + h + '</article>';
  }

  function pageHtml(T) {
    var n = T.map[S.gw_wiki_page];
    if (!n) { S.gw_wiki_page = 'home'; n = T.home; }
    if (n.kind === 'home') return homeHtml(T);
    if (n.kind === 'group') return groupPageHtml(T, n);
    if (n.kind === 'onboard') return GW.onboard ? onboardPageHtml(T, n) : empty('온보딩 화면을 읽지 못했어요.');
    if (n.kind === 'rules') return S.d.rules ? rulesPageHtml(T, n) : empty('규칙 파일을 읽지 못했어요.');
    return docPageHtml(T, n);
  }

  function html() {
    if (!S.d || !S.d.docs) return empty('읽는 중이에요.');
    var T = build(), n = T.map[S.gw_wiki_page] || T.home;
    var side = '<aside class="wk-side"><div class="wk-ws"><span class="wk-wi">' + svg('library', 16, '#fff') + '</span><b>' + esc(WIKI) + '</b>' +
      '<button class="wk-x" data-act="wk-side" aria-label="페이지 목록 닫기">' + svg('back', 18) + '</button></div>' +
      '<div class="wk-find">' + svg('search', 15, 'var(--sub)') + '<input data-in="gw_wiki_q" placeholder="페이지 찾기" value="' + esc(S.gw_wiki_q) + '" aria-label="위키 페이지 찾기"></div>' +
      '<div class="wk-tree scroll" id="wk-tree" data-keep="wk-tree">' + treeHtml(T) + '</div></aside>';
    var main = '<section class="wk-main" id="wk-main" data-keep="wk-main"><div class="wk-top"><button class="wk-menu" data-act="wk-side" aria-label="페이지 목록 열기">' + svg('library', 17) + '<span>페이지</span></button>' + (n.kind === 'home' ? '<nav class="wk-crumb"><span class="wk-cur">위키</span></nav>' : crumb(T, n)) + '</div>' + pageHtml(T) + '</section>';
    return '<div class="wk' + (S.gw_wiki_side ? ' side-open' : '') + '">' + side + main + '</div>';
  }

  function cur() { var T = build(); return T.map[S.gw_wiki_page] || null; }
  function sig() {
    var T = build(), n = T.map[S.gw_wiki_page] || T.home;
    var parts = [S.gw_wiki_page, S.gw_wiki_side, JSON.stringify(S.gw_wiki_open), Math.floor(S.d.now / 3600000)];
    T.list.forEach(function (x) { var d = x.p ? docOf(x.p) : null; parts.push(x.id + ':' + (d ? d.mt + ':' + plainTxt((d.props || {})['상태']) : '')); });
    if (n.kind === 'onboard' && GW.onboard && GW.onboard.sig) parts.push(GW.onboard.sig());
    if (n.kind === 'rules') parts.push(JSON.stringify(S.d.rules));
    return parts.join('|');
  }
  function top() { var el = typeof document !== 'undefined' && document.getElementById('wk-main'); if (el) el.scrollTop = 0; }
  function go(id) {
    var T = build();
    if (!T.map[id]) id = 'home';
    S.gw_wiki_page = id;
    S.gw_wiki_side = false;
    chain(T, id).forEach(function (x) { if (x.id !== id && x.kids.length) S.gw_wiki_open[x.id] = true; });
    render({ keep: true, bottom: false });
    top();
  }

  var TITLE_ = cfg('screens.wiki', '사내 위키');
  gwReg('wiki', {
    title: TITLE_,
    menu: cfg('menu.labels.wiki', cfg('screens.wiki', '위키')),
    icon: 'library',
    html: html,
    sig: sig,
    doc: function () {
      var n = cur();
      if (!n) return null;
      if (n.kind === 'doc' || n.kind === 'sec') return n.p;
      if (n.kind === 'onboard') return ROLE_DOC;
      return null;
    },
    act: {
      'wk-go': function (el) { go(el.getAttribute('data-id')); },
      'wk-tg': function (el) {
        var T = build(), id = el.getAttribute('data-id'), n = T.map[id];
        if (!n) return;
        S.gw_wiki_open[id] = !isOpen(T, n);
        render({ keep: true, bottom: false });
      },
      'wk-doc': function (el) {
        var p = el.getAttribute('data-p'), T = build();
        if (T.byP[p]) go(T.byP[p]);
        else openDoc(p);
      },
      'wk-side': function () { S.gw_wiki_side = !S.gw_wiki_side; render({ keep: true, bottom: false }); }
    }
  });

  if (typeof document !== 'undefined') document.addEventListener('input', function (e) {
    var t = e.target;
    if (!t || !t.getAttribute || t.getAttribute('data-in') !== 'gw_wiki_q') return;
    S.gw_wiki_q = t.value;
    var el = document.getElementById('wk-tree');
    if (el) { el.innerHTML = treeHtml(); el.scrollTop = 0; }
  });

  GW.wiki.tree = function () { return build(); };
})();
