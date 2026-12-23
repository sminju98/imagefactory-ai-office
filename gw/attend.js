/* 출근부 — 부서(세션)마다 그날 처음·마지막으로 남은 기록 시각을 출근·퇴근으로 보여 줘요.
   근거: S.d.sessions 의 files[].mt · team[].t/last · last, 그리고 그 부서 기록 파일에서 읽힌 메신저 말(S.msgs).
   근거가 없으면 "-" 로 둬요. 자료 설명은 ./README.md, 화면 근거는 ../사내포털_회사처럼_조사.md 4절. */
/* 직원 셈은 출근부와 오늘의 사무실 카드(sharecard.js)가 함께 써요. gw 파일은 이름순으로 붙어 이 파일이 먼저 읽혀요.
   직원 = 부서(세션) + 팀원(서브에이전트 실행 하나) + 외주 작업 하나. */
function gwMsgTimes() {
  // 메신저 말은 그 말이 적힌 기록 파일의 주인 부서 기록으로 셈해요. h=대표가 그 부서 창에 쓴 말, a·s=그 부서가 쓴 말, r=받은 쪽 파일에서 짝지은 말.
  var by = {};
  function add(k, t) { if (k && k !== 'ceo') (by[k] || (by[k] = [])).push(t); }
  (S.msgs || []).forEach(function (m) {
    if (m.k === 'c') add(m.o, m.t);
    else { add(m.f, m.t); if (m.k === 'p' && String(m.id).charAt(0) === 'r') add(m.o, m.t); }
  });
  return by;
}
function gwDayPts(s, a, b, mt) {
  var all = [], now = S.d.now;
  function add(t) { if (t && t <= now) all.push(t); }
  s.files.forEach(function (f) { add(f.mt); });
  s.team.forEach(function (m) { add(m.t); add(m.last); });
  add(s.last);
  (mt[s.key] || []).forEach(add);
  return { all: all, pts: all.filter(function (t) { return t >= a && t < b; }).sort(function (x, y) { return x - y; }) };
}
// 팀원과 외주 작업은 오늘 것만 넘어와요. 지난날이면 그 두 칸과 합계는 null 이에요.
function gwWorkers(a, b) {
  var d = S.d, now = d.now, today = a <= now && now < b, mt = gwMsgTimes(), w = { depts: 0, mates: null, vendor: null, total: null, nowDepts: 0, nowMates: 0, nowVendor: 0, nowTotal: 0 };
  d.sessions.forEach(function (s) {
    if (gwDayPts(s, a, b, mt).pts.length) w.depts++;
    if (isBusy(s)) w.nowDepts++;
    w.nowMates += s.team.filter(function (m) { return m.run; }).length;
  });
  (d.vendors || []).forEach(function (v) { v.jobs.forEach(function (j) { if (j.state === '일하는 중') w.nowVendor++; }); });
  w.nowTotal = w.nowDepts + w.nowMates + w.nowVendor;
  if (!today) return w;
  w.mates = 0; w.vendor = 0;
  d.sessions.forEach(function (s) { w.mates += s.team.filter(function (m) { return m.last >= a; }).length; });
  (d.vendors || []).forEach(function (v) { v.jobs.forEach(function (j) { if (j.state === '일하는 중' || Math.max(j.t || 0, j.end || 0) >= a) w.vendor++; }); });
  w.total = w.depts + w.mates + w.vendor;
  return w;
}

(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  var RANKS = cfg('org.ranks', [['본부장', '본부'], ['실장', '실'], ['팀장', '팀']]);
  var CARRY = 30 * 60000; // 자정 앞뒤 30분 안에 기록이 이어지면 밤샘으로 봐요

  function hm(ms) { var d = new Date(ms); return pad2(d.getHours()) + ':' + pad2(d.getMinutes()); }
  function dayStart(off) { var d = new Date(S.d.now); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + off); return d.getTime(); }
  function span(ms) { var m = Math.max(0, Math.round(ms / 60000)), h = Math.floor(m / 60); if (!m) return '1분 미만'; return h ? h + '시간' + (m % 60 ? ' ' + (m % 60) + '분' : '') : m + '분'; }
  function splitRank(name) {
    for (var i = 0; i < RANKS.length; i++) {
      var r = RANKS[i];
      if (name.length > r[0].length && name.slice(-r[0].length) === r[0]) return { dept: name.slice(0, -r[0].length) + r[1], rank: r[0] };
    }
    return { dept: name, rank: '-' };
  }

  function orgPlace() {
    var place = {}, order = 0, o = S.d.org;
    if (!o || !o.root) return place;
    function walk(n, group) {
      place[n.key] = { group: group, order: order++, name: n.name };
      n.kids.forEach(function (k) { walk(k, group); });
    }
    o.root.kids.forEach(function (top) {
      var g = splitRank(top.name);
      walk(top, g.rank === '-' ? top.name : g.dept);
    });
    return place;
  }

  function rows(off) {
    var a = dayStart(off), b = dayStart(off + 1), now = S.d.now, today = off === 0;
    var mt = gwMsgTimes(), place = orgPlace();
    return S.d.sessions.map(function (s) {
      var dp = gwDayPts(s, a, b, mt), all = dp.all, pts = dp.pts;
      var prev = null, next = null;
      all.forEach(function (t) { if (t < a && (prev == null || t > prev)) prev = t; if (t >= b && (next == null || t < next)) next = t; });
      var pl = place[s.key], nameSrc = pl ? pl.name : (s.title || nm(s.key)), sr = splitRank(nameSrc);
      var busy = today && isBusy(s), first = pts.length ? pts[0] : null, last = pts.length ? pts[pts.length - 1] : null;
      var st = busy ? 'run' : (pts.length ? 'out' : 'none');
      var carryIn = first != null && prev != null && first - prev <= CARRY && first - a <= CARRY;
      var carryOut = !today && last != null && next != null && next - last <= CARRY && b - last <= CARRY;
      var team = null, teamRun = 0;
      if (today) {
        team = s.team.filter(function (m) { return m.last >= a; }).length;
        teamRun = s.team.filter(function (m) { return m.run; }).length;
      }
      return {
        key: s.key, dept: sr.dept, rank: sr.rank, group: pl ? pl.group : '그 밖의 부서', order: pl ? pl.order : 999,
        st: st, first: first, out: st === 'out' ? last : null, end: busy ? now : last, pts: pts, team: team, teamRun: teamRun, carryIn: carryIn, carryOut: carryOut
      };
    }).sort(function (x, y) { return x.order - y.order; });
  }

  var ST = { run: '근무 중', out: '퇴근', none: '미출근' };

  function timeline(r, a) {
    if (r.first == null) return '<div class="at-tl"></div>';
    var DAY = 86400000, seen = {}, ticks = '';
    var l = (r.first - a) / DAY * 100, w = Math.max(0.6, (r.end - r.first) / DAY * 100);
    r.pts.forEach(function (t) {
      var q = Math.floor((t - a) / 900000);
      if (seen[q]) return; seen[q] = 1;
      ticks += '<i style="left:' + (q * 900000 / DAY * 100).toFixed(2) + '%"></i>';
    });
    return '<div class="at-tl"><span class="at-span ' + r.st + '" style="left:' + l.toFixed(2) + '%;width:' + w.toFixed(2) + '%"></span>' + ticks + '</div>';
  }

  function rowHtml(r, a) {
    var early = r.first != null && new Date(r.first).getHours() < 6;
    var inTag = r.carryIn ? '<span class="at-tag night" title="전날 밤 기록에서 이어져요">어제부터</span>' : (early ? '<span class="at-tag">새벽</span>' : '');
    var inCell = r.first == null ? '<span class="at-na">-</span>' : '<b>' + hm(r.first) + '</b>' + inTag;
    var outCell = r.st === 'run' ? '<span class="at-na">근무 중</span>' : (r.out == null ? '<span class="at-na">-</span>' : '<b>' + hm(r.out) + '</b>' + (r.carryOut ? '<span class="at-tag night" title="다음 날 새벽 기록으로 이어져요">자정 넘김</span>' : ''));
    var dur = r.first == null ? '<span class="at-na">-</span>' : span(r.end - r.first);
    var team = r.team == null ? '<span class="at-na">-</span>' : (r.team ? r.team + '명' + (r.teamRun ? '<small>' + r.teamRun + '명 일하는 중</small>' : '') : '<span class="at-na">0명</span>');
    return '<tr class="at-r ' + r.st + '"><td class="at-who"><button data-act="view" data-id="sessions" title="부서 현황에서 자세히 봐요">' + av(r.key, 28) + '<span>' + esc(r.dept) + '</span></button></td>' +
      '<td class="at-rank">' + esc(r.rank) + '</td><td class="at-t">' + inCell + '</td><td class="at-t">' + outCell + '</td>' +
      '<td class="at-dur">' + dur + '</td><td class="at-num">' + tokFmt(useOf(r.key, a)[0]) + '</td><td class="at-num">' + (useOf(r.key, a)[1] ? useOf(r.key, a)[1].toLocaleString() + '건' : '-') + '</td><td class="at-tlc">' + timeline(r, a) + '</td>' +
      '<td class="at-st"><span class="at-dot ' + r.st + '"></span>' + ST[r.st] + '</td><td class="at-team">' + team + '</td></tr>';
  }

  function dkey(a) { var t = new Date(a); return t.getFullYear() + '-' + ('0' + (t.getMonth() + 1)).slice(-2) + '-' + ('0' + t.getDate()).slice(-2); }
  function useOf(key, a) { var s = (S.d.sessions || []).filter(function (x) { return x.key === key; })[0]; var u = s && s.use && s.use[dkey(a)]; return u || [0, 0]; }
  function tokFmt(n) { if (!n) return '-'; if (n >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, '') + '억'; if (n >= 1e4) return Math.round(n / 1e4).toLocaleString() + '만'; return n.toLocaleString(); }

  function html() {
    var off = S.gw_attend_day === -1 ? -1 : 0, today = off === 0, a = dayStart(off), rs = rows(off), d = S.d;
    var came = rs.filter(function (r) { return r.first != null; }), wk = gwWorkers(a, dayStart(off + 1));
    var firstR = null;
    came.forEach(function (r) { if (!firstR || r.first < firstR.first) firstR = r; });
    var tokSum = 0, taskSum = 0;
    rs.forEach(function (r) { var u = useOf(r.key, a); tokSum += u[0]; taskSum += u[1]; });
    var h = '<div class="pad at"><div class="at-head"><div><div class="at-date">' + esc(dlabel(a)) + '</div><div class="at-sub">' +
      (today ? hm(d.now) + ' 기준이에요' : '어제 하루치 기록이에요') + '</div></div>' +
      '<div class="at-seg"><button data-act="at-day" data-d="-1" class="' + (today ? '' : 'on') + '">어제</button><button data-act="at-day" data-d="0" class="' + (today ? 'on' : '') + '">오늘</button></div></div>';
    h += '<div class="at-sum"><div class="at-box"><span>출근</span><b>' + came.length + '<small> / ' + rs.length + '부서</small></b></div>' +
      (today ? '<div class="at-box run"><span>지금 일하는 직원</span><b>' + wk.nowTotal + '<small>명 · ' + wk.nowDepts + '부서</small></b></div>'
             : '<div class="at-box"><span>미출근</span><b>' + (rs.length - came.length) + '<small>부서</small></b></div>') +
      '<div class="at-box"><span>가장 먼저 출근</span><b>' + (firstR ? hm(firstR.first) + '<small> ' + esc(firstR.dept) + '</small>' : '-') + '</b></div>' +
      '<div class="at-box"><span>' + (today ? '오늘 일한 직원' : '일한 직원') + '</span><b>' + (wk.total != null ? wk.total + '<small>명</small>' : '-') + '</b></div>' +
      '<div class="at-box"><span>' + (today ? '오늘 쓴 토큰' : '쓴 토큰') + '</span><b>' + tokFmt(tokSum) + '</b></div>' +
      '<div class="at-box"><span>' + (today ? '오늘 수행한 작업' : '수행한 작업') + '</span><b>' + taskSum.toLocaleString() + '<small>건</small></b></div></div>';
    h += '<div class="at-card"><table class="at-tb"><thead><tr><th>부서</th><th class="at-rank">직급</th><th>출근</th><th>퇴근</th><th class="at-dur">근무</th><th class="at-num">토큰</th><th class="at-num">작업</th>' +
      '<th class="at-tlc"><div class="at-hours"><span>0시</span><span>6시</span><span>12시</span><span>18시</span><span>24시</span></div></th><th>상태</th><th>' + (today ? '오늘 팀원' : '팀원') + '</th></tr></thead><tbody>';
    var groups = [], byG = {};
    rs.forEach(function (r) { if (!byG[r.group]) { byG[r.group] = []; groups.push(r.group); } byG[r.group].push(r); });
    groups.forEach(function (g) {
      var list = byG[g], n = list.filter(function (r) { return r.first != null; }).length;
      h += '<tr class="at-g"><td colspan="10">' + esc(g) + '<small>' + n + ' / ' + list.length + '부서 출근</small></td></tr>' + list.map(function (r) { return rowHtml(r, a); }).join('');
    });
    h += '</tbody></table></div>';
    h += '<div class="at-legend"><span><i class="at-dot run"></i>근무 중</span><span><i class="at-dot out"></i>퇴근</span><span><i class="at-dot none"></i>미출근</span>' +
      '<p>출근은 그날 처음 남은 기록, 퇴근은 마지막 기록 시각이에요. 기록이 최근 ' + Math.round(d.busy_sec / 60) + '분 안에 바뀌면 근무 중으로 보고 퇴근 칸을 비워 둬요. 막대의 눈금은 기록이 남은 15분 칸이에요. 토큰은 입력·출력·새로 저장한 토큰을 더했고, 작업은 도구를 쓴 횟수예요. 두 값 모두 그 부서 팀원(서브에이전트) 몫까지 더했어요. 직원 수는 부서, 팀원 실행 하나, 외주 작업 하나를 각각 한 명으로 셈해요.' +
      (today ? '' : ' 어제 팀원 수는 오늘 넘어온 기록에 없어서 비워 뒀어요.') + '</p></div>';
    return h + '</div>';
  }

  var TITLE_ = cfg('screens.attend', '출근부');
  gwReg('attend', {
    title: TITLE_,
    menu: cfg('menu.labels.attend', TITLE_),
    icon: 'people',
    html: html,
    sig: function () {
      var off = S.gw_attend_day === -1 ? -1 : 0;
      return off + '|' + rows(off).map(function (r) { return [r.key, r.st, r.first, r.out, r.team, r.teamRun, r.pts.length, r.carryIn, r.carryOut].join(','); }).join(';');
    },
    act: {
      'at-day': function (el) { S.gw_attend_day = +el.getAttribute('data-d') === -1 ? -1 : 0; render({ bottom: false }); }
    }
  });
})();
