var MENU_MORE, MENU_HIDE = ['onboard', 'rules'];
var MENU_MORE_NOTE = { sessions: '부서마다 지금 무엇을 하는지 봐요.', onboard: '새로 들어온 팀이 첫날 읽을 문서를 모았어요.', rules: '회사 규칙과 내부통제 목록이에요.', lib: '자주 쓰는 도구와 자료를 모았어요.' };
var MENU_MORE_ITEMS = [];
(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  MENU_MORE = cfg('menu.more', ['sessions', 'lib']);
  MENU_ORDER = cfg('menu.order', ['office', 'chat', 'approval', 'board', 'notice', 'ceo', 'meet', 'archive', 'wiki', 'attend', 'org', 'lounge', 'more']);
  var TITLE_ = cfg('screens.more', '더보기');
  gwMenu = function () {
    var all = {}, out = [];
    VIEWS.forEach(function (v) { all[v[0]] = v; });
    Object.keys(GW).forEach(function (k) { all[k] = [k, GW[k].menu || GW[k].title, GW[k].icon || 'doc']; });
    if (GW.archive) delete all.docs;
    if (GW.wiki) MENU_HIDE.forEach(function (k) { delete all[k]; });
    cfg('menu.hide', []).forEach(function (k) { delete all[k]; });
    MENU_MORE_ITEMS = [];
    MENU_MORE.forEach(function (k) { if (all[k]) { MENU_MORE_ITEMS.push(all[k]); delete all[k]; } });
    MENU_ORDER.forEach(function (k) { if (all[k]) { out.push(all[k]); delete all[k]; } });
    Object.keys(all).forEach(function (k) { if (k !== 'docs') out.push(all[k]); });
    VIEWS.length = 0;
    out.forEach(function (v) { VIEWS.push(v); });
  };
  gwReg('more', {
    title: TITLE_, menu: cfg('menu.labels.more', TITLE_), icon: 'puzzle',
    sig: function () { return 'more'; },
    html: function () {
      return '<div class="mo-wrap"><h2 class="sec">' + esc(TITLE_) + '</h2><div class="mo-grid">' + MENU_MORE_ITEMS.map(function (v) {
        return '<button class="mo-card" data-act="view" data-id="' + v[0] + '"><span class="mo-ic">' + svg(v[2], 22) + '</span><b>' + esc(v[1]) + '</b><small>' + esc(MENU_MORE_NOTE[v[0]] || '') + '</small></button>';
      }).join('') + '</div></div>';
    }
  });
})();
