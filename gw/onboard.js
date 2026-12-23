/* 온보딩: 신규 입사자가 첫날 읽을 문서를 부서별로 모아 보여 줘요. 근거: ../사내포털_회사처럼_조사.md 4.2 */
(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  var README = cfg('docs.readme', 'README.md');
  var ROLE_DOC = cfg('docs.role_doc', '운영/역할.md');
  var SYS_DOC = cfg('docs.workflow', '운영/문서_규칙.md');
  var RULE_DOCS = [README, SYS_DOC];
  var WORD_DOCS = [cfg('docs.glossary', '운영/용어집.md'), cfg('docs.org_chart', '')].filter(Boolean);
  var PROPOSAL_DIR = cfg('docs.proposal_dir', '보고/제안/');
  var PROC = cfg('docs.team_procedure', '업무절차.md');
  var FORMS = cfg('docs.team_forms_dir', '양식/');
  var TEAM_LIST = cfg('docs.team_list', '문서목록.md');
  // 팀 이름에서 폴더 이름이 바로 나오지 않는 팀만 적어요. 나머지는 이름에서 "팀장"을 떼고 "·"를 빼서 찾아요. {팀: {dir, list, prop}}
  var ALIAS = cfg('org.team_dirs', {});
  var STATUS = cfg('docs.state_names', { '초안': '기안', '확인됨': '검토 완료', '확정': '결재 완료', '낡음': '폐기' });
  // state_names 순서대로 기안·검토 완료·결재 완료·폐기 색을 써요
  var STATUS_CLS = {};
  Object.keys(STATUS).forEach(function (k, i) { STATUS_CLS[STATUS[k]] = ['warn', 'ob-ok', 'run', 'off'][i] || 'warn'; });
  // [{step: 1|3, group, icon, text, rule: true}] 첫날 칸 아래 붙는 안내예요. rule 이면 업무 규칙 문서를 여는 단추가 붙어요.
  var NOTES = cfg('onboard.notes', []);
  var CLIENT_DIR = cfg('hide.client_dir', '');
  var CLIENT_SKIP = cfg('hide.client_dir_skip', []);
  var HIDE_NAMES = cfg('hide.names', []).concat(cfg('hide.mask_words', [])).filter(Boolean);

  function docOf(p) { return S.docIdx[p] || null; }
  function baseOf(name) {
    return String(name || '').replace(/(팀장|본부장|실장)$/, function (m) { return m === '본부장' ? '본부' : (m === '실장' ? '실' : ''); }).replace(/·/g, '');
  }
  function gradeOf(name) { var m = /(팀장|본부장|실장)$/.exec(name || ''); return m ? m[1] : '팀장'; }
  function groupOf(name) { return /부$/.test(name) ? name : String(name).replace(/(본부|실)장$/, '$1'); }

  function clients() {
    var seen = {}, out = HIDE_NAMES.slice(), pre = CLIENT_DIR + '/';
    if (CLIENT_DIR) S.d.docs.list.forEach(function (d) {
      if (d.p.indexOf(pre) !== 0) return;
      var n = d.p.slice(pre.length).split('/');
      if (n.length > 1 && n[0] && CLIENT_SKIP.indexOf(n[0]) < 0 && !seen[n[0]]) { seen[n[0]] = 1; out.push(n[0]); }
    });
    return out.sort(function (a, b) { return b.length - a.length; });
  }
  function mask(s, cl) {
    s = plain(s);
    (cl || []).forEach(function (c) { s = s.split(c).join('고객사'); });
    return s.replace(/\s*\(예:\s*고객사\)/g, '');
  }

  function teams() {
    var o = S.d.org, out = [], seen = {};
    function add(n, group, boss) {
      if (!n.key || seen[n.key]) return;
      seen[n.key] = 1;
      out.push({ key: n.key, name: n.name, note: n.note || '', group: group, boss: boss });
    }
    if (o && o.root) {
      var ceo = { key: o.root.key, name: o.root.name, note: o.root.note };
      (function walk(n, group, boss) {
        var dept = /부$/.test(n.name);
        var isSeat = n.key !== o.root.key && !dept && n.plan !== '예정';
        if (isSeat) add(n, group, boss);
        var nextBoss = (isSeat || n.key === o.root.key) ? n : boss;
        n.kids.forEach(function (k) { walk(k, n.key === o.root.key ? groupOf(k.name) : group, nextBoss); });
      })(o.root, '', ceo);
      (o.unlisted || []).forEach(function (u) { add(u, '조직도에 아직 없음', null); });
    }
    S.d.sessions.forEach(function (s) { add({ key: s.key, name: s.title, note: '' }, '조직도에 아직 없음', null); });
    out.forEach(function (t) { t.files = filesOf(t); });
    return out;
  }

  function filesOf(t) {
    var base = baseOf(t.name), al = ALIAS[base] || {}, dir = al.dir || base;
    var proc = docOf(dir + '/' + PROC);
    var forms = S.d.docs.list.filter(function (d) { return d.p.indexOf(dir + '/' + FORMS) === 0; })
      .sort(function (a, b) {
        var ra = /\/README\.md$/.test(a.p), rb = /\/README\.md$/.test(b.p);
        if (ra !== rb) return ra ? -1 : 1;
        return a.p.localeCompare(b.p, 'ko', { numeric: true });
      });
    var list = al.list ? docOf(al.list) : (docOf(dir + '/' + TEAM_LIST) || docOf(dir + '/README.md'));
    var prop = docOf(PROPOSAL_DIR + (al.prop || base) + '.md');
    return {
      proc: proc,
      forms: forms,
      formCount: forms.filter(function (d) { return !/\/README\.md$/.test(d.p); }).length,
      list: list,
      prop: prop
    };
  }

  function roleRows() {
    var b = S.bodies[ROLE_DOC];
    if (!b || b.err || !b.body) return null;
    var lines = b.body.split('\n'), head = null, rows = {};
    lines.forEach(function (l) {
      if (!/^\|/.test(l)) { head = null; return; }
      var cells = l.replace(/^\|/, '').replace(/\|\s*$/, '').split('|').map(function (c) { return c.trim(); });
      if (/^-{3,}/.test(cells[0])) return;
      if (!head) { head = cells; return; }
      if (head[0] !== '세션') return;
      var name = cells[0].replace(/\(.*\)$/, '').trim(), row = {};
      head.forEach(function (h, i) { row[h] = cells[i] || ''; });
      rows[name] = row;
    });
    return rows;
  }

  function statusChip(d) {
    var s = String((d.props || {})['상태'] || '').trim();
    if (!s) return '';
    var w = s.split(/[\s.,/(]/)[0];
    var label = STATUS[w] || w;
    var cls = STATUS_CLS[label] || 'warn';
    return '<span class="chip ' + cls + '">' + esc(cut(label, 8)) + '</span>';
  }
  function docRow(d, opt) {
    opt = opt || {};
    var concl = opt.concl && !opt.noProps ? mask((d.props || {})['결론'] || '', opt.cl) : '';
    return '<button class="ob-doc" data-act="doc" data-p="' + esc(d.p) + '" title="' + esc(d.p) + '">' +
      '<span class="ob-di">' + svg(opt.icon || 'doc', 16) + '</span>' +
      '<span class="ob-db"><span class="ob-dt">' + (opt.tag ? '<em>' + esc(opt.tag) + '</em>' : '') + esc(mask(d.title, opt.cl)) + '</span>' +
      (concl ? '<span class="ob-dc">' + esc(cut(concl, 110)) + '</span>' : '<span class="ob-dp">' + esc(d.p) + '</span>') + '</span>' +
      '<span class="ob-dr">' + (opt.noProps ? '' : statusChip(d)) + '<small>' + mdd(d.mt) + ' 고침</small></span></button>';
  }
  function notes(no, t) {
    var sys = docOf(SYS_DOC);
    return NOTES.filter(function (x) { return x && x.text && (x.step || 1) === no && (!x.group || x.group === t.group); }).map(function (x) {
      return '<div class="ob-plain">' + svg(x.icon || 'bulb', 15) + '<span>' + inline(x.text, SYS_DOC) + '</span>' + (x.rule && sys ? '<button class="link" data-act="doc" data-p="' + esc(sys.p) + '">규정 열기</button>' : '') + '</div>';
    }).join('');
  }
  function none(t) { return '<div class="ob-none">' + svg('doc', 15) + '<span>' + esc(t) + '</span></div>'; }

  function step(no, title, sub, body, count) {
    return '<li class="ob-st"><span class="ob-no">' + no + '</span><div class="ob-sb"><div class="ob-sh"><b>' + esc(title) + '</b>' +
      (count != null ? '<span class="ob-cnt">읽을 문서 ' + count + '건</span>' : '') + '</div><p>' + esc(sub) + '</p><div class="ob-docs">' + body + '</div></div></li>';
  }

  function picker(list, cur) {
    var groups = [], by = {};
    list.forEach(function (t) { if (!by[t.group]) { by[t.group] = []; groups.push(t.group); } by[t.group].push(t); });
    return '<div class="ob-pick">' + groups.map(function (g) {
      return '<div class="ob-pg"><span class="ob-pl">' + esc(g || '부서') + '</span><div class="ob-pc">' + by[g].map(function (t) {
        return '<button class="ob-chip' + (t.key === cur ? ' on' : '') + '" data-act="ob-team" data-id="' + esc(t.key) + '">' + esc(t.name) + '</button>';
      }).join('') + '</div></div>';
    }).join('') + '</div>';
  }

  function seatCard(t, role, cl) {
    var s = null;
    S.d.sessions.forEach(function (x) { if (x.key === t.key) s = x; });
    var mates = s ? s.team.filter(function (a) { return a.run; }).length : 0;
    var h = '<aside class="ob-seat"><div class="ob-me">' + av(t.key, 46) + '<div><b>' + esc(t.name) + '</b><span>' + esc(t.group || '부서') + ' · ' + esc(gradeOf(t.name)) + '</span></div>' +
      (s ? '<span class="chip ' + (s.alive ? 'run' : 'off') + '">' + (s.alive ? '근무 중' : '대기') + '</span>' : '') + '</div>';
    if (t.note) h += '<p class="ob-duty">' + esc(mask(t.note, cl)) + '</p>';
    h += '<div class="ob-kv"><span>담당 사수</span>' + (t.boss ? '<div class="ob-boss">' + av(t.boss.key, 30) + '<div><b>' + esc(t.boss.name) + '</b>' + (t.boss.note ? '<small>' + esc(cut(mask(t.boss.note, cl), 60)) + '</small>' : '') + '</div></div>' : '<div class="ob-na">조직도에 아직 자리가 없어요.</div>') + '</div>';
    if (role) {
      h += '<div class="ob-kv"><span>일을 받는 곳</span><div>' + esc(mask(role['지시를 받는 곳'], cl) || '-') + '</div></div>';
      h += '<div class="ob-kv"><span>보고하는 곳</span><div>' + esc(mask(role['보고하는 곳'], cl) || '-') + '</div></div>';
    }
    h += '<div class="ob-kv"><span>팀원</span><div>' + (mates ? '지금 ' + mates + '명이 일하고 있어요.' : '지금 일하는 팀원이 없어요.') + '</div></div>';
    h += '<button class="ob-org" data-act="view" data-id="org">' + svg('org', 15) + '조직도에서 보기</button>';
    return h + '</aside>';
  }

  function firstDay(t, roles, cl) {
    var f = t.files, n = 0, h = '';
    function rows(list, opt) { n += list.length; return list.map(function (d) { return docRow(d, opt); }).join(''); }
    function docs(ps) { return ps.map(docOf).filter(Boolean); }

    // README.md 머리 다섯 줄은 다른 문서가 따라 쓸 틀이라 결론·상태로 읽지 않아요.
    var rules = docs(RULE_DOCS).map(function (d) { n++; return docRow(d, { icon: 'rules', concl: true, cl: cl, noProps: d.p === README }); }).join('');
    var rc = S.d.rules && S.d.rules.counts ? S.d.rules.counts.rules : 0;
    rules += '<button class="ob-doc ob-link" data-act="view" data-id="rules"><span class="ob-di">' + svg('shield', 16) + '</span><span class="ob-db"><span class="ob-dt">CLAUDE.md · AGENTS.md' + (rc > 2 ? ' 외 규칙 파일 ' + (rc - 2) + '개' : '') + '</span><span class="ob-dp">사내 규정 화면에서 층별로 읽어요</span></span><span class="ob-dr"><small>규정 보기</small></span></button>';
    rules += notes(1, t);
    h += step(1, '회사 규칙 읽기', '일하는 방식과 문서 쓰는 법이에요. 모든 부서가 같이 읽어요.', rules);

    var proc = '';
    if (f.proc) proc += rows([f.proc], { icon: 'clipboard', concl: true, cl: cl, tag: '업무절차' });
    else proc += none('아직 이 팀 업무절차 문서가 없어요.');
    if (!f.proc && f.prop) proc += rows([f.prop], { icon: 'clipboard', cl: cl, tag: '참고' });
    if (f.list) proc += rows([f.list], { icon: 'library', cl: cl, tag: '팀 문서' });
    h += step(2, '내 팀 업무절차', '우리 팀이 일을 받고, 하고, 넘기는 순서예요.', proc);

    var forms = '';
    if (f.forms.length) forms += rows(f.forms, { icon: 'box', cl: cl, noProps: true });
    else forms += none('아직 이 팀 제출 양식이 없어요.');
    forms += notes(3, t);
    h += step(3, '제출 양식', f.formCount ? '이 팀이 내는 문서의 빈 양식 ' + f.formCount + '종이에요.' : '이 팀이 내는 문서의 빈 양식이에요.', forms);

    var rd = docOf(ROLE_DOC), role = roles ? roles[t.name] : null, rb = S.bodies[ROLE_DOC], body = '';
    if (rd) body += rows([rd], { icon: 'person', cl: cl, tag: '' });
    if (role) {
      body += '<div class="ob-role">' + [['맡는 일', '맡는 일'], ['맡지 않는 일', '맡지 않는 일']].map(function (x) {
        return '<div><span>' + x[0] + '</span><p>' + esc(mask(role[x[1]], cl) || '-') + '</p></div>';
      }).join('') + '</div>';
    } else if (rb && rb.err) body += none(rb.err);
    else if (roles) body += none('직무기술서에 아직 이 팀 줄이 없어요.');
    else if (rd) body += '<div class="ob-plain ob-wait">직무기술서를 읽는 중이에요.</div>';
    if (!rd) body = none('직무기술서 문서를 찾지 못했어요.');
    h += step(4, '역할 확인', '내가 맡는 일과 맡지 않는 일이에요.', body);

    var words = rows(docs(WORD_DOCS), { icon: 'library', concl: true, cl: cl });
    h += step(5, '사내 용어와 조직도', '문서와 메시지에 쓰는 업무용어, 부서와 보고 줄이에요.', words || none('용어집과 조직도 문서를 찾지 못했어요.'));

    return { html: h, n: n };
  }

  function overview(list, roles, cur) {
    return '<section class="ob-tbl"><h2 class="sec">부서별 준비 현황<small>업무절차·양식이 있는 부서와 아직 없는 부서예요</small></h2><div class="ob-tw"><table><thead><tr><th>부서</th><th>소속</th><th>담당 사수</th><th>업무절차</th><th>제출 양식</th><th>직무기술서</th></tr></thead><tbody>' +
      list.map(function (t) {
        var f = t.files, r = roles ? (roles[t.name] ? '<span class="chip run">있음</span>' : '<span class="chip off">없음</span>') : '<span class="ob-na">-</span>';
        return '<tr class="' + (t.key === cur ? 'on' : '') + '" data-act="ob-pick" data-id="' + esc(t.key) + '"><td><span class="ob-tn">' + av(t.key, 24) + esc(t.name) + '</span></td><td>' + esc(t.group || '-') + '</td><td>' + esc(t.boss ? t.boss.name : '-') + '</td><td>' +
          (f.proc ? '<span class="chip run">있음</span>' : '<span class="chip off">없음</span>') + '</td><td>' +
          (f.formCount ? '<span class="chip run">' + f.formCount + '종</span>' : '<span class="chip off">없음</span>') + '</td><td>' + r + '</td></tr>';
      }).join('') + '</tbody></table></div></section>';
  }

  function html() {
    var list = teams();
    if (!list.length) return empty('부서 자료를 읽지 못했어요.');
    var cur = S.gw_onboard_team, t = null;
    list.forEach(function (x) { if (x.key === cur) t = x; });
    if (!t) { t = list[0]; S.gw_onboard_team = t.key; }
    var cl = clients(), roles = roleRows(), day = firstDay(t, roles, cl);
    var withProc = list.filter(function (x) { return x.files.proc; }).length;
    var formTotal = 0;
    list.forEach(function (x) { formTotal += x.files.formCount; });

    var h = '<div class="pad ob">';
    h += '<div class="hero ob-hero"><h1>입사를 환영해요</h1><p>부서를 고르면 그 팀의 업무절차, 제출 양식, 담당 사수가 바뀌어요. 첫날은 아래 다섯 칸을 위에서부터 읽어요.</p><div class="nums">' +
      [[list.length + '부서', '전체 부서'], [withProc + '부서', '업무절차가 있는 부서'], [formTotal + '종', '팀별 제출 양식'], [day.n + '건', t.name + ' 첫날 읽을 문서']].map(function (x) {
        return '<div><b>' + x[0] + '</b><span>' + esc(x[1]) + '</span></div>';
      }).join('') + '</div></div>';
    h += picker(list, t.key);
    h += '<div class="ob-grid"><section class="ob-card"><header class="ob-ch">' + svg('rocket', 20, 'var(--accent)') + '<div><b>입사 첫날</b><span>' + esc(t.name) + ' 기준이에요</span></div></header><ol class="ob-steps">' + day.html + '</ol>' +
      '<div class="ob-foot">읽은 기록은 아직 모으지 않아서 완료 표시는 하지 않아요.</div></section>' + seatCard(t, roles ? roles[t.name] : null, cl) + '</div>';
    h += overview(list, roles, t.key);
    return h + '</div>';
  }

  function sig() {
    var list = teams(), parts = [S.gw_onboard_team || '', S.d.docs.list.length, S.d.org ? S.d.org.mt : 0];
    list.forEach(function (t) {
      var f = t.files, s = null;
      S.d.sessions.forEach(function (x) { if (x.key === t.key) s = x; });
      parts.push(t.key + ':' + (f.proc ? f.proc.mt : 0) + ':' + f.forms.map(function (d) { return d.mt; }).join(',') + ':' + (f.list ? f.list.mt : 0) + ':' + (s && s.alive ? 1 : 0) + ':' + (s ? s.team.filter(function (a) { return a.run; }).length : 0));
    });
    var rd = docOf(ROLE_DOC);
    parts.push(rd ? rd.mt : 0);
    return parts.join('|');
  }

  var TITLE_ = cfg('screens.onboard', '온보딩');
  gwReg('onboard', {
    title: TITLE_,
    menu: cfg('menu.labels.onboard', TITLE_),
    icon: 'rocket',
    html: html,
    sig: sig,
    doc: function () { return ROLE_DOC; },
    act: {
      'ob-team': function (el) { S.gw_onboard_team = el.getAttribute('data-id'); render({ keep: true }); },
      'ob-pick': function (el) {
        S.gw_onboard_team = el.getAttribute('data-id');
        render({ bottom: false });
        var v = document.getElementById('view');
        if (v) v.scrollTop = 0;
      }
    }
  });
})();
