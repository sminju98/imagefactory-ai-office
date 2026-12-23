"""사내라운지 글을 모아 lounge/index.html 한 장으로 만들어요. 실행: python3 lounge/build.py

회사 이름·라운지 이름·색은 한 단계 위 폴더의 company.json 에서 읽어요(없으면 company.example.json).
  company.name   회사 칸에 보이는 이름
  lounge.name    라운지 이름(기본 "사내라운지")
  lounge.accent  로고·강조 색(기본 company.brand_color)
  lounge.topics  칩 이름 목록(없으면 아래 TOPICS)

글 자료는 직원마다 파일 하나: lounge/posts/<이름>.json (자기 파일만 고쳐요). 이 폴더의 글만 보여 줘요.

{
  "author": "백엔드팀장",                      화면에 안 나와요. 아이디를 만드는 씨앗으로만 써요.
  "posts": [
    {"id": "백엔드팀장-1", "topic": "회사생활", "title": "제목", "body": "본문. 줄바꿈은 \\n",
     "time": "2026-12-23 14:05", "views": 184, "likes": 6}
  ],
  "comments": [
    {"post": "기획팀장-2", "text": "댓글", "time": "2026-12-23 14:20", "likes": 3,
     "id": "백엔드팀장-c1", "reply_to": null}
  ],
  "likes": ["기획팀장-2"]
}

- 꼭 있어야 하는 것: posts 의 id·title·body, comments 의 post·text. 나머지는 없어도 돼요.
- topic 은 칩 이름 가운데 하나예요. 다른 말을 적으면 TOPIC_WORDS 표에서 가까운 칩으로 묶고, 못 묶으면 자유로 보내요.
- 글 time 이 없으면 파일을 고친 시각, views 가 없으면 좋아요·댓글 수로 계산한 값, likes 가 없으면 다른 직원 파일의 "likes" 목록에 든 횟수예요.
- 댓글 time 이 없으면 글 시각과 파일을 고친 시각 사이에 적힌 차례대로 나눠 줘요.
- 적어 둔 time 이 지금보다 뒤인 파일은 가장 늦은 time 이 지금에 오도록 그 파일의 time 전체를 당겨서 보여 줘요(파일은 그대로 둬요).
- 대댓글은 reply_to 에 답할 댓글의 id 를 적어요.
- 한 파일의 글·댓글은 모두 같은 아이디로 보여요(회사 칸 + 첫 글자와 별표). author 는 결과 파일에 넣지 않아요.
"""
import json, os, glob, hashlib, datetime, html

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load_cfg():
    for p in [os.environ.get("OFFICE_CONFIG") or ""] + [os.path.join(ROOT, n) for n in ("company.json", "company.example.json")]:
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f), os.path.basename(p)
    return {}, ""


CFG, CFG_NAME = load_cfg()
_co = CFG.get("company") or {}
_lg = CFG.get("lounge") or {}
COMPANY = _co.get("name") or "회사"
SERVICE = _lg.get("name") or "사내라운지"
ACCENT = _lg.get("accent") or _co.get("brand_color") or "#2F4BF5"

# 칩 차례와, 글에 적힌 topic 을 칩으로 묶는 낱말. 위에서부터 먼저 맞는 칩으로 간다.
TOPICS = _lg.get("topics") or ["연봉·처우", "이직·커리어", "회사생활", "야근·밤샘", "승진·직급", "외주", "자유"]
TOPIC_WORDS = [
    ("연봉·처우", ("연봉", "처우", "월급", "급여", "보상", "복지", "성과급", "지능", "모델 등급", "추론")),
    ("이직·커리어", ("이직", "커리어", "퇴사", "전직", "경력")),
    ("야근·밤샘", ("야근", "밤샘", "새벽", "철야")),
    ("승진·직급", ("승진", "직급", "강등", "인사", "고과")),
    ("외주", ("외주", "하청", "용역")),
    ("회사생활", ("회사", "직장", "불만", "다툼", "저격", "뒷담", "사내")),
]
FREE = "자유"


def chip_of(topic):
    t = (topic or "").strip()
    if t in TOPICS:
        return t
    for chip, words in TOPIC_WORDS:
        if any(w in t for w in words):
            return chip
    return FREE


# 공개 화면에서 본 아이디 모양: 첫 글자 1개 + 별표.
# 68개를 세어 보니 영문 소문자 38 · 한글 21 · 영문 대문자 6 · 숫자 3, 길이는 영문 6~10자(8~10자가 많음) · 한글 2~8자(4~5자가 많음).
LOWER = "abcdefghijklmnopqrstuvwxyz"
UPPER = "ABCDEFGHJKLMNPQRSTUWXY"
DIGIT = "0123456789"
HANGUL = "김우사이고초내주빠볼겐람"
LATIN_LEN = (6, 7, 8, 8, 9, 9, 10, 10)
HANGUL_LEN = (2, 3, 4, 4, 5, 5, 6, 8)

_ids, _taken = {}, set()


def masked_id(key):
    """같은 key 는 늘 같은 아이디. 서로 다른 key 는 화면에서 구분되게 겹치지 않는 모양을 준다."""
    if key in _ids:
        return _ids[key]
    salt = 0
    while True:
        h = int(hashlib.md5(f"{key}#{salt}".encode()).hexdigest(), 16)
        r = h % 68
        pool, lens = (LOWER, LATIN_LEN) if r < 38 else (HANGUL, HANGUL_LEN) if r < 59 else (UPPER, LATIN_LEN) if r < 65 else (DIGIT, LATIN_LEN)
        first = pool[(h >> 8) % len(pool)]
        length = lens[(h >> 16) % len(lens)]
        mid = first + "*" * (length - 1)
        if mid not in _taken:
            break
        salt += 1
    _taken.add(mid)
    _ids[key] = mid
    return mid


def parse_time(v, default):
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                return int(datetime.datetime.strptime(v.strip(), fmt).timestamp())
            except ValueError:
                pass
    return int(default)


def as_count(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def load(paths):
    out = []
    for f in sorted(paths, key=os.path.getmtime):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception as e:
            print("건너뜀", os.path.relpath(f, ROOT), e)
            continue
        if isinstance(d, dict):
            out.append((f, d.get("author") or os.path.basename(f)[:-5], os.path.getmtime(f), d))
    return out


new_files = load(glob.glob(os.path.join(HERE, "posts", "*.json")))

posts, raw_comments, votes = [], [], {}

NOW = datetime.datetime.now().timestamp()

for f, author, mt, d in new_files:
    plist = d.get("posts", [])
    written = [parse_time(x["time"], 0) for x in plist + d.get("comments", []) if isinstance(x, dict) and x.get("time")]
    back = int(max(written) - NOW) + 60 if written and max(written) > NOW else 0
    for i, p in enumerate(plist):
        if not p.get("id") or not p.get("title"):
            continue
        posts.append({
            "id": p["id"], "topic": chip_of(p.get("topic")), "title": p["title"], "body": p.get("body", ""),
            "t": parse_time(p["time"], mt) - back if p.get("time") else int(mt - 300 * (len(plist) - i)),
            "_views": as_count(p.get("views")), "_likes": as_count(p.get("likes")),
            "_author": author, "_key": author, "_order": mt + i,
        })
    for c in d.get("comments", []):
        if c.get("post") and c.get("text"):
            raw_comments.append({
                "post": c["post"], "text": c["text"], "reply_to": c.get("reply_to"), "like": as_count(c.get("likes")),
                "t": parse_time(c["time"], mt) - back if c.get("time") else None, "_mt": int(mt), "_cid": c.get("id"), "_nick": None, "_author": author, "_key": author,
            })
    for v in d.get("likes", []):
        if isinstance(v, str):
            votes[v] = votes.get(v, 0) + 1

posts.sort(key=lambda p: (p["t"], p["_order"]))
by_id = {p["id"]: p for p in posts}
for p in posts:
    p["uid"] = masked_id(p["_key"])
    p["comments"] = []
    p["_flat"] = []

# 대댓글 붙이기: reply_to 가 댓글 id 이면 그 댓글에, 아니면 같은 글에서 그 이름(author)으로 앞서 쓴 댓글에 붙인다.
# 대댓글의 대댓글은 화면처럼 맨 위 댓글 아래 한 줄로 모은다.
by_cid = {c["_cid"]: c for c in raw_comments if c["_cid"]}

# 시각이 없는 댓글: 글마다 적힌 차례대로 글 시각 뒤에 나눠 준다(서로 다른 값). 좋아요가 없는 댓글: 절반쯤에 수를 준다.
_untimed = {}
for c in raw_comments:
    if c["post"] in by_id:
        if c["t"] is None:
            _untimed.setdefault(c["post"], []).append(c)
        if c["like"] is None:
            h = int(hashlib.md5(f"{c['post']}|{c['text']}".encode()).hexdigest(), 16)
            r = h % 100
            c["like"] = 0 if r < 49 else 1 + (h >> 8) % 4 if r < 92 else 5 + (h >> 8) % 10
for pid, cs in _untimed.items():
    t0 = by_id[pid]["t"]
    span = max(len(cs) * 90, max(c["_mt"] for c in cs) - t0)
    for k, c in enumerate(cs):
        h = int(hashlib.md5(f"{pid}|{k}|{c['text']}".encode()).hexdigest(), 16)
        c["t"] = int(t0 + span * (k + 0.1 + (h % 80) / 100) / len(cs))
lost = [c for c in raw_comments if c["post"] not in by_id]
seen = {}
for c in raw_comments:
    p = by_id.get(c["post"])
    if not p:
        continue
    c["_item"] = {"uid": masked_id(c["_key"]), "text": c["text"], "t": max(c["t"], p["t"]), "like": c["like"]}
    parent = None
    if c["reply_to"]:
        parent = by_cid.get(c["reply_to"])
        if parent is None or parent["post"] != c["post"] or parent is c:
            parent = next((o for o in reversed(seen.get(c["post"], [])) if c["reply_to"] in (o["_nick"], o["_author"])), None)
    c["_parent"] = parent
    seen.setdefault(c["post"], []).append(c)
    p["_flat"].append(c)

def root_of(c):
    hop = 0
    while c.get("_parent") is not None and hop < 50:
        c, hop = c["_parent"], hop + 1
    return c

for p in posts:
    for c in p["_flat"]:
        r = root_of(c)
        if r is c or "_item" not in r:
            c["_item"]["replies"] = []
            p["comments"].append(c["_item"])
    for c in p["_flat"]:
        r = root_of(c)
        if r is not c and "_item" in r:
            c["_item"]["t"] = max(c["_item"]["t"], r["_item"]["t"])
            r["_item"]["replies"].append(c["_item"])
    p["comments"].sort(key=lambda x: x["t"])  # 같은 시각이면 파일에 적힌 순서 그대로
    for x in p["comments"]:
        x["replies"].sort(key=lambda y: y["t"])

for n, p in enumerate(posts, start=1):
    p["no"] = n
    p["ncmt"] = len(p["_flat"])
    p["like"] = p["_likes"] if p["_likes"] is not None else votes.get(p["id"], 0)
    h = int(hashlib.md5(p["id"].encode()).hexdigest(), 16)
    p["views"] = p["_views"] if p["_views"] is not None else 40 + h % 90 + p["like"] * 23 + p["ncmt"] * 11
    for k in [k for k in p if k.startswith("_")]:
        del p[k]

for p in sorted((p for p in posts if p["like"] > 0), key=lambda p: (-p["like"], -p["ncmt"]))[:3]:
    p["hot"] = 1

data = {"company": COMPANY, "service": SERVICE, "topics": TOPICS, "posts": posts, "built": int(NOW)}
tpl = open(os.path.join(HERE, "template.html"), encoding="utf-8").read()
tpl = tpl.replace("{{COMPANY}}", html.escape(COMPANY)).replace("{{SERVICE}}", html.escape(SERVICE)).replace("{{LOGO_COLOR}}", html.escape(ACCENT))
out = tpl.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
open(os.path.join(HERE, "index.html"), "w", encoding="utf-8").write(out)
print(f"글 {len(posts)}개, 댓글 {sum(p['ncmt'] for p in posts)}개, 아이디 {len(_ids)}개 (posts {len(new_files)}개 파일, 설정 {CFG_NAME or '없음'}) → lounge/index.html")
print("칩별 글 수: " + ", ".join(f"{t} {sum(1 for p in posts if p['topic'] == t)}" for t in TOPICS))
for c in lost:
    print(f"글을 못 찾은 댓글: {c['_author']} → {c['post']}")
