(function () {
  function cfg(p, d) { var o = typeof CFG === 'object' && CFG ? CFG : null; String(p).split('.').forEach(function (k) { o = o == null ? o : o[k]; }); return o == null || o === '' || typeof o !== typeof d || Array.isArray(o) !== Array.isArray(d) ? d : o; }
  var NAME = cfg('screens.lounge', '사내라운지');
  var code = NAME.charCodeAt(NAME.length - 1), TOPIC = NAME + (code >= 0xAC00 && code <= 0xD7A3 && (code - 0xAC00) % 28 ? '은' : '는');
  gwReg('lounge', {
    title: NAME,
    menu: cfg('menu.labels.lounge', cfg('screens.lounge', '라운지')),
    icon: 'chat',
    sig: function () { return 'lounge'; },
    html: function () {
      if (S.snap) return S.d.lounge ? '<iframe class="lg-frame" srcdoc="' + esc(S.d.lounge) + '" title="' + esc(NAME) + '"></iframe>' : empty(TOPIC + ' 서버에서만 열려요.');
      return '<iframe class="lg-frame" src="/lounge" title="' + esc(NAME) + '"></iframe>';
    }
  });
})();
