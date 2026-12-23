/* 공지사항: 공지/ 폴더 글과 회사 전체에 알리는 규정·조직 문서를 게시판처럼 보여요. 게시일은 파일 수정 시각이에요. */
(function(){
function cfg(p,d){var o=typeof CFG==='object'&&CFG?CFG:null;String(p).split('.').forEach(function(k){o=o==null?o:o[k]});return o==null||o===''||typeof o!==typeof d||Array.isArray(o)!==Array.isArray(d)?d:o}
function reEsc(s){return String(s).replace(/[.*+?^${}()|[\]\\]/g,'\\$&')}
var NT_PICK=cfg('docs.notice_pick',[]);
var NT_DIR=cfg('docs.notice_dir','공지/');
var NT_ALIAS=cfg('org.title_aliases',{});
var NT_RANKS=cfg('org.ranks',[['본부장','본부'],['실장','실'],['팀장','팀']]);
var NT_STATES=cfg('docs.state_names',{'초안':'기안','확인됨':'검토 완료','확정':'결재 완료','낡음':'폐기'});
var NT_STATE=Object.keys(NT_STATES).map(function(k){return [new RegExp('^'+reEsc(k)),NT_STATES[k]]});
// state_names 의 세 번째 칸(결재 완료)이 필독으로 올라가요
var NT_DONE=Object.keys(NT_STATES)[2]||'';
var NT_NAMES=cfg('hide.names',[]).concat(cfg('hide.mask_words',[])).filter(Boolean);
var NT_CDIR=cfg('hide.client_dir','');
var NT_CSKIP=cfg('hide.client_dir_skip',[]);
var DAY=86400000;

function ntAll(){if(!S.d||!S.d.docs)return[];var pick={};NT_PICK.forEach(function(p){pick[p]=1});
 return S.d.docs.list.filter(function(d){return d.p.indexOf(NT_DIR)===0||pick[d.p]}).sort(function(a,b){return b.mt-a.mt})}
function ntPinned(d){var s=(d.props&&d.props['상태'])||'';return d.p.indexOf(NT_DIR)===0||(NT_DONE&&s.indexOf(NT_DONE)===0)}
function ntSplit(){var all=ntAll(),pin=[],rest=[];all.forEach(function(d){if(pin.length<3&&ntPinned(d))pin.push(d);else rest.push(d)});return{all:all,pin:pin,rest:rest}}
function ntRole(d){var o=((d.props&&d.props['책임자·확인일'])||'').split(/\s*[·,(]\s*|\s+마지막/)[0].trim();
 if(!o||o.length>14||/YYYY|^[<(]/.test(o))o=(d.listed&&d.listed.owner)||'';return NT_ALIAS[o]||o}
function ntDept(role){for(var i=0;i<NT_RANKS.length;i++){var r=NT_RANKS[i];if(role.length>r[0].length&&role.slice(-r[0].length)===r[0])return role.slice(0,-r[0].length)+r[1]}return role}
function ntPerson(role){var ps=S.d.people||{},hit='';Object.keys(ps).forEach(function(k){if(!hit&&ps[k].kind==='staff'&&ps[k].n===role)hit=k});return hit}
function ntState(d){var s=(d.props&&d.props['상태'])||'',r='';NT_STATE.forEach(function(x){if(!r&&x[0].test(s))r=x[1]});return r}
function ntIsNew(d){return S.d.now-d.mt<DAY}
function pad(n){return(n<10?'0':'')+n}
function ntDay(ms){var d=new Date(ms);return d.getFullYear()+'.'+pad(d.getMonth()+1)+'.'+pad(d.getDate())}
function ntWhen(ms){var a=new Date(ms),b=new Date(S.d.now);return a.toDateString()===b.toDateString()?tm(ms):ntDay(ms)}
function ntWho(d,size){var role=ntRole(d);if(!role)return '<span class="nt-none">작성 부서 기록 없음</span>';var k=ntPerson(role);return (k?av(k,size||22):'')+'<span>'+esc(ntDept(role))+'</span>'}
// 고객사 폴더 아래 폴더 이름과 가릴 이름은 공지 본문에서 가려요
function ntMask(s){var seen={},pre=NT_CDIR+'/';NT_NAMES.forEach(function(n){seen[n]=1});if(NT_CDIR)S.d.docs.list.forEach(function(d){if(d.p.indexOf(pre)!==0)return;var n=d.p.slice(pre.length).split('/');if(n.length>1&&n[0]&&NT_CSKIP.indexOf(n[0])<0)seen[n[0]]=1});Object.keys(seen).sort(function(a,b){return b.length-a.length}).forEach(function(n){s=s.split(n).join('고객사')});return s}

function ntRow(d,no,pin){var sum=pin&&d.props&&d.props['결론']?'<span class="nt-sum1">'+esc(cut(plain(ntMask(d.props['결론'])),90))+'</span>':'';
 return '<button class="nt-row'+(pin?' pin':'')+'" data-act="nt-open" data-p="'+esc(d.p)+'">'+
  '<span class="nt-no">'+(pin?'<span class="nt-tag">필독</span>':no)+'</span>'+
  '<span class="nt-ti"><span class="nt-tt">'+(pin?'<span class="nt-tag sm">필독</span>':'')+esc(d.title)+(ntIsNew(d)?'<span class="nt-new" title="24시간 안에 올라온 글이에요">N</span>':'')+'</span>'+sum+'</span>'+
  '<span class="nt-by">'+ntWho(d,22)+'</span>'+
  '<span class="nt-dt">'+ntWhen(d.mt)+'</span></button>'}

function ntList(){var x=ntSplit(),fresh=x.all.filter(ntIsNew).length;
 if(!x.all.length)return '<div class="nt">'+empty('아직 올라온 공지가 없어요. 공지 폴더에 글이 생기면 여기에 보여요.')+'</div>';
 var h='<div class="nt"><div class="nt-head"><div><b>전체 '+x.all.length+'건</b>'+(fresh?'<span class="nt-cnt">새 글 '+fresh+'건</span>':'')+'</div></div>';
 h+='<div class="nt-box"><div class="nt-hd"><span class="nt-no">번호</span><span>제목</span><span>작성 부서</span><span class="nt-dt">게시일</span></div>';
 h+=x.pin.map(function(d){return ntRow(d,0,true)}).join('');
 var n=x.rest.length;h+=x.rest.map(function(d,i){return ntRow(d,n-i,false)}).join('');
 return h+'</div></div>'}

function ntBody(d){var b=S.bodies[d.p];
 if(!b)return empty(S.snap?'이 저장본에는 이 글의 본문이 들어 있지 않아요.':'글을 읽는 중이에요.');
 if(b.err)return empty(b.err);
 var skip={};(d.skip||[]).forEach(function(i){skip[i]=1});var first=true;
 var body=b.body.split('\n').filter(function(l,i){if(skip[i])return false;if(first&&/^#\s+/.test(l)&&i<40){first=false;return false}return true}).join('\n');
 return '<div class="mdb nt-md">'+mdRender(ntMask(body),d.p)+'</div>'}

function ntNavRow(lbl,d,up){if(!d)return '<div class="nt-nv off"><span class="nt-nk">'+svg('back',14)+lbl+'</span><span>'+(up?'다음':'이전')+' 글이 없어요.</span><span></span></div>';
 return '<button class="nt-nv" data-act="nt-open" data-p="'+esc(d.p)+'"><span class="nt-nk'+(up?' up':'')+'">'+svg('back',14)+lbl+'</span><span class="nt-nt">'+esc(d.title)+'</span><span class="nt-dt">'+ntWhen(d.mt)+'</span></button>'}

function ntView(p){var x=ntSplit(),order=x.pin.concat(x.rest),i=-1;order.forEach(function(d,j){if(d.p===p)i=j});
 var d=S.docIdx[p];if(!d||i<0){S.gw_notice=null;return ntList()}
 var pin=x.pin.indexOf(d)>=0,st=ntState(d),sum=d.props&&d.props['결론'];
 var h='<div class="nt"><div class="nt-bar"><button class="nt-btn" data-act="nt-list">'+svg('back',16)+'목록</button></div>';
 h+='<article class="nt-art'+(pin?' pin':'')+'"><header class="nt-ah"><div class="nt-tags">'+(pin?'<span class="nt-tag">필독</span>':'<span class="nt-tag g">공지</span>')+(st?'<span class="chip">'+esc(st)+'</span>':'')+(ntIsNew(d)?'<span class="nt-new">N</span>':'')+'</div>';
 h+='<h1>'+esc(d.title)+'</h1><div class="nt-meta"><span class="nt-who">'+ntWho(d,24)+'</span><span class="nt-sep"></span><span>게시 '+ntDay(d.mt)+' '+tm(d.mt)+'</span><span class="nt-sep"></span><button class="nt-src" data-act="doc" data-p="'+esc(d.p)+'" title="문서함에서 열어요">'+esc(d.p)+'</button></div></header>';
 if(sum)h+='<div class="nt-sum"><b>요약</b><div>'+inline(ntMask(sum),d.p)+'</div></div>';
 h+=ntBody(d)+'</article>';
 h+='<div class="nt-nav">'+ntNavRow('이전 글',order[i+1],false)+ntNavRow('다음 글',order[i-1],true)+'</div>';
 h+='<div class="nt-bar end"><button class="nt-btn" data-act="nt-list">'+svg('back',16)+'목록</button></div></div>';
 return h}

function ntTop(){var v=typeof document!=='undefined'&&document.getElementById('view');if(v)v.scrollTop=0}

var NT_TITLE=cfg('screens.notice','공지사항');
gwReg('notice',{
 title:NT_TITLE,
 menu:cfg('menu.labels.notice',cfg('screens.notice','공지')),
 icon:'megaphone',
 html:function(){return S.gw_notice?ntView(S.gw_notice):ntList()},
 badge:function(){return ntAll().filter(ntIsNew).length},
 sig:function(){return JSON.stringify([S.gw_notice,ntAll().map(function(d){return[d.p,d.mt,d.title,(d.props&&d.props['상태'])||'']}),Math.floor(S.d.now/3600000)])},
 doc:function(){return S.gw_notice||null},
 act:{
  'nt-open':function(el){S.gw_notice=el.getAttribute('data-p');render({bottom:false});ntTop()},
  'nt-list':function(){S.gw_notice=null;render({bottom:false});ntTop()}
 }
});
})();
