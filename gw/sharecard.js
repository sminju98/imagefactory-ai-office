/* 오늘의 사무실 카드 — 사무실 탭 구석 버튼을 누르면 오늘 하루를 세로 카드(1080×1920) 한 장으로 그려 PNG로 저장해요.
   숫자는 모두 /api/data(S.d)에서 셈해요. 일한 직원은 출근부(attend.js)의 gwWorkers 를 같이 써요, 토큰은 S.d.sessions[].use[날짜][0],
   회의 수는 S.d.office.cal[날짜].meet(그날 고친 회의록), 그림은 사무실 SVG에서 글자·말풍선·이미지를 뺀 것이에요.
   근거 기획: ../사무실화면_일반인반응_흥행요소.md 3절 2번. */
(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  // 출처 표시는 회사 이름을 바꿔도 남는 고정값이라 CFG.credit 만 읽어요.
  var SC_BRAND = cfg('credit', '');
  var SC_TEXT = {
    title: '오늘의 사무실',
    button: '오늘의 사무실 카드',
    panelTitle: '오늘의 사무실 카드',
    save: 'PNG로 저장',
    close: '닫기',
    note: '작업 내용과 말풍선 글은 카드에 넣지 않았어요.',
    file: '오늘의사무실'
  };
  var SC_W = 1080, SC_H = 1920;
  var SC_FONT = '"Apple SD Gothic Neo","Pretendard","Noto Sans KR","Malgun Gothic",sans-serif';
  var SC_COL = { bg: '#12141C', panel: '#1C1F2B', line: '#2B3147', ink: '#FFFDF4', sub: '#A3A9BA', hi: '#FFD60A', ac: '#7C8CFF' };
  var RANKS = cfg('org.ranks', [['본부장', '본부'], ['실장', '실'], ['팀장', '팀']]);

  function company() { return cfg('company.name', ''); }
  function accounts() {
    return [['Instagram', cfg('ceo.accounts.instagram', '')], ['Threads', cfg('ceo.accounts.threads', '')]]
      .filter(function (x) { return x[1]; }).map(function (x) { return x[0] + ' ' + x[1]; }).join('   ·   ');
  }
  function dayStart(now) { var d = new Date(now); d.setHours(0, 0, 0, 0); return d.getTime(); }
  function dkey(ms) { var t = new Date(ms); return t.getFullYear() + '-' + pad2(t.getMonth() + 1) + '-' + pad2(t.getDate()); }
  function hm(ms) { var d = new Date(ms); return pad2(d.getHours()) + ':' + pad2(d.getMinutes()); }
  function tokFmt(n) { if (!n) return '0'; if (n >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, '') + '억'; if (n >= 1e4) return Math.round(n / 1e4).toLocaleString() + '만'; return n.toLocaleString(); }

  function orgNames() {
    var out = {}, o = S.d.org;
    function walk(n) { out[n.key] = n.name; (n.kids || []).forEach(walk); }
    if (o && o.root) walk(o.root);
    return out;
  }
  function deptOf(name) {
    for (var i = 0; i < RANKS.length; i++) {
      var r = RANKS[i];
      if (name.length > r[0].length && name.slice(-r[0].length) === r[0]) return name.slice(0, -r[0].length) + r[1];
    }
    return name;
  }
  // 직원 수는 출근부(attend.js)의 gwWorkers 로 셈해요: 부서 + 팀원 실행 하나 + 외주 작업 하나.
  function stats() {
    var d = S.d, now = d.now, a = dayStart(now), e = new Date(a), key = dkey(a), mt = gwMsgTimes(), names = orgNames(), top = null, late = null;
    e.setDate(e.getDate() + 1);
    var wk = gwWorkers(a, e.getTime());
    d.sessions.forEach(function (s) {
      var pts = gwDayPts(s, a, e.getTime(), mt).pts, head = names[s.key] || s.title || nm(s.key);
      if (pts.length) {
        var last = pts[pts.length - 1];
        if (!late || last > late.t) late = { key: s.key, name: head, t: last, busy: isBusy(s) };
      }
      var u = s.use && s.use[key], tk = u ? u[0] : 0;
      if (tk > 0 && (!top || tk > top.tok)) top = { key: s.key, name: deptOf(head), tok: tk };
    });
    var cal = d.office && d.office.cal && d.office.cal[key];
    return { now: now, a: a, staff: wk.total, depts: wk.depts, mates: wk.mates, vendor: wk.vendor, top: top, late: late, meets: cal ? cal.meet.length : 0 };
  }

  // 사무실 SVG를 복제해 글자·말풍선·누름 칸·이미지를 빼고 캐릭터 그림만 남겨요.
  function sceneSrc() {
    var src = document.querySelector('#of-stage svg.of-svg');
    if (!src) return null;
    var c = src.cloneNode(true);
    ['#of-say', '#of-hits', '.of-o', 'text', 'image', 'foreignObject', 'title'].forEach(function (q) {
      Array.prototype.forEach.call(c.querySelectorAll(q), function (el) { if (el.parentNode) el.parentNode.removeChild(el); });
    });
    Array.prototype.forEach.call(c.querySelectorAll('.of-st'), function (g) {
      g.removeAttribute('style');
      g.setAttribute('transform', 'translate(' + (+g.getAttribute('data-x')) + ',' + (+g.getAttribute('data-y')) + ')');
    });
    c.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    c.setAttribute('width', OFW * 2);
    c.setAttribute('height', OFH * 2);
    c.removeAttribute('class');
    return new XMLSerializer().serializeToString(c);
  }
  function loadScene(cb) {
    var s = sceneSrc();
    if (!s) return cb(null);
    var img = new Image(), url = URL.createObjectURL(new Blob([s], { type: 'image/svg+xml;charset=utf-8' }));
    img.onload = function () { URL.revokeObjectURL(url); cb(img); };
    img.onerror = function () { URL.revokeObjectURL(url); cb(null); };
    img.src = url;
  }

  function font(px, w) { return (w || 700) + ' ' + px + 'px ' + SC_FONT; }
  function fit(ctx, s, maxW, px, min, w) {
    for (var p = px; p >= min; p -= 2) { ctx.font = font(p, w); if (ctx.measureText(s).width <= maxW) return s; }
    ctx.font = font(min, w);
    while (s.length > 1 && ctx.measureText(s + '…').width > maxW) s = s.slice(0, -1);
    return s + '…';
  }
  function rrect(ctx, x, y, w, h, r) { ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath(); }

  // 사무실 그림이 없을 때는 부서 색 머리 아이콘을 늘어놓아요(얼굴 없이 색 블록과 아이콘 자리만).
  function drawHeads(ctx, x, y, w, h) {
    var keys = S.d.sessions.map(function (s) { return s.key; }).slice(0, 24), n = keys.length || 1, cols = Math.min(6, n), rows = Math.ceil(n / cols), cell = Math.min(w / cols, h / rows), sz = cell * 0.62;
    keys.forEach(function (k, i) {
      var cx = x + (w - cols * cell) / 2 + (i % cols + 0.5) * cell, cy = y + (h - rows * cell) / 2 + (Math.floor(i / cols) + 0.5) * cell;
      ctx.fillStyle = P(k).c; rrect(ctx, cx - sz / 2, cy - sz / 2, sz, sz, sz * 0.18); ctx.fill();
      ctx.fillStyle = 'rgba(255,255,255,.85)'; ctx.fillRect(cx - sz * 0.18, cy - sz * 0.18, sz * 0.36, sz * 0.36);
    });
  }

  function draw(cv, img, st) {
    var T = SC_TEXT, ctx = cv.getContext('2d'), M = 64, CW = SC_W - M * 2;
    cv.width = SC_W; cv.height = SC_H;
    ctx.fillStyle = SC_COL.bg; ctx.fillRect(0, 0, SC_W, SC_H);
    ctx.textBaseline = 'alphabetic'; ctx.textAlign = 'left';

    ctx.fillStyle = SC_COL.hi; ctx.fillRect(M, 150, 72, 12);
    if (company()) { ctx.fillStyle = SC_COL.ink; ctx.fillText(fit(ctx, company(), CW - 96, 34, 24, 700), M + 96, 168); }
    ctx.fillStyle = SC_COL.ink; ctx.fillText(fit(ctx, T.title, CW, 104, 60, 800), M, 300);
    ctx.fillStyle = SC_COL.sub; ctx.font = font(38, 500); ctx.fillText(dlabel(st.a) + ' · ' + hm(st.now) + ' 기준', M, 366);

    var iy = 420, ih = Math.round(CW * OFH / OFW);
    ctx.fillStyle = '#2B3147'; ctx.fillRect(M - 6, iy - 6, CW + 12, ih + 12);
    ctx.fillStyle = '#1B1D2A'; ctx.fillRect(M, iy, CW, ih);
    if (img) { ctx.imageSmoothingEnabled = false; ctx.drawImage(img, M, iy, CW, ih); ctx.imageSmoothingEnabled = true; }
    else drawHeads(ctx, M + 20, iy + 20, CW - 40, ih - 40);

    var late = st.late, top = st.top;
    var boxes = [
      { k: '일한 직원', v: st.staff + '명', s: '부서 ' + st.depts + ' · 팀원 ' + st.mates + ' · 외주 ' + st.vendor },
      { k: '토큰 1위 부서', v: top ? top.name : '-', s: top ? tokFmt(top.tok) + ' 토큰' : '아직 기록이 없어요' },
      { k: '가장 늦게까지 일한 팀장', v: late ? late.name : '-', s: late ? (late.busy ? '지금도 일하는 중이에요' : hm(late.t) + '까지 일했어요') : '아직 기록이 없어요' },
      { k: '오늘 회의', v: st.meets + '건', s: '회의록 기준이에요' }
    ];
    var gy = iy + ih + 56, gap = 24, bW = (CW - gap) / 2, bH = 300;
    boxes.forEach(function (b, i) {
      var x = M + (i % 2) * (bW + gap), y = gy + Math.floor(i / 2) * (bH + gap), pad = 36, w = bW - pad * 2;
      ctx.fillStyle = SC_COL.panel; rrect(ctx, x, y, bW, bH, 24); ctx.fill();
      ctx.strokeStyle = SC_COL.line; ctx.lineWidth = 2; ctx.stroke();
      ctx.fillStyle = i === 0 ? SC_COL.hi : SC_COL.ac; ctx.fillRect(x + pad, y + 44, 10, 34);
      ctx.fillStyle = SC_COL.sub; ctx.fillText(fit(ctx, b.k, w - 24, 32, 22, 600), x + pad + 24, y + 72);
      ctx.fillStyle = SC_COL.ink; ctx.fillText(fit(ctx, b.v, w, 76, 40, 800), x + pad, y + 182);
      ctx.fillStyle = SC_COL.sub; ctx.fillText(fit(ctx, b.s, w, 30, 22, 500), x + pad, y + 250);
    });

    ctx.textAlign = 'center'; ctx.fillStyle = SC_COL.sub;
    var acc = accounts();
    if (acc) ctx.fillText(fit(ctx, acc, CW, 26, 20, 500), SC_W / 2, SC_H - 118);
    ctx.fillStyle = SC_COL.sub;
    if (SC_BRAND) { ctx.font = font(30, 600); ctx.fillText(SC_BRAND, SC_W / 2, SC_H - 64); }
    ctx.textAlign = 'left';
  }

  function close() { var el = document.getElementById('sc-dim'); if (el) el.parentNode.removeChild(el); }
  function open() {
    if (!S.d) return;
    close();
    var T = SC_TEXT, st = stats(), dim = document.createElement('div');
    dim.id = 'sc-dim'; dim.className = 'sc-dim';
    dim.innerHTML = '<div class="sc-pan" role="dialog" aria-label="' + esc(T.panelTitle) + '"><div class="sc-hd"><b>' + esc(T.panelTitle) + '</b>' +
      '<button class="sc-x" data-act="sc-close" aria-label="' + esc(T.close) + '">' + '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>' + '</button></div>' +
      '<div class="sc-prev"><canvas id="sc-cv" width="' + SC_W + '" height="' + SC_H + '"></canvas></div>' +
      '<p class="sc-note">' + esc(T.note) + '</p><div class="sc-ft"><button class="sc-b" data-act="sc-close">' + esc(T.close) + '</button>' +
      '<button class="sc-b on" data-act="sc-save" id="sc-save" disabled>' + '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>' + '<span>' + esc(T.save) + '</span></button></div></div>';
    document.body.appendChild(dim);
    loadScene(function (img) {
      var cv = document.getElementById('sc-cv'), b = document.getElementById('sc-save');
      if (!cv) return;
      draw(cv, img, st);
      cv.setAttribute('data-day', dkey(st.a));
      if (b) b.disabled = false;
    });
  }
  /* 아티팩트 화면은 a[download]를 막아서, 한 파일 데모에서는 claude.use('downloads')가 있으면 그쪽으로 저장해요 */
  var DL = null;
  if (S.snap && window.claude && typeof window.claude.use === 'function') {
    window.claude.use('downloads').then(function (d) { DL = d; }, function () {});
  }
  function save() {
    var cv = document.getElementById('sc-cv');
    if (!cv) return;
    var name = SC_TEXT.file + '_' + (cv.getAttribute('data-day') || dkey(S.d.now)) + '.png';
    if (DL) {
      var bin = atob(cv.toDataURL('image/png').split(',')[1]), u8 = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
      DL.save({ filename: name, data: u8 }).catch(function () {});
      return;
    }
    cv.toBlob(function (blob) {
      if (!blob) return;
      var a = document.createElement('a'), url = URL.createObjectURL(blob);
      a.href = url; a.download = name;
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
    }, 'image/png');
  }

  function addBtn() {
    var st = document.getElementById('of-stage'), wr = st && st.parentNode;
    if (S.view !== 'office' || !wr || wr.querySelector('.sc-open')) return;
    var b = document.createElement('button');
    b.className = 'sc-open'; b.setAttribute('data-act', 'sc-open');
    b.innerHTML = svg('spark', 15) + '<span>' + esc(SC_TEXT.button) + '</span>';
    wr.appendChild(b);
  }

  ACT['sc-open'] = open;
  ACT['sc-close'] = close;
  ACT['sc-save'] = save;
  document.addEventListener('click', function (e) { if (e.target && e.target.id === 'sc-dim') close(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && document.getElementById('sc-dim')) { e.stopPropagation(); close(); } }, true);
  var baseAfter = ofAfter;
  ofAfter = function () { baseAfter.apply(this, arguments); addBtn(); };
})();
