/* 자료실: 문서 탭(팀 문서 위키)과 파일 탭(부서별 공용 드라이브). 읽기 전용이고, 고치기는 지금처럼 파일에서 해요. 근거: ../사내포털_회사처럼_조사.md 4.2·4.3 */
(function(){
function cfg(p,d){var o=typeof CFG==='object'&&CFG?CFG:null;String(p).split('.').forEach(function(k){o=o==null?o:o[k]});return o==null||o===''||typeof o!==typeof d||Array.isArray(o)!==Array.isArray(d)?d:o}
var AR_LS='gw_archive_fav';
var AR_OUT='팀 문서 폴더 밖';
var AR_README=cfg('docs.readme','README.md');
var AR_LIST_HEAD=cfg('docs.readme_section','목록');
// office.py client_block() 과 같은 기준. 고객사 폴더 아래 폴더 이름은 실행 때 더해요
var AR_BLOCK=cfg('hide.names',[]).concat(cfg('hide.mask_words',[])).filter(Boolean);
var AR_CDIR=cfg('hide.client_dir','');
var AR_CSKIP=cfg('hide.client_dir_skip',[]);
var AR_TYPES=[
 [/^md$/,'#2563EB'],[/^(xlsx?|csv|tsv)$/,'#16A34A'],[/^(png|jpe?g|webp|gif|svg|heic)$/,'#9333EA'],
 [/^(mp4|mov|webm|m4v)$/,'#DC2626'],[/^(mp3|wav|m4a|aac)$/,'#DB2777'],[/^html?$/,'#EA580C'],
 [/^pdf$/,'#B91C1C'],[/^(zip|tar|gz)$/,'#6B7280'],[/^(json|jsonl|log|py|js|ts|sh|txt|err|bak)$/,'#475569']];

S.gw_archive_tab='doc';S.gw_archive_doc=null;S.gw_archive_dir='';S.gw_archive_fdir='';S.gw_archive_q='';
S.gw_archive_fav=[];
try{var saved=JSON.parse(localStorage.getItem(AR_LS)||'[]');if(Array.isArray(saved))S.gw_archive_fav=saved.filter(function(x){return typeof x==='string'})}catch(e){}
function arSave(){try{localStorage.setItem(AR_LS,JSON.stringify(S.gw_archive_fav))}catch(e){}}
function arIsFav(k){return S.gw_archive_fav.indexOf(k)>=0}

function arBlock(){var names=AR_BLOCK.slice(),seen={},pre=AR_CDIR+'/';
 function add(p){p+='/';if(!AR_CDIR||p.indexOf(pre)!==0)return;var n=p.slice(pre.length).split('/')[0];if(n&&!/\.md$/.test(n)&&AR_CSKIP.indexOf(n)<0&&!seen[n]){seen[n]=1;names.push(n)}}
 S.d.docs.list.forEach(function(d){add(d.p)});Object.keys(S.d.docs.extra||{}).forEach(add);return names}
function arClientFn(){var b=arBlock(),cd=AR_CDIR;return function(s){s=String(s||'');if(cd&&(s===cd||s.indexOf(cd+'/')===0||s.indexOf('/'+cd+'/')>=0))return true;for(var i=0;i<b.length;i++){if(s.indexOf(b[i])>=0)return true}return false}}

var arOrd={mt:-1,map:null,busy:false,failMt:-2};
function arParse(body){var map={},n=0,inSec=false;
 String(body||'').replace(/\r/g,'').split('\n').forEach(function(l){
  if(/^##\s/.test(l)){inSec=l.replace(/^##\s+/,'').indexOf(AR_LIST_HEAD)===0;return}
  if(!inSec||!/^\s*\|/.test(l)||/^\s*\|?\s*:?-{2,}/.test(l))return;
  var c=cells(l),w=String(c[3]||'').replace(/[`*]/g,'').trim();
  if(!w||w==='지금 위치')return;
  w.split(/\s*,\s*/).forEach(function(x){x=x.normalize('NFC').replace(/^\.\//,'');if(x&&map[x]==null)map[x]=n++})});
 return map}
function arOrder(){var R=AR_README,r=S.docIdx[R];if(!r)return arOrd.map;if(arOrd.map&&arOrd.mt===r.mt)return arOrd.map;
 var b=S.bodies[R];if(b&&b.body!=null&&b.mt===r.mt){arOrd.map=arParse(b.body);arOrd.mt=r.mt;return arOrd.map}
 if(!S.snap&&!arOrd.busy&&arOrd.failMt!==r.mt&&typeof fetch==='function'){arOrd.busy=true;var mt=r.mt;
  fetch('/api/doc?p='+encodeURIComponent(R)).then(function(x){return x.json()}).then(function(j){if(j.body!=null)S.bodies[R]={mt:mt,body:j.body};else arOrd.failMt=mt}).catch(function(){arOrd.failMt=mt}).then(function(){arOrd.busy=false;if(S.view==='archive'&&S.bodies[R])render({keep:true,bottom:false})})}
 return arOrd.map}
function arRanker(){var map=arOrder()||{},keys=Object.keys(map),dirs=keys.filter(function(k){return /\/$/.test(k)});
 return function(p){if(map[p]!=null)return map[p];var best=1e9;dirs.forEach(function(k){if(p.indexOf(k)===0&&map[k]<best)best=map[k]});return best}}

function arSz(b){if(b==null)return '—';if(b<1024)return b+' B';if(b<1048576)return (b/1024).toFixed(b<10240?1:0)+' KB';return (b/1048576).toFixed(1)+' MB'}
function arNum(n){return String(n).replace(/\B(?=(\d{3})+(?!\d))/g,',')}
function arSeg(s){return s==='..'?AR_OUT:s}
function arBase(p){var i=p.lastIndexOf('/');return i<0?p:p.slice(i+1)}
function arDirOf(p){var i=p.lastIndexOf('/');return i<0?'':p.slice(0,i+1)}
function arDirName(path){var parts=path.replace(/\/$/,'').split('/');return parts.length&&parts[0]?arSeg(parts[parts.length-1]):'공용'}
function arLocal(h){return String(h).replace(/data-act="doc"/g,'data-act="ar-doc"')}

function arFolderSvg(px){return '<svg class="ar-fi" viewBox="0 0 24 24" width="'+px+'" height="'+px+'" aria-hidden="true"><path d="M3 6.6A1.6 1.6 0 0 1 4.6 5h4.2l2 2.1h8.6A1.6 1.6 0 0 1 21 8.7v8.7a1.6 1.6 0 0 1-1.6 1.6H4.6A1.6 1.6 0 0 1 3 17.4z" fill="#F6C344" stroke="#D69E12" stroke-width="1.1" stroke-linejoin="round"/><path d="M3 9.6h18" stroke="#E2AE24" stroke-width="1.1"/></svg>'}
function arStarSvg(on,px){return '<svg viewBox="0 0 24 24" width="'+px+'" height="'+px+'" aria-hidden="true"><path d="M12 3.6l2.55 5.2 5.75.83-4.16 4.05.98 5.72L12 16.7l-5.12 2.7.98-5.72L3.7 9.63l5.75-.83z" fill="'+(on?'#F59E0B':'none')+'" stroke="'+(on?'#F59E0B':'#9CA3AF')+'" stroke-width="1.6" stroke-linejoin="round"/></svg>'}
function arType(name){var m=/\.([A-Za-z0-9]+)$/.exec(name||''),ext=m?m[1].toLowerCase():'';if(!ext)return null;var c='#64748B';
 for(var i=0;i<AR_TYPES.length;i++){if(AR_TYPES[i][0].test(ext)){c=AR_TYPES[i][1];break}}return {l:ext.toUpperCase().slice(0,4),c:c}}
function arBadge(name,big){var t=arType(name);if(!t)return arFolderSvg(big?30:20);return '<span class="ar-ft'+(big?' big':'')+'" style="background:'+t.c+'">'+esc(t.l)+'</span>'}
function arStar(k,label){var on=arIsFav(k);return '<button class="ar-star'+(on?' on':'')+'" data-act="ar-fav" data-k="'+esc(k)+'" aria-pressed="'+on+'" aria-label="'+esc(label)+' 즐겨찾기" title="'+(on?'즐겨찾기에서 빼요':'즐겨찾기에 넣어요')+'">'+arStarSvg(on,18)+'</button>'}

/* ── 문서 탭 ── */
function arDocs(){return docsOf('docs')}
function arTree(list,rank){var root={name:'',path:'',dirs:{},docs:[],n:0,mt:0,rank:1e9};
 list.forEach(function(d){var parts=d.p.split('/'),node=root,path='',rk=rank(d.p);
  for(var i=0;i<parts.length-1;i++){path+=parts[i]+'/';node=node.dirs[parts[i]]||(node.dirs[parts[i]]={name:arSeg(parts[i]),path:path,dirs:{},docs:[],n:0,mt:0,rank:1e9});node.n++;if(d.mt>node.mt)node.mt=d.mt;if(rk<node.rank)node.rank=rk}
  node.docs.push(d)});
 return root}
function arDirs(node){return Object.keys(node.dirs).map(function(k){return node.dirs[k]}).sort(function(a,b){var ao=a.path==='../',bo=b.path==='../';if(ao!==bo)return ao?1:-1;return a.rank-b.rank||(a.name<b.name?-1:a.name>b.name?1:0)})}
function arSortDocs(docs,rank){return docs.slice().sort(function(a,b){return rank(a.p)-rank(b.p)||(a.title<b.title?-1:1)})}
function arFind(root,path){if(!path)return root;var parts=path.replace(/\/$/,'').split('/'),node=root;for(var i=0;i<parts.length;i++){node=node.dirs[parts[i]];if(!node)return null}return node}

function arRow(d){var on=S.gw_archive_doc===d.p;return '<button class="ar-trow'+(on?' on':'')+'" data-act="ar-doc" data-p="'+esc(d.p)+'" title="'+esc(d.p)+'"><span class="ar-tn">'+esc(d.title)+'</span>'+(arIsFav('doc:'+d.p)?'<span class="ar-ts">'+arStarSvg(true,12)+'</span>':'')+'</button>'}
function arTreeHtml(){var ws=words(S.gw_archive_q),list=arDocs(),rank=arRanker();
 if(ws.length){var hits=list.filter(function(d){return has(d.p+' '+d.title,ws)}).sort(function(a,b){return b.mt-a.mt});
  if(!hits.length)return empty('맞는 문서가 없어요.');
  return '<div class="ar-tsec">찾은 문서 '+hits.length+'건</div>'+hits.map(function(d){return '<button class="ar-hit'+(S.gw_archive_doc===d.p?' on':'')+'" data-act="ar-doc" data-p="'+esc(d.p)+'"><b>'+escMark(d.title,ws)+'</b><span>'+escMark(d.p.replace(/^\.\.\//,AR_OUT+'/'),ws)+'</span></button>'}).join('')}
 var root=arTree(list,rank),cur=S.gw_archive_doc||S.gw_archive_dir||'',h='';
 var fav=S.gw_archive_fav.filter(function(k){return k.indexOf('doc:')===0&&S.docIdx[k.slice(4)]}).map(function(k){return S.docIdx[k.slice(4)]});
 if(fav.length)h+='<div class="ar-tsec">즐겨찾기</div>'+fav.map(arRow).join('');
 if(root.docs.length)h+='<div class="ar-tsec">공용 문서</div>'+arSortDocs(root.docs,rank).map(arRow).join('');
 function walk(node,top){var s='';arDirs(node).forEach(function(c){var key='ar:'+c.path,open=S.det[key]!=null?S.det[key]:cur.indexOf(c.path)===0;
   s+='<details class="ar-td'+(top?' top':'')+'" data-det="'+esc(key)+'"'+(open?' open':'')+'><summary>'+(top?arFolderSvg(17):'')+'<span class="ar-tn">'+esc(c.name)+'</span><span class="ar-tc">'+c.n+'</span></summary><div class="ar-tk">'+walk(c,false)+'</div></details>'});
  arSortDocs(node.docs,rank).forEach(function(d){s+=arRow(d)});return s}
 return h+'<div class="ar-tsec">부서 폴더</div>'+walk({dirs:root.dirs,docs:[]},true)}

function arRecentHtml(){var isC=arClientFn(),list=S.d.docs.list.filter(function(d){return !isC(d.p+' '+d.title)}).sort(function(a,b){return b.mt-a.mt}).slice(0,5);
 if(!list.length)return '';
 return '<div class="ar-recent"><span class="ar-rl">최근 수정</span><div class="ar-rs">'+list.map(function(d){return '<button class="ar-rc'+(S.gw_archive_doc===d.p?' on':'')+'" data-act="ar-doc" data-p="'+esc(d.p)+'" title="'+esc(d.p)+'">'+arBadge(d.p)+'<span class="ar-rb"><b>'+esc(d.title)+'</b><span>'+esc(arDirName(arDirOf(d.p)))+' · '+esc(ago(d.mt))+'</span></span></button>'}).join('')+'</div></div>'}

function arCrumb(path,act,rootLabel){var parts=path.replace(/\/$/,'').split('/').filter(Boolean),acc='',h='<button data-act="'+act+'" data-p="">'+esc(rootLabel)+'</button>';
 parts.forEach(function(p){acc+=p+'/';h+='<span class="ar-sep">›</span><button data-act="'+act+'" data-p="'+esc(acc)+'">'+esc(arSeg(p))+'</button>'});return '<nav class="ar-crumb" aria-label="위치">'+h+'</nav>'}

function arOwner(d){var o=(d.listed&&d.listed.owner)||((d.props&&d.props['책임자·확인일'])||'').split(/\s*[·,(/]\s*/)[0];return cut(plainTxt(o),14)}
function arState(d){return cut(plainTxt((d.listed&&d.listed.status)||(d.props&&d.props['상태'])||''),14)}
function plainTxt(s){return String(s||'').replace(/\*\*|`/g,'').replace(/\n.*/g,'').trim()}

function arPage(p){var d=S.docIdx[p];if(!d)return empty('이 문서를 찾지 못했어요. 왼쪽에서 다시 골라 주세요.');var b=S.bodies[p];
 var h='<div class="page ar-page"><div class="ar-bar"><button class="back" data-act="back" aria-label="목록으로">'+svg('back',20)+'</button>'+arCrumb(arDirOf(p),'ar-dir','자료실')+'</div>';
 h+='<div class="ar-ph"><h1 class="pt">'+esc(d.title)+'</h1>'+arStar('doc:'+p,d.title)+'</div>';
 h+='<div class="pmeta"><span>'+esc(dt(d.mt))+' 고침 · '+esc(ago(d.mt))+'</span><span>·</span><span>'+esc(arSz(d.sz))+'</span><span>·</span><span class="ar-path">'+esc(d.p)+'</span>'+(d.listed?(d.listed.owner?'<span class="chip">책임자 '+esc(d.listed.owner)+'</span>':'')+(d.listed.status?'<span class="chip run">'+esc(d.listed.status)+'</span>':''):'<span class="chip warn">문서 목록에 없어요</span>')+'</div>';
 if(PROPS.some(function(k){return d.props[k]}))h+='<div class="props ar-props">'+PROPS.map(function(k){return '<div class="pr"><div class="pk">'+esc(k)+'</div><div class="pv'+(d.props[k]?'':' none')+'">'+(d.props[k]?arLocal(inline(d.props[k],p)).replace(/\n/g,'<br>'):'안 적혀 있어요')+'</div></div>'}).join('')+'</div>';
 if(!b)return h+'<div class="empty">'+(S.snap?'이 저장본에는 이 글의 본문이 들어 있지 않아요.':'글을 읽는 중이에요.')+'</div></div>';
 if(b.err)return h+'<div class="empty">'+esc(b.err)+'</div></div>';
 var skip={},first=true;(d.skip||[]).forEach(function(i){skip[i]=1});
 var body=b.body.split('\n').filter(function(l,i){if(skip[i])return false;if(first&&/^#\s+/.test(l)&&i<40){first=false;return false}return true}).join('\n');
 return h+'<div class="mdb">'+arLocal(mdRender(body,p))+'</div></div>'}

function arDirPage(path){var rank=arRanker(),node=arFind(arTree(arDocs(),rank),path);if(!node)return empty('이 폴더를 찾지 못했어요.');
 var h='<div class="ar-pad"><div class="ar-bar"><button class="back" data-act="back" aria-label="목록으로">'+svg('back',20)+'</button>'+arCrumb(path,'ar-dir','자료실')+'</div>';
 h+='<div class="ar-ph">'+arFolderSvg(28)+'<h1 class="pt">'+esc(node.name)+'</h1>'+arStar('dir:'+path,node.name)+'</div><div class="pmeta"><span>문서 '+node.n+'개</span>'+(node.mt?'<span>·</span><span>최근 수정 '+esc(ago(node.mt))+'</span>':'')+'</div>';
 h+='<div class="ar-tbl"><div class="ar-th"><span>이름</span><span>상태</span><span>책임자</span><span>고친 때</span></div>';
 arDirs(node).forEach(function(c){h+='<button class="ar-tr" data-act="ar-dir" data-p="'+esc(c.path)+'"><span class="ar-nm">'+arFolderSvg(19)+'<b>'+esc(c.name)+'</b></span><span class="ar-mu">문서 '+c.n+'개</span><span></span><span class="ar-mu">'+esc(c.mt?mdd(c.mt):'')+'</span></button>'});
 arSortDocs(node.docs,rank).forEach(function(d){h+='<button class="ar-tr" data-act="ar-doc" data-p="'+esc(d.p)+'"><span class="ar-nm">'+arBadge(d.p)+'<b>'+esc(d.title)+'</b>'+(arIsFav('doc:'+d.p)?arStarSvg(true,12):'')+'</span><span class="ar-mu">'+esc(arState(d)||'—')+'</span><span class="ar-mu">'+esc(arOwner(d)||'—')+'</span><span class="ar-mu">'+esc(mdd(d.mt))+'</span></button>'});
 return h+'</div></div>'}

function arHome(){var rank=arRanker(),root=arTree(arDocs(),rank),h='<div class="ar-pad">';
 var fav=S.gw_archive_fav.filter(function(k){return (k.indexOf('doc:')===0&&S.docIdx[k.slice(4)])||(k.indexOf('dir:')===0&&arFind(root,k.slice(4)))});
 h+='<h2 class="ar-h2">즐겨찾기</h2>';
 if(!fav.length)h+='<div class="ar-note">문서나 폴더의 별을 누르면 여기에 모여요.</div>';
 else h+='<div class="ar-favs">'+fav.map(function(k){if(k.indexOf('doc:')===0){var d=S.docIdx[k.slice(4)];return '<button class="ar-fv" data-act="ar-doc" data-p="'+esc(d.p)+'">'+arBadge(d.p)+'<span class="ar-rb"><b>'+esc(d.title)+'</b><span>'+esc(arDirName(arDirOf(d.p)))+' · '+esc(ago(d.mt))+'</span></span></button>'}
  var n=arFind(root,k.slice(4));return '<button class="ar-fv" data-act="ar-dir" data-p="'+esc(n.path)+'">'+arFolderSvg(22)+'<span class="ar-rb"><b>'+esc(n.name)+'</b><span>문서 '+n.n+'개</span></span></button>'}).join('')+'</div>';
 h+='<h2 class="ar-h2">부서 폴더</h2><div class="ar-grid">'+arDirs(root).map(function(c){return '<button class="ar-card" data-act="ar-dir" data-p="'+esc(c.path)+'">'+arFolderSvg(30)+'<b>'+esc(c.name)+'</b><span>문서 '+c.n+'개'+(c.mt?' · '+esc(ago(c.mt)):'')+'</span></button>'}).join('')+'</div>';
 return h+'</div>'}

function arDocTab(){var main=S.gw_archive_doc?arPage(S.gw_archive_doc):(S.gw_archive_dir?arDirPage(S.gw_archive_dir):arHome());
 return arRecentHtml()+'<div class="two ar-two '+(S.pane==='main'?'show-main':'show-side')+'"><aside class="side"><div class="sidehead"><input class="fin" data-in="gw_archive_q" placeholder="문서 제목이나 경로로 찾기" value="'+esc(S.gw_archive_q)+'" aria-label="문서 찾기"></div><div id="ar-tree" class="scroll ar-tree" data-keep="ar-tree">'+arTreeHtml()+'</div></aside><section class="main"><div class="scroll" id="ar-main" data-keep="ar-main" style="flex:1;min-height:0">'+main+'</div></section></div>'}

/* ── 파일 탭 ── */
function arDrive(){var D=S.d.docs,isC=arClientFn(),root={name:'전체 폴더',path:'',dirs:{},docs:[],other:0,names:null,more:0,n:0,o:0,mt:0,sz:0},out=[];
 function ensure(path){if(!path||path==='./')return root;var parts=path.replace(/\/$/,'').split('/'),node=root,acc='';
  parts.forEach(function(p){acc+=p+'/';node=node.dirs[p]||(node.dirs[p]={name:arSeg(p),path:acc,dirs:{},docs:[],other:0,names:null,more:0,n:0,o:0,mt:0,sz:0})});return node}
 D.list.forEach(function(d){if(isC(d.p+' '+d.title))return;ensure(arDirOf(d.p)).docs.push(d)});
 Object.keys(D.extra||{}).forEach(function(k){if(isC(k))return;ensure(k==='.'?'':k+'/').other+=D.extra[k]});
 D.others.forEach(function(o){if(isC(o.where+' '+o.name))return;var w=String(o.where||'').replace(/^\.\//,'');
  if(o.kind==='폴더'){var n=ensure(w.replace(/\/?$/,'/'));n.names=(o.files||[]).filter(function(f){return !isC(f)});n.more=o.more||0;n.listed=o}
  out.push(o)});
 (function sum(node){node.n=node.docs.length;node.o=node.other;node.sz=0;node.mt=0;node.docs.forEach(function(d){node.sz+=d.sz||0;if(d.mt>node.mt)node.mt=d.mt});
  Object.keys(node.dirs).forEach(function(k){var c=node.dirs[k];sum(c);node.n+=c.n;node.o+=c.o;node.sz+=c.sz;if(c.mt>node.mt)node.mt=c.mt})})(root);
 return {root:root,listed:out}}
function arFdirs(node){return Object.keys(node.dirs).map(function(k){return node.dirs[k]}).sort(function(a,b){var ao=a.path==='../',bo=b.path==='../';if(ao!==bo)return ao?1:-1;return a.name<b.name?-1:a.name>b.name?1:0})}
function arCount(c){return '글 '+arNum(c.n)+(c.o?' · 파일 '+arNum(c.o):'')}

function arFnav(dr){var cur=S.gw_archive_fdir,h='<button class="ar-nv'+(cur===''?' on':'')+'" data-act="ar-fdir" data-p="">'+svg('library',17)+'<span>전체 폴더</span></button>';
 var fav=S.gw_archive_fav.filter(function(k){return k.indexOf('dir:')===0}).map(function(k){return arFind(dr.root,k.slice(4))}).filter(Boolean);
 if(fav.length)h+='<div class="ar-nh">즐겨찾기</div>'+fav.map(function(n){return '<button class="ar-nv'+(cur===n.path?' on':'')+'" data-act="ar-fdir" data-p="'+esc(n.path)+'">'+arStarSvg(true,15)+'<span>'+esc(n.name)+'</span></button>'}).join('');
 h+='<div class="ar-nh">부서 폴더</div>'+arFdirs(dr.root).map(function(c){return '<button class="ar-nv'+(cur&&cur.indexOf(c.path)===0?' on':'')+'" data-act="ar-fdir" data-p="'+esc(c.path)+'">'+arFolderSvg(17)+'<span>'+esc(c.name)+'</span><i>'+arNum(c.n+c.o)+'</i></button>'}).join('');
 var r=dr.root;
 h+='<div class="ar-nf"><div>글 '+arNum(r.n)+'개 · '+esc(arSz(r.sz))+'</div><div>그 밖의 파일 '+arNum(r.o)+'개</div></div>';
 return '<aside class="ar-fnav scroll" data-keep="ar-fnav">'+h+'</aside>'}

function arFileRow(name,sub,size,when,act,p){var tag=act?'button':'div';return '<'+tag+' class="ar-tr ar-fr'+(act?'':' still')+'"'+(act?' data-act="'+act+'" data-p="'+esc(p)+'"':'')+'><span class="ar-nm">'+arBadge(name)+'<span class="ar-fnm"><b>'+esc(sub?sub:name)+'</b>'+(sub?'<small>'+esc(name)+'</small>':'')+'</span></span><span class="ar-mu">'+esc(size)+'</span><span class="ar-mu">'+esc(when)+'</span></'+tag+'>'}

function arFolderView(dr,path){var node=arFind(dr.root,path);if(!node)return empty('이 폴더를 찾지 못했어요.');
 var h='<div class="ar-bar">'+arCrumb(path,'ar-fdir','전체 폴더')+'</div><div class="ar-ph">'+arFolderSvg(28)+'<h1 class="pt">'+esc(node.name)+'</h1>'+arStar('dir:'+path,node.name)+'</div>';
 h+='<div class="pmeta"><span>'+esc(arCount(node))+'</span>'+(node.mt?'<span>·</span><span>최근 수정 '+esc(ago(node.mt))+'</span>':'')+(node.listed&&node.listed.owner?'<span class="chip">책임자 '+esc(node.listed.owner)+'</span>':'')+(node.listed&&node.listed.status?'<span class="chip run">'+esc(node.listed.status)+'</span>':'')+'</div>';
 h+='<div class="ar-tbl ar-ftbl"><div class="ar-th"><span>이름</span><span>크기</span><span>고친 때</span></div>';
 var subs=arFdirs(node),rows=0;
 subs.forEach(function(c){rows++;h+='<button class="ar-tr ar-fr" data-act="ar-fdir" data-p="'+esc(c.path)+'"><span class="ar-nm">'+arFolderSvg(20)+'<span class="ar-fnm"><b>'+esc(c.name)+'</b><small>'+esc(arCount(c))+'</small></span></span><span class="ar-mu">'+esc(c.n?arSz(c.sz):'—')+'</span><span class="ar-mu">'+esc(c.mt?dt(c.mt):'—')+'</span></button>'});
 node.docs.slice().sort(function(a,b){return b.mt-a.mt}).forEach(function(d){rows++;h+=arFileRow(arBase(d.p),d.title,arSz(d.sz),dt(d.mt),'ar-doc',d.p)});
 var shown=0;
 if(node.names){var subNames={};subs.forEach(function(c){subNames[c.path.replace(/\/$/,'').split('/').pop()]=1});
  node.names.forEach(function(f){if(/\.md$/i.test(f)||subNames[f])return;shown++;rows++;h+=arFileRow(f,'','—','—','','')})}
 var rest=Math.max(0,node.other-shown)+(node.more||0);
 if(rest){rows++;h+='<div class="ar-tr ar-fr still"><span class="ar-nm"><span class="ar-ft" style="background:#94A3B8">+'+arNum(rest)+'</span><span class="ar-fnm"><b>'+(shown?'다른 파일이 '+arNum(rest)+'개 더 있어요.':'글이 아닌 파일이 '+arNum(rest)+'개 있어요.')+'</b><small>이 화면에서는 개수만 보여요.</small></span></span><span class="ar-mu">—</span><span class="ar-mu">—</span></div>'}
 if(!rows)h+='<div class="empty">이 폴더는 비어 있어요.</div>';
 return h+'</div>'}

function arDriveHome(dr){var isC=arClientFn(),h='';
 var recent=S.d.docs.list.filter(function(d){return !isC(d.p+' '+d.title)}).sort(function(a,b){return b.mt-a.mt}).slice(0,6);
 h+='<h2 class="ar-h2">최근 파일</h2><div class="ar-grid ar-files">'+recent.map(function(d){return '<button class="ar-file" data-act="ar-doc" data-p="'+esc(d.p)+'" title="'+esc(d.p)+'"><div class="ar-thumb">'+arBadge(d.p,true)+'</div><b>'+esc(arBase(d.p))+'</b><span>'+esc(arDirName(arDirOf(d.p)))+' · '+esc(ago(d.mt))+'</span></button>'}).join('')+'</div>';
 h+='<h2 class="ar-h2">부서 폴더</h2><div class="ar-grid">'+arFdirs(dr.root).map(function(c){return '<button class="ar-card" data-act="ar-fdir" data-p="'+esc(c.path)+'">'+arFolderSvg(30)+'<b>'+esc(c.name)+'</b><span>'+esc(arCount(c))+'</span></button>'}).join('')+'</div>';
 if(dr.listed.length){h+='<h2 class="ar-h2">문서 목록에 오른 자료</h2><div class="ar-tbl ar-ltbl"><div class="ar-th"><span>자료</span><span>책임자</span><span>상태</span></div>'+dr.listed.map(function(o){var w=String(o.where||'').replace(/^\.\//,''),isDir=o.kind==='폴더',target=isDir?w.replace(/\/?$/,'/'):arDirOf(w),ok=!!arFind(dr.root,target);
   var inner='<span class="ar-nm">'+(isDir?arFolderSvg(20):arBadge(w))+'<span class="ar-fnm"><b>'+esc(o.name)+'</b><small>'+esc(w.replace(/^\.\.\//,AR_OUT+'/'))+(isDir&&o.files&&o.files.length?' · 안에 '+arNum(o.files.length+(o.more||0))+'개':'')+'</small></span></span><span class="ar-mu">'+esc(o.owner||'—')+'</span><span>'+(o.status?'<span class="chip">'+esc(o.status)+'</span>':'')+'</span>';
   return ok?'<button class="ar-tr" data-act="ar-fdir" data-p="'+esc(target)+'">'+inner+'</button>':'<div class="ar-tr still">'+inner+'</div>'}).join('')+'</div>'}
 return h}

function arFileTab(){var dr=arDrive(),path=S.gw_archive_fdir;if(path&&!arFind(dr.root,path))path=S.gw_archive_fdir='';
 return '<div class="ar-drive">'+arFnav(dr)+'<section class="ar-fmain scroll" id="ar-fmain" data-keep="ar-fmain"><div class="ar-pad">'+(path?arFolderView(dr,path):arDriveHome(dr))+'</div></section></div>'}

function arHtml(){var tab=S.gw_archive_tab==='file'?'file':'doc',n=arDocs().length;
 var tabs='<div class="tabs ar-tabs"><button class="tab'+(tab==='doc'?' on':'')+'" data-act="ar-tab" data-id="doc">문서 '+arNum(n)+'</button><button class="tab'+(tab==='file'?' on':'')+'" data-act="ar-tab" data-id="file">파일</button></div>';
 return '<div class="ar">'+tabs+(tab==='doc'?arDocTab():arFileTab())+'</div>'}

function arTop(id){var el=document.getElementById(id);if(el)el.scrollTop=0}
var AR_TITLE=cfg('screens.archive','자료실');
gwReg('archive',{
 title:AR_TITLE,menu:cfg('menu.labels.archive',AR_TITLE),icon:'library',
 html:arHtml,
 sig:function(){var D=S.d.docs,m=0,z=0,o=0;D.list.forEach(function(d){if(d.mt>m)m=d.mt;z+=d.sz||0});Object.keys(D.extra||{}).forEach(function(k){o+=D.extra[k]});return [D.list.length,m,z,o,D.others.length,arOrd.mt].join(':')},
 doc:function(){return S.gw_archive_tab==='doc'?S.gw_archive_doc:null},
 act:{
  'ar-tab':function(t){S.gw_archive_tab=t.getAttribute('data-id')==='file'?'file':'doc';render({bottom:false})},
  'ar-doc':function(t){var p=t.getAttribute('data-p');if(!S.docIdx[p])return;var dir=arDirOf(p);S.det['ar:'+dir]=true;dir.split('/').reduce(function(acc,seg){if(seg){acc+=seg+'/';S.det['ar:'+acc]=true}return acc},'');
   var tabChanged=S.gw_archive_tab!=='doc';S.gw_archive_tab='doc';S.gw_archive_doc=p;S.gw_archive_dir='';S.pane='main';render(tabChanged?{bottom:false}:{keep:true,bottom:false});arTop('ar-main')},
  'ar-dir':function(t){var p=t.getAttribute('data-p')||'';S.gw_archive_doc=null;S.gw_archive_dir=p;if(p)S.det['ar:'+p]=true;S.pane=p?'main':'side';render({keep:true,bottom:false});arTop('ar-main')},
  'ar-fdir':function(t){S.gw_archive_fdir=t.getAttribute('data-p')||'';render({keep:true,bottom:false});arTop('ar-fmain')},
  'ar-fav':function(t){var k=t.getAttribute('data-k'),i=S.gw_archive_fav.indexOf(k);if(i>=0)S.gw_archive_fav.splice(i,1);else S.gw_archive_fav.push(k);arSave();render({keep:true,bottom:false})}
 }
});
if(typeof document!=='undefined')document.addEventListener('input',function(e){var t=e.target;if(!t||!t.getAttribute||t.getAttribute('data-in')!=='gw_archive_q')return;S.gw_archive_q=t.value;var el=document.getElementById('ar-tree');if(el){el.innerHTML=arTreeHtml();el.scrollTop=0}});
})();
