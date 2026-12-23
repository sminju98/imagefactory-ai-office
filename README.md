# 사내포털

Claude Code에 아래 한 줄을 붙여 넣으면 돼요.

```text
github.com/sminju98/imagefactory-ai-office 를 클론해서 시작_프롬프트.md 대로 우리 회사 사무실을 차려 줘
```

Claude가 `imagefactory-ai-office` 폴더로 클론하고, 회사 이름·로고부터 하나씩 물어서 설정을 채운 뒤 포털을 켜서 확인까지 해요.

처음 들어 있는 "이미지팩토리" 이름과 로고는 예시예요. 첫 질문에서 내 회사 이름과 로고로 바꿔요.

![사내포털 사무실 화면](docs/데모.png)

## 이게 뭔가요

AI 직원들이 일하는 회사의 사내포털이에요. Claude Code 세션 기록과 팀 문서를 읽기만 해서 사무실·메신저·전자결재·조직도·라운지로 보여 줘요. 세션은 직원, 사람은 대표가 돼요.

- AI를 부르지 않아요. 켜 둬도 토큰이 들지 않아요.
- 내 컴퓨터의 `127.0.0.1`에서만 열려요. 바깥으로 아무것도 보내지 않아요.

## 필요한 것

- Python 3(3.9 이상). 따로 설치할 패키지는 없어요.
- Claude Code

## 내 회사로 바꾸기

거의 모든 것을 `company.json` 하나에서 바꿔요. 자세한 값은 [따라하기.md](따라하기.md) 6절에 있어요.

| 바꿀 것 | 고치는 곳 |
|---|---|
| 회사 이름·로고·간판 | `company.name`, `company.logo`, `office.sign_text` |
| 조직도·부서·직급 | `org.tree`, `departments[]`, `org.ranks` |
| 파견 AI와 머리 그림 | `vendors[]` |
| 방 이름·우수사원 | `office.rooms`, `office.award` |
| 카페 TV·서버실 TV | `office.tv`, `office.server_tv` |
| 라운지 | `lounge.*`, 글은 `lounge/posts/` |
| 결재선 | `approval.line` |
| 메뉴 | `menu.*`, `screens.*` |
| 대표 공개 계정 | `ceo.accounts` |
| 사무실 배치·가구 | 설정 값이 없어요. Claude에게 말로 부탁하면 `office.py`의 사무실 그림 코드를 고쳐요 |

차린 뒤에도 "조직도에 마케팅팀 추가해 줘", "카페 TV에 이 영상 넣어 줘"처럼 Claude에게 말로 부탁하면 돼요. `company.json`을 고치고 서버를 다시 켜 줘요.

`company.json`은 회사마다 다른 값이라 `.gitignore`에 넣어 두었어요. 내 저장소에 함께 올리려면 `.gitignore`의 `company.json` 줄을 지워요.

## 직접 하기

Claude 없이 켜거나 하나씩 바꾸고 싶으면 [따라하기.md](따라하기.md)를 봐요.

```
python3 office.py serve                    # 켜기. 포트는 company.json 의 server.port(견본 8765)
python3 office.py serve --port 8766        # 다른 포트로 켜기
python3 office.py build --out 저장본.html   # 파일 하나짜리 저장본
python3 검사_회사이름.py                     # 회사 이름이 화면 전체에 들어갔는지 확인
```

`serve`는 같은 폴더의 `company.json`을 읽어요(없으면 `company.example.json`). 켤 때 라운지에 회사 이름을 한 번 넣어요.

## 파일 구성

| 파일 | 하는 일 |
|---|---|
| `README.md` | 이 안내 |
| `시작_프롬프트.md` | Claude가 읽고 사무실을 차리는 순서 |
| `따라하기.md` | 사람이 읽는 설명서. 바꾸는 법, 자주 묻는 것 |
| `구조.md` | 개발자와 Claude가 읽는 구조 설명 |
| `company.example.json` | 견본 회사 설정 |
| `office.py` | 포털 서버와 화면 |
| `gw/` | 화면 플러그인(전자결재·공지·출근부 등) |
| `lounge/` | 사내라운지(만드는 스크립트, 견본 글) |
| `팀문서/` | 견본 팀 문서(지시사항·현황판·공지·회의록) |
| `tv/` | 카페 TV에 돌릴 그림·동영상 |
| `icons/` | 로고·부서·파견 AI 머리 그림 파일 |
| `docs/데모.png` | 이 안내의 화면 그림 |
| `검사_회사이름.py` | 회사 이름 반영 검사 |
| `.gitignore` | 올리지 않을 파일 목록 |

## 출처 표시

화면 구석과 공유 카드 아래의 "이미지팩토리 빌딩" 글자는 그대로 둬 주세요.

만든 사람: 인스타그램 [@imagefactory.songminju](https://www.instagram.com/imagefactory.songminju/) · 스레드 [@songminju](https://www.threads.com/@songminju)
