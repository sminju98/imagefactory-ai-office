# 그룹웨어 화면 (gw/)

사내포털(`../office.py`)의 그룹웨어 메뉴는 이 폴더에 화면마다 따로 있어요. 한 화면은 한 사람만 고쳐요.

| 화면 | 메뉴 id | 파일 |
|---|---|---|
| 전자결재·결재함 | `approval` | `approval.js`, `approval.css` |
| 공지사항 | `notice` | `notice.js`, `notice.css` |
| 출근부 | `attend` | `attend.js`, `attend.css` |
| 자료실 | `archive` | `archive.js`, `archive.css` |
| 온보딩 | `onboard` | `onboard.js`, `onboard.css` |
| 대표 말씀 분류 보기(안건별·대상자별·시간순, 접두어 `ce-`) | `ceo` | `ceo.js`, `ceo.css` |

## 붙는 방법

- 서버는 페이지를 열 때마다 이 폴더의 `*.js`를 스크립트 끝(`boot()` 바로 앞)에, `*.css`를 스타일 끝에 붙여요. 서버를 다시 켜지 않아도 새로고침하면 바뀐 화면이 보여요.
- 화면은 `gwReg(id, {...})` 한 번으로 등록해요. 메뉴 순서는 `CFG.menu.order`, 화면 이름은 `CFG.screens`가 정해요.
- 회사마다 다른 값(문서 경로, 가릴 이름, 결재선 등)은 코드에 적지 않고 전역 `CFG`(company.json)에서 읽어요.

```js
gwReg('notice', {
  title: '공지사항',          // 위쪽 제목
  menu: '공지',               // 왼쪽 메뉴 글자(짧게, 4자 안쪽)
  icon: 'megaphone',          // ICON 이름: clipboard bulb gear window search brush megaphone flask shield chart people briefcase building crown rocket terminal lock scale database headset person chat board doc meet back pie coin box org rules library bolt memory slash robot puzzle plug spark
  html: function () { return '...'; },        // 화면 HTML 문자열
  badge: function () { return 0; },           // 메뉴 빨간 숫자(없으면 빼요)
  sig: function () { return '...'; },         // 이 값이 바뀔 때만 30초 새로 읽기 때 다시 그려요
  doc: function () { return S.gw_notice; },   // 본문이 필요한 문서 경로. 돌려주면 서버에서 본문을 받아 S.bodies[경로].body (실패하면 .err) 에 넣고 다시 그려요
  act: { 'nt-open': function (el) { S.gw_notice = el.getAttribute('data-p'); render({bottom:false}); } }
});
```

- 클릭은 `data-act="<이름>"`으로 받아요. 이름 앞에 화면 약자를 붙여 겹치지 않게 해요(`ap-`, `nt-`, `at-`, `ar-`, `ob-`).
- 상태는 `S.gw_<화면>_...`에 둬요. CSS 클래스도 같은 약자로 시작해요(`.ap-...`).
- 이미 있는 함수를 써요: `esc` `svg(name,px,color)` `nm(key)` `av(key,size)` `avs(keys,size)` `tm` `dt` `mdd` `ago` `cut` `plain` `empty(text)` `mdRender(src,cur)` `openDoc(p)` `goView(v)` `render(opts)`.
- 색은 `--bg --panel --line --ink --sub --accent --soft --ok --warn` 변수를 써요. 글씨 크기는 지금 포털과 같게 둬요(본문 14px).

## 쓸 수 있는 자료 (`S.d`)

| 자료 | 내용 |
|---|---|
| `S.d.board.cards[]` | 대표 지시사항. `no quote owner owners[] status col note sec prio said[]` |
| `S.d.board.backlog[]` | 우선순위 목록 |
| `S.d.docs.list[]` | team-docs 문서. `p`(경로) `title` `mt`(수정 시각 ms) `sz` `props`(문서 머리) `listed` |
| `S.d.sessions[]` | 부서(세션). `key title alive last files[{mt}] team[{d type t last run}]` |
| `S.d.people` | 사람 키 → `{n 이름, full, c 색, i 아이콘, kind}` |
| `S.d.org` | 조직도 트리 |
| `S.d.vendors[]` | 외주 작업 |
| `S.d.now` | 지금 시각(ms) |

## 지킬 것

- 실제 기록만 보여요. 근거 없는 도장·시각·읽음 수·체크는 만들지 않고 "미결"이나 빈 칸으로 둬요.
- 고객사 이름, 실명, 금액, 비밀값은 화면에 내지 않아요.
- 그룹웨어 회사 이름·로고·고유 배치는 가져오지 않아요. 결재 칸 격자, 도장, 폴더 트리 같은 공통 양식만 써요.
- 한 화면 한 목적, 두 번 누르면 원하는 문서에 닿게 해요. 문구는 짧은 해요체예요.
- 근거 자료: `../사내포털_회사처럼_조사.md` 4절.
