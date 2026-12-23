#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""사내포털. 세션 기록·현황판·장부·문서·규칙 파일을 읽기만 해서 메신저·보드·문서·회의록·부서 현황·조직도·사내 규정·사내 라이브러리·사무실로 보여 줘요.

AI를 부르지 않아요(토큰 0). 이 Mac 안의 파일과 `ps` 결과만 읽어요. 쓰는 곳은 이 폴더의 `.cache/`와 `--out` 파일뿐이에요.

  python3 office.py serve --port 8765         # 127.0.0.1 에서만 열려요
  python3 office.py build --out snapshot.html  # 파일 하나짜리 저장본
  python3 office.py find "검색어" [--who 대표|세션 이름] [--where 대표말|메신저|장부|문서|회의|일감] [--limit N]

자세한 설명은 같은 폴더 README.md 에 있어요.
"""
import argparse
import calendar
import glob
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))


def nfc(s):
    return unicodedata.normalize("NFC", s) if isinstance(s, str) else s


# ───────────────────────── 회사 설정(company.json) ─────────────────────────
# 회사마다 다른 값은 같은 폴더 company.json 하나에서 읽어요. 없으면 company.example.json 을 써요.
# OFFICE_CONFIG 환경 변수로 다른 설정 파일을 고를 수 있어요.
BUILDING = "이미지팩토리 빌딩"


def _load_cfg():
    for p in [os.environ.get("OFFICE_CONFIG") or "", os.path.join(HERE, "company.json"), os.path.join(HERE, "company.example.json")]:
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f), os.path.abspath(p)
    return {}, ""


CFG, CFG_PATH = _load_cfg()
CFG_DIR = os.path.dirname(CFG_PATH) if CFG_PATH else HERE


def cfg(path, default=None):
    cur = CFG
    for k in path.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur if cur is not None else default


def cfg_path(p):
    """설정에 적은 경로를 실제 경로로 바꿔요. ./ 와 상대 경로는 설정 파일 폴더 기준, ~ 는 홈 폴더예요."""
    p = nfc(p or "").strip()
    if not p:
        return ""
    p = os.path.expanduser(p)
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(CFG_DIR, p))


HOME = os.path.expanduser("~")
CLAUDE_HOME = cfg_path(cfg("paths.claude_home", "~/.claude"))
SESS = CLAUDE_HOME + "/sessions/"
DOCS = cfg_path(cfg("paths.docs_root", "./팀문서")) or os.path.join(HERE, "팀문서")
ROOT = os.path.dirname(DOCS)
REPO = cfg_path(cfg("paths.repo_root", ""))
# Claude Code 는 작업 폴더 경로의 영문·숫자 아닌 글자를 - 로 바꾼 이름으로 기록 폴더를 만들어요.
PROJ = (cfg_path(cfg("paths.claude_project_dir", "")) or
        os.path.join(CLAUDE_HOME, "projects", re.sub(r"[^A-Za-z0-9]", "-", REPO or HERE))) + "/"


def doc_path(key, default):
    rel = cfg("docs." + key, default) or ""
    return os.path.join(DOCS, rel) if rel else ""


BOARD = doc_path("board", "보고/현황판.md")
LEDGER = doc_path("ledger", "보고/지시사항.md")
README = doc_path("readme", "README.md")
CACHE = os.path.join(HERE, ".cache", "office_cache.json")
CACHE_VER = 4
BUSY_SEC = int(cfg("server.busy_sec", 180))
TEXT_CAP = 20000
CEO_LABEL = cfg("ceo.label", "대표")
CEO_NAMES = [nfc(x) for x in cfg("ceo.names", [CEO_LABEL])] + [CEO_LABEL, "ceo"]
MEET_DIR = (cfg("docs.meeting_dir", "회의/") or "회의/").strip("/")


# ───────────────────────── 사람(역할) ─────────────────────────
# 키, 닉네임, 색, 그림, 이 사람으로 보는 이름들(세션 제목이 바뀌어도 한 사람으로 묶어요)
def _icon_name(v):
    return v if isinstance(v, str) else "person"


ROLES = [(d["key"], nfc(d.get("name") or d["key"]), d.get("color") or "#64748B", _icon_name(d.get("icon")),
          [nfc(a) for a in d.get("aliases", [])]) for d in cfg("departments", []) if d.get("key")]
VENDOR_CFG = [v for v in cfg("vendors", []) if v.get("key") and not v.get("off")]
VENDORS = [(v["key"], nfc(v.get("name") or v["key"]), v.get("color") or "#64748B", "terminal",
            [nfc(a) for a in v.get("aliases", [])] + ([v["call"]["cmd"]] if (v.get("call") or {}).get("cmd") else []))
           for v in VENDOR_CFG]
VENDOR_NAME = {k: n for k, n, *_ in VENDORS}
ROLE_NICK = {k: n for k, n, _c, _i, _a in ROLES}
ALIAS = {}
for _k, _n, _c, _i, _al in ROLES:
    for _a in _al + [_n]:
        ALIAS[nfc(_a)] = _k


def _owner_table():
    words = {}
    for k, n, _c, _i, al in ROLES + VENDORS:
        for w in [n] + al:
            w = re.sub(r"\s+", "", nfc(w))
            if w and w not in words:
                words[w] = k
    for w in cfg("all_words", ["전체", "전원"]):
        words[re.sub(r"\s+", "", nfc(w))] = "all"
    keys = sorted(words, key=len, reverse=True)
    rx = re.compile("|".join(r"\s*".join(re.escape(ch) for ch in w) for w in keys)) if keys else re.compile(r"(?!x)x")
    return rx, words


OWNER_RE, OWNER_KEY = _owner_table()
SUBAGENT_ID = re.compile(r"^a[0-9a-f]{16}$")


def clean_name(name):
    s = nfc(name or "").strip()
    s = re.sub(r"\s*\[[0-9a-f]{4,8}\]\s*$", "", s)
    s = re.sub(r"\s*\(fork\)\s*$", "", s)
    return s.strip()


TITLE_TAIL = re.compile(r"\s*(" + "|".join(re.escape(w) for w in sorted(cfg("org.title_tails", ["팀장", "담당"]), key=len, reverse=True)) + ")$")
_role_memo = {}


def role_of(name, loose=False):
    key = (name, loose)
    if key not in _role_memo:
        _role_memo[key] = _role_of(name, loose)
    return _role_memo[key]


def _role_of(name, loose):
    """이름이 정해 둔 별명과 똑같을 때만 그 사람으로 봐요. 직함(팀장·실장·본부장)과 괄호 설명은 떼고 한 번 더 봐요."""
    s = clean_name(name)
    if s in ALIAS:
        return ALIAS[s]
    s = short_name(s)
    if s in ALIAS:
        return ALIAS[s]
    bare = TITLE_TAIL.sub("", s).strip()
    if bare and bare != s and bare in ALIAS:
        return ALIAS[bare]
    return None


def short_name(name):
    s = clean_name(name)
    if s in ALIAS:
        return s
    return re.sub(r"\s*[(（][^)）]*[)）]\s*$", "", s).strip() or s


def person_key(name):
    """정해 둔 사람이면 그 열쇠, 아니면 새 사람(x:이름)으로 봐요."""
    return role_of(name) or ("x:" + (short_name(name) or "알 수 없는 세션"))


EXTRA_LOOKS = [(r"데이터\s*분석|분석", "#2563EB", "pie"), (r"보안", "#1E3A8A", "lock"), (r"법무|계약", "#A21CAF", "scale"),
               (r"DBA|DB|인프라|서버|배포", "#0891B2", "database"), (r"운영|고객|응대|상담|CS", "#E11D48", "headset"),
               (r"재무|회계|정산", "#15803D", "coin"), (r"총무", "#57534E", "box")]
EXTRA_COLORS = ["#0E7490", "#9D174D", "#4D7C0F", "#6D28D9", "#C2410C", "#1E40AF", "#047857", "#86198F"]


def extra_look(name):
    """새로 들어온 직무는 직무별로 정해 둔 색·그림을 줘요. 정해 둔 게 없으면 이름으로 색을 골라요."""
    for rx, color, icon in EXTRA_LOOKS:
        if re.search(rx, name):
            return color, icon
    return EXTRA_COLORS[sum(ord(ch) for ch in name) % len(EXTRA_COLORS)], "person"


def owners_of(text):
    out = []
    for m in OWNER_RE.finditer(nfc(text or "")):
        k = OWNER_KEY.get(re.sub(r"\s+", "", m.group(0)) if m.group(0) not in OWNER_KEY else m.group(0))
        if k and k not in out:
            out.append(k)
    return out


def who_key(word):
    """find --who 에 적은 말을 사람 키로 바꿔요."""
    w = clean_name(word)
    if w in CEO_NAMES:
        return "ceo"
    for k, _n, _c, _i, al in VENDORS:
        if w.lower() in [a.lower() for a in al] or w == _n:
            return k
    if w in ("팀원", "서브에이전트"):
        return "team"
    return person_key(w)


# ───────────────────────── 글 다듬기 ─────────────────────────
SECRET_RES = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),
    re.compile(r"\bya29\.[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(?<=bearer )[A-Za-z0-9._\-]{12,}"),
]
KV_RE = re.compile(r"(?i)((?:password|passwd|비밀번호|비번|secret|token|api[_-]?key|private[_-]?key)[\w]*[\"']?\s*[:=]\s*[\"'`]?)([^\s\"'`,)]{8,})")


def redact(s):
    if not s:
        return s
    for rx in SECRET_RES:
        s = rx.sub("[가림]", s)
    return KV_RE.sub(lambda m: m.group(0) if re.fullmatch(r"[\d,.]+", m.group(2)) else m.group(1) + "[가림]", s)


def cap(s):
    return s if len(s) <= TEXT_CAP else s[:TEXT_CAP] + "\n…(너무 길어서 뒤는 잘랐어요)"


def clean_human(s):
    s = re.sub(r"<system-reminder>.*?</system-reminder>", "", s, flags=re.S)
    s = re.sub(r"<pasted_content[^>]*>", "\n[붙여 넣은 글]\n", s).replace("</pasted_content>", "\n")
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def cut_trailer(s):
    i = s.find("<artifact-content-authored-by-others/>")
    return (s[:i] if i >= 0 else s).strip()


def ts_ms(s):
    try:
        ms = int(s[20:23]) if len(s) >= 23 and s[19] == "." else 0
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) * 1000 + ms
    except Exception:
        return 0


def match_key(s):
    return re.sub(r"\s+", "", s[:700])[:240]


def norm_loose(s):
    return re.sub(r"[\W_]+", "", nfc(s[:8000]))


def short(s, n):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def today_start_ms():
    lt = time.localtime()
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)) * 1000)


# ───────────────────────── 외주 도구 찾기(company.json vendors[].call) ─────────────────────────
def _call_rx(c):
    cmd, after = re.escape(c.get("cmd") or ""), (c.get("after") or "").strip()
    tail = (r"[^\n]*?(?<=\s)" + re.escape(after) + r"(?=[=\s]|$)") if after.startswith("-") else (
        (r"\s+" + re.escape(after) + r"\b") if after else r"\b")
    return re.compile(r"(?<![\w\"'\-])(?:[\w/.~\-]*/)?" + cmd + tail)


VENDOR_CALL = {v["key"]: dict(v["call"], rx=_call_rx(v["call"])) for v in VENDOR_CFG if (v.get("call") or {}).get("cmd")}
VENDOR_BYTES = [c["cmd"].encode("utf-8") for c in VENDOR_CALL.values()]


def shell_vars(cmd):
    out = {}
    for m in re.finditer(r"(?:^|[\s;])([A-Za-z_]\w*)=(\"[^\"\n]*\"|'[^'\n]*'|[^\s;\"']+)", cmd):
        out[m.group(1)] = m.group(2).strip("\"'")
    return out

def expand(val, env):
    val = val.strip("\"'")
    for _ in range(3):
        val2 = re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda m: env.get(m.group(1), m.group(0)), val)
        if val2 == val:
            break
        val = val2
    return val


def redirect_target(seg):
    """따옴표 밖에 있는 `> 파일` 만 찾아요. 질문 글 안의 > 표시는 건너뛰어요."""
    quote, i, n = "", 0, len(seg)
    while i < n:
        ch = seg[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == ">" and seg[i - 1:i] not in ("2", "&", ">") and seg[i + 1:i + 2] not in ("&", ">"):
            m = re.match(r"\s*(\"[^\"\n]+\"|'[^'\n]+'|[^\s;|&]+)", seg[i + 1:])
            if m:
                return m.group(1)
        i += 1
    return ""


def job_bits(cmd, vendor, from_ps=False):
    """명령 한 줄에서 작업 폴더·결과 파일·짧은 질문을 뽑아요."""
    env = shell_vars(cmd)
    call = VENDOR_CALL.get(vendor) or {}
    m = call["rx"].search(cmd) if call else None
    seg = cmd[m.start():] if m else cmd
    folder = out = ""
    arg = r"(\"[^\"\n]+\"|'[^'\n]+'|[^\s;|&]+)"
    after = call.get("after") or ""
    dir_flags, out_flags = call.get("dir_flags") or [], call.get("out_flags") or []
    head = seg[:seg.find(" " + after)] if from_ps and after.startswith("-") and (" " + after) in seg else seg
    c = re.search(r"\s(?:" + "|".join(map(re.escape, dir_flags)) + r")\s+" + arg, head) if dir_flags else None
    o = re.search(r"\s(?:" + "|".join(map(re.escape, out_flags)) + r")\s+" + arg, seg) if out_flags else None
    if not c:
        cds = re.findall(r"(?:^|[;&\n]\s*)cd\s+" + arg, cmd[: m.start() if m else len(cmd)])
        folder = expand(cds[-1], env) if cds else ""
    else:
        folder = expand(c.group(1), env)
        if "$PWD" in folder or folder in (".", "$(pwd)"):
            cds = re.findall(r"(?:^|[;&\n]\s*)cd\s+" + arg, cmd[: m.start() if m else len(cmd)])
            folder = expand(cds[-1], env) if cds else ""
    if o:
        out = expand(o.group(1), env)
    elif not out_flags and not from_ps:
        out = expand(redirect_target(seg), env)
    q = short(redact(seg), 160)
    return short(redact(folder), 120), short(redact(out), 120), q


_ps_memo = [0, None]


def list_procs():
    if _ps_memo[1] is None or time.time() - _ps_memo[0] > 12:
        _ps_memo[0], _ps_memo[1] = time.time(), _list_procs()
    return _ps_memo[1]


def _list_procs():
    """ps 로 지금 돌고 있는 외주 도구(company.json vendors[].call)를 찾아요. 읽기만 해요."""
    try:
        txt = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,lstart=,command="], capture_output=True, text=True,
                             errors="replace", timeout=10).stdout
    except Exception:
        return [], {}
    rows, parent = [], {}
    for line in txt.splitlines():
        p = line.split(None, 7)
        if len(p) < 8:
            continue
        try:
            pid, ppid = int(p[0]), int(p[1])
            start = int(time.mktime(time.strptime(" ".join(p[2:7]), "%a %b %d %H:%M:%S %Y")) * 1000)
        except Exception:
            continue
        parent[pid] = ppid
        cmd = p[7]
        heads = [os.path.basename(t) for t in cmd.split(None, 3)[:3]]
        vendor = None
        for vk, c in VENDOR_CALL.items():
            if c["cmd"] in heads and c["rx"].search(cmd[:4000]) and not any(x in cmd[:200] for x in c.get("skip") or []):
                vendor = vk
                break
        if vendor:
            rows.append({"pid": pid, "ppid": ppid, "t": start, "v": vendor, "cmd": cmd.replace("\\012", "\n")})
    pids = {r["pid"] for r in rows}
    rows = [r for r in rows if r["ppid"] not in pids]
    for r in rows:
        key = (r["pid"], r["t"])
        if key not in _cwd_memo:
            try:
                out = subprocess.run(["lsof", "-a", "-p", str(r["pid"]), "-d", "cwd", "-Fn"], capture_output=True, text=True,
                                     errors="replace", timeout=6).stdout
                _cwd_memo[key] = next((nfc(l[1:]) for l in out.splitlines() if l.startswith("n/")), "")
            except Exception:
                _cwd_memo[key] = ""
        r["cwd"] = _cwd_memo[key]
    return rows, parent


_cwd_memo = {}


def same_dir(a, b):
    if not a or not b:
        return False
    return nfc(os.path.expanduser(a)).rstrip("/") == nfc(os.path.expanduser(b)).rstrip("/")


# ───────────────────────── 세션 기록 읽기 ─────────────────────────
def live_sessions():
    out = {}
    for f in glob.glob(SESS + "*.json"):
        try:
            j = json.load(open(f, encoding="utf-8"))
            pid = int(j["pid"])
            try:
                os.kill(pid, 0)
                alive = True
            except PermissionError:
                alive = True
            except Exception:
                alive = False
            out[j["sessionId"]] = {"pid": pid, "host": j.get("hostSessionId") or "", "name": nfc(j.get("name") or ""), "alive": alive}
        except Exception:
            continue
    return out


USE_TS = re.compile(rb'"timestamp":"([0-9T:.\-]+Z?)"')
USE_ID = re.compile(rb'"message":\{"model":"[^"]*","id":"([^"]+)"')
USE_IN = re.compile(rb'"input_tokens":(\d+)')
USE_OUT = re.compile(rb'"output_tokens":(\d+)')
USE_CC = re.compile(rb'"cache_creation_input_tokens":(\d+)')


class Scanner:
    """기록 파일을 이어 읽어요. 파일마다 읽은 위치를 기억해서 다음에는 새로 붙은 부분만 읽어요."""

    def __init__(self, use_cache=True):
        self.files = {}
        self.dirty = False
        self.use_cache = use_cache
        self.last_save = 0
        self.agent_meta = {}
        self.usage = {}
        if use_cache:
            self._load()

    def _load(self):
        try:
            j = json.load(open(CACHE, encoding="utf-8"))
            if j.get("v") == CACHE_VER and j.get("proj") == PROJ:
                self.files = j["files"]
                self.usage = j.get("usage") or {}
        except Exception:
            self.files = {}

    def save(self, force=False):
        if not self.use_cache or not self.dirty:
            return
        if not force and time.time() - self.last_save < 300:
            return
        try:
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            tmp = CACHE + ".%d.tmp" % os.getpid()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"v": CACHE_VER, "proj": PROJ, "files": self.files, "usage": self.usage}, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, CACHE)
            self.dirty = False
            self.last_save = time.time()
        except Exception:
            pass

    def scan(self):
        seen = set()
        for path in sorted(glob.glob(PROJ + "*.jsonl")):
            name = os.path.basename(path)
            seen.add(name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            fs = self.files.get(name)
            if fs is None or st.st_size < fs["off"]:
                fs = self.files[name] = {"off": 0, "titles": [], "pend": False, "ev": [], "jobs": [], "open": {}}
            fs["mt"], fs["sz"] = st.st_mtime, st.st_size
            if st.st_size > fs["off"]:
                self._read(path, fs)
                self.dirty = True
        for name in [n for n in self.files if n not in seen]:
            del self.files[name]
            self.dirty = True
        self.scan_usage()

    # 오늘·어제 토큰과 도구 사용 수. 이틀 넘게 안 바뀐 파일은 읽지 않아요.
    def scan_usage(self):
        keep = set()
        old = time.time() - 2 * 86400
        for path in glob.glob(PROJ + "*.jsonl") + glob.glob(PROJ + "*/subagents/agent-*.jsonl"):
            rel = path[len(PROJ):]
            keep.add(rel)
            try:
                st = os.stat(path)
            except OSError:
                continue
            u = self.usage.get(rel)
            if u is None or st.st_size < u["off"]:
                u = self.usage[rel] = {"off": 0, "day": {}, "lid": ""}
                if st.st_mtime < old:
                    u["off"] = st.st_size
            if st.st_size > u["off"]:
                self._count(path, u)
                self.dirty = True
        for rel in [r for r in self.usage if r not in keep]:
            del self.usage[rel]
        cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - 3 * 86400))
        for u in self.usage.values():
            for d in [d for d in u["day"] if d < cut]:
                del u["day"][d]

    def use_of(self, sids):
        out = {}
        for rel, u in self.usage.items():
            sid = rel.split("/", 1)[0]
            if sid.endswith(".jsonl"):
                sid = sid[:-6]
            if sid not in sids:
                continue
            for d, (tok, tools) in u["day"].items():
                r = out.setdefault(d, [0, 0])
                r[0] += tok
                r[1] += tools
        return out

    def _count(self, path, u):
        try:
            with open(path, "rb") as f:
                f.seek(u["off"])
                rest = b""
                while True:
                    chunk = f.read(16 * 1024 * 1024)
                    if not chunk:
                        break
                    data = rest + chunk
                    cut = data.rfind(b"\n")
                    if cut < 0:
                        rest = data
                        continue
                    rest = data[cut + 1:]
                    for raw in data[:cut].split(b"\n"):
                        if b'"usage":{' not in raw or b'"type":"assistant"' not in raw:
                            continue
                        m = USE_TS.search(raw)
                        if not m:
                            continue
                        try:
                            day = time.strftime("%Y-%m-%d", time.localtime(ts_ms(m.group(1).decode()) / 1000))
                        except Exception:
                            continue
                        rec = u["day"].setdefault(day, [0, 0])
                        rec[1] += raw.count(b'"type":"tool_use"')
                        mid = USE_ID.search(raw)
                        mid = mid.group(1).decode() if mid else ""
                        if mid and mid == u["lid"]:
                            continue
                        u["lid"] = mid
                        ub = raw[raw.find(b'"usage":{'):]
                        for k in (USE_IN, USE_OUT, USE_CC):
                            mk = k.search(ub[:600])
                            if mk:
                                rec[0] += int(mk.group(1))
                    u["off"] += cut + 1
        except OSError:
            pass

    def _read(self, path, fs):
        try:
            with open(path, "rb") as f:
                f.seek(fs["off"])
                rest = b""
                while True:
                    chunk = f.read(32 * 1024 * 1024)
                    if not chunk:
                        break
                    data = rest + chunk
                    cut = data.rfind(b"\n")
                    if cut < 0:
                        rest = data
                        continue
                    rest = data[cut + 1:]
                    for raw in data[:cut].split(b"\n"):
                        try:
                            self._line(fs, raw)
                        except Exception:
                            continue
                    fs["off"] += cut + 1
        except OSError:
            pass

    def _line(self, fs, raw):
        if raw.startswith(b'{"type":"custom-title"'):
            t = clean_name(json.loads(raw).get("customTitle") or "")
            if t and (not fs["titles"] or fs["titles"][-1] != t):
                fs["titles"].append(t)
            return
        if not raw.startswith(b'{"parentUuid"'):
            return
        head = raw[:420]
        if b'"message":{"model"' in head[:220]:
            want = (fs["pend"] and b'"type":"text"' in raw) or b'"name":"SendMessage"' in raw or (
                b'"name":"Bash"' in raw and any(x in raw for x in VENDOR_BYTES))
            if want:
                self._assistant(fs, json.loads(raw))
            return
        if b'"tool_use_id":"' in head or b'"type":"tool_result"' in head:
            if fs["open"]:
                m = re.search(rb'"tool_use_id":"(toolu_\w+)"', head)
                if m and m.group(1).decode() in fs["open"]:
                    self._tool_result(fs, json.loads(raw), m.group(1).decode())
            return
        if b'"attachment":{' in head[:200]:
            if b'"queued_command"' not in head:
                return
            j = json.loads(raw)
            a = j.get("attachment") or {}
            if j.get("isSidechain") or a.get("type") != "queued_command":
                return
            self._prompt(fs, j, a.get("origin"), a.get("prompt"))
            return
        if b'"type":"user"' in head:
            j = json.loads(raw)
            if j.get("isSidechain") or j.get("type") != "user":
                return
            self._prompt(fs, j, j.get("origin"), (j.get("message") or {}).get("content"))

    def _base(self, fs, j, kind, text):
        return {"k": kind, "u": j.get("uuid") or "", "t": ts_ms(j.get("timestamp") or ""), "ti": len(fs["titles"]) - 1,
                "x": cap(redact(text))}

    def _prompt(self, fs, j, origin, content):
        kind = origin.get("kind") if isinstance(origin, dict) else None
        if kind == "human":
            if isinstance(content, list):
                parts = [x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text"]
                n_img = sum(1 for x in content if isinstance(x, dict) and x.get("type") == "image")
                text = "\n".join(p for p in parts if not p.lstrip().startswith("<system-reminder>"))
                if n_img:
                    text += "\n[그림 %d장]" % n_img
            else:
                text = content if isinstance(content, str) else ""
            text = clean_human(text)
            if text:
                fs["ev"].append(self._base(fs, j, "h", text))
                fs["pend"] = True
        elif kind == "peer":
            body = origin.get("body")
            if not isinstance(body, str):
                s = content if isinstance(content, str) else ""
                m = re.search(r"<cross-session-message[^>]*>\n?(.*?)\n?</cross-session-message>", s, re.S)
                body = m.group(1) if m else ""
            body = cut_trailer(body)
            frm = origin.get("from") or ""
            host = origin.get("fromSession") or (frm if frm.startswith("local_") else "")
            if not body or (not host and SUBAGENT_ID.match(frm)):
                return
            e = self._base(fs, j, "r", body)
            e.update({"h": host, "fr": frm, "n": clean_name(origin.get("name") or ""), "m": origin.get("msg_id") or ""})
            fs["ev"].append(e)
        elif kind == "task-notification" and fs["open"] and isinstance(content, str):
            st = re.search(r"<status>(\w+)</status>", content)
            for m in re.finditer(r"<tool-use-id>(toolu_\w+)</tool-use-id>", content):
                self._close(fs, m.group(1), ts_ms(j.get("timestamp") or ""), st.group(1) if st else "completed")

    def _assistant(self, fs, j):
        if j.get("isSidechain"):
            return
        m = j.get("message") or {}
        for x in m.get("content") or []:
            if not isinstance(x, dict):
                continue
            if x.get("type") == "text":
                if fs["pend"] and m.get("stop_reason") in ("end_turn", "stop_sequence") and not j.get("isApiErrorMessage"):
                    text = (x.get("text") or "").strip()
                    if text:
                        fs["ev"].append(self._base(fs, j, "a", text))
                        fs["pend"] = False
            elif x.get("type") == "tool_use":
                inp = x.get("input") or {}
                if x.get("name") == "SendMessage":
                    text = inp.get("message") if isinstance(inp.get("message"), str) else inp.get("content")
                    to = inp.get("to") or inp.get("recipient")
                    if isinstance(text, str) and isinstance(to, str) and text.strip():
                        e = self._base(fs, j, "s", cut_trailer(text))
                        e["to"] = clean_name(to) if not to.startswith(("uds:", "local_")) else to
                        e["u"] = x.get("id") or e["u"]
                        fs["ev"].append(e)
                elif x.get("name") == "Bash" and isinstance(inp.get("command"), str):
                    cmd = inp["command"]
                    if "--help" in cmd and len(cmd) < 400:
                        continue
                    for vendor, c in VENDOR_CALL.items():
                        if not c["rx"].search(cmd):
                            continue
                        folder, out, q = job_bits(cmd, vendor)
                        fs["jobs"].append({"v": vendor, "id": x.get("id") or "", "t": ts_ms(j.get("timestamp") or ""),
                                           "ti": len(fs["titles"]) - 1, "d": short(redact(nfc(inp.get("description") or "")), 140),
                                           "q": q, "C": folder, "o": out, "bg": bool(inp.get("run_in_background")),
                                           "end": 0, "st": ""})
                        fs["open"].setdefault(x.get("id") or "", []).append(len(fs["jobs"]) - 1)

    def _tool_result(self, fs, j, tid):
        res = j.get("toolUseResult") if isinstance(j.get("toolUseResult"), dict) else {}
        c = (j.get("message") or {}).get("content")
        first = c[0].get("content") if isinstance(c, list) and c and isinstance(c[0], dict) else ""
        text = first if isinstance(first, str) else json.dumps(first, ensure_ascii=False)[:300]
        if res.get("backgroundTaskId") or "running in background" in text[:200]:
            for i in fs["open"].get(tid, []):
                fs["jobs"][i]["bg"] = True
            return
        self._close(fs, tid, ts_ms(j.get("timestamp") or ""), "killed" if res.get("interrupted") else "completed")

    def _close(self, fs, tid, t, status):
        for i in fs["open"].pop(tid, []):
            fs["jobs"][i]["end"] = t
            fs["jobs"][i]["st"] = {"completed": "완료", "failed": "실패", "killed": "멈춤"}.get(status, "완료")

    # ── 팀원(서브에이전트) ──
    def team(self, only_since_ms=None):
        out = []
        now = time.time()
        for d in glob.glob(PROJ + "*/subagents"):
            sid = os.path.basename(os.path.dirname(d))
            for f in glob.glob(d + "/agent-*.jsonl"):
                try:
                    st = os.stat(f)
                except OSError:
                    continue
                if only_since_ms is not None and st.st_mtime * 1000 < only_since_ms and now - st.st_mtime > BUSY_SEC:
                    continue
                meta = self.agent_meta.get(f)
                if meta is None:
                    meta = {"d": "", "type": "", "t": int(getattr(st, "st_birthtime", st.st_mtime) * 1000), "p": ""}
                    try:
                        mj = json.load(open(f[:-6] + ".meta.json", encoding="utf-8"))
                        meta["d"], meta["type"] = nfc(mj.get("description") or ""), mj.get("agentType") or ""
                    except Exception:
                        pass
                    try:
                        with open(f, "rb") as fh:
                            first = fh.readline(400000)
                        j = json.loads(first)
                        meta["t"] = ts_ms(j.get("timestamp") or "") or meta["t"]
                        c = (j.get("message") or {}).get("content")
                        if isinstance(c, list):
                            c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
                        if isinstance(c, str):
                            line = next((l for l in c.splitlines() if l.strip()), "")
                            meta["p"] = short(redact(nfc(line)), 140)
                    except Exception:
                        pass
                    self.agent_meta[f] = meta
                out.append({"sid": sid, "id": os.path.basename(f)[6:-6], "d": meta["d"] or meta["p"] or "(설명 없음)",
                            "p": meta["p"], "type": meta["type"], "t": meta["t"], "last": int(st.st_mtime * 1000),
                            "run": now - st.st_mtime <= BUSY_SEC, "path": f})
        out.sort(key=lambda a: -a["last"])
        return out


# ───────────────────────── 현황판·장부 ─────────────────────────
def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return nfc(f.read())
    except OSError:
        return None


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def md_tables(text):
    out, h2, h3 = [], "", ""
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("## "):
            h2, h3 = l[3:].strip(), ""
        elif l.startswith("### "):
            h3 = l[4:].strip()
        elif l.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            head = split_row(l)
            rows, j = [], i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append((j + 1, split_row(lines[j])))
                j += 1
            out.append({"h2": h2, "h3": h3, "head": head, "rows": rows})
            i = j
            continue
        i += 1
    return out


COLS = cfg("board.columns", ["받음", "하는 중", "확인 대기", "완료", "상시 원칙", "기획 중", "분류 안 됨"])
# 상태 칸이 이 말로 시작하면 그 열로 가요. 위에서부터 먼저 맞는 것을 써요.
STATUS_RULES = [(c, list(w)) for c, w in cfg("board.status_rules", [["완료", ["완료"]], ["받음", ["받음"]]])]


def status_col(status):
    s = status.strip().lstrip("*_ ").strip()
    for col, words in STATUS_RULES:
        if any(s.startswith(w) for w in words):
            return col
    return "분류 안 됨"


def ref_numbers(cell):
    s = cell.strip()
    if not s or not re.fullmatch(r"[\d\s·,~]+", s):
        return []
    out = []
    for part in re.split(r"[·,\s]+", s):
        m = re.fullmatch(r"(\d+)~(\d+)", part)
        if m and int(m.group(2)) - int(m.group(1)) < 60:
            out += [str(n) for n in range(int(m.group(1)), int(m.group(2)) + 1)]
        elif part.isdigit():
            out.append(part)
    return out


def load_board():
    b = {"cards": [], "cols": COLS, "waiting": [], "backlog": [], "tables": [], "missing": [], "mt": {}}
    prio = {}
    text = read_text(BOARD)
    if text is None:
        b["missing"].append(os.path.basename(BOARD))
    else:
        b["mt"]["board"] = int(os.path.getmtime(BOARD) * 1000)
        for t in md_tables(text):
            head = t["head"]
            if "장부" in head and ("순위" in head or re.match(r"P\d", t["h3"])):
                for line, cells in t["rows"]:
                    row = dict(zip(head, cells))
                    m = re.match(r"(P\d)", row.get("순위", "")) or re.match(r"(P\d)", t["h3"])
                    p = m.group(1) if m else ""
                    refs = ref_numbers(row.get("장부", ""))
                    for r in refs:
                        if p and (r not in prio or p < prio[r]):
                            prio[r] = p
                    b["backlog"].append({"prio": p, "rank": row.get("순위", ""), "title": row.get("일", ""), "owner": row.get("담당", ""),
                                         "owners": owners_of(row.get("담당", "")), "status": row.get("상태", ""),
                                         "done": row.get("끝난 기준", ""), "refs": refs, "ref_text": row.get("장부", ""), "sec": t["h3"],
                                         "line": line})
            elif "스프린트" in t["h2"] or "대표 결정 대기" in t["h2"]:
                b["tables"].append({"title": t["h3"] or t["h2"], "head": head, "rows": [c for _l, c in t["rows"]]})
    text = read_text(LEDGER)
    if text is None:
        b["missing"].append(os.path.basename(LEDGER))
    else:
        b["mt"]["ledger"] = int(os.path.getmtime(LEDGER) * 1000)
        for t in md_tables(text):
            if len(t["head"]) < 4 or t["head"][0] not in ("#", "번호"):
                continue
            for line, cells in t["rows"]:
                cells = (cells + [""] * 5)[:5] if len(cells) <= 5 else cells[:4] + [" | ".join(cells[4:])]
                no, quote, owner, status, note = cells
                b["cards"].append({"no": no, "quote": quote, "owner": owner, "owners": owners_of(owner), "status": status,
                                   "col": status_col(status), "note": note, "sec": t["h2"], "prio": prio.get(no, ""), "line": line})
        m = re.search(r"^## 대표 답을 기다리는 것\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
        if m:
            b["waiting"] = [l[2:].strip() for l in m.group(1).split("\n") if l.startswith("- ")]
    return b


def ledger_index(board):
    """장부의 따옴표 안 문장을 뽑아 대표 말과 맞춰 볼 준비를 해요."""
    idx = []
    for c in board["cards"]:
        pieces = []
        for q in re.findall(r"[\"“]([^\"”]{6,})[\"”]", c["quote"]):
            for part in re.split(r"…|\.\.\.", q):
                n = norm_loose(part)
                if len(n) >= 10:
                    pieces.append(n)
        if pieces:
            idx.append((c["no"], pieces, norm_loose(c["quote"])))
    return idx


def ledger_hits(text, idx):
    n = norm_loose(text)
    if len(n) < 6:
        return []
    out = []
    for no, pieces, whole in idx:
        if any(p in n for p in pieces) or (len(n) >= 12 and n in whole):
            out.append(no)
    return out[:6]


# ───────────────────────── 문서 ─────────────────────────
PROP_RE = re.compile(
    r"^\s*(?:[-*]\s+)?\*{0,2}\s*(결론|대표가 정할 것|상태|책임자[^:：*\n]{0,14}|마지막 확인[^:：*\n]{0,6}|연 사람[^:：*\n]{0,8}|출처 확인)\s*\*{0,2}\s*[:：]\s*\*{0,2}\s*(.*)$")
PROP_SPLIT = re.compile(r"\s[·/]\s(?=\*{0,2}(?:책임자|마지막 확인))")
PROP_ORDER = ["결론", "대표가 정할 것", "상태", "책임자·확인일", "출처 확인"]
_doc_cache = {}


def prop_name(k):
    if k.startswith(("책임자", "마지막 확인", "연 사람")):
        return "책임자·확인일"
    return k


def doc_head(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (st.st_mtime, st.st_size)
    hit = _doc_cache.get(path)
    if hit and hit[0] == key:
        return hit[1]
    title, props, skip = "", {}, []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = nfc(f.read(12000)).split("\n")[:40]
    except OSError:
        lines = []
    last = None
    for i, l in enumerate(lines):
        if not title and l.startswith("# "):
            title = l[2:].strip()
            continue
        if l.startswith("## ") and props:
            break
        m = PROP_RE.match(l)
        if m and (l.lstrip().startswith(("-", "*")) or l.lstrip().startswith(("결", "대", "상", "책", "출", "마", "연"))):
            parts = PROP_SPLIT.split(m.group(2))
            name = prop_name(m.group(1).strip())
            if name in ("결론", "대표가 정할 것", "출처 확인") and name in props:
                last = None
                continue
            val = parts[0].strip().strip("*").strip()
            props[name] = (props[name] + " · " + val) if name in props and val else (val or props.get(name, ""))
            for extra in parts[1:]:
                extra = re.sub(r"^책임자\s*[:：]\s*", "", extra.replace("*", "").strip())
                props["책임자·확인일"] = (props.get("책임자·확인일", "") + " · " + extra).strip(" ·")
            skip.append(i)
            last = name
        elif last and l.startswith(("  ", "\t")) and l.strip():
            props[last] = (props[last] + "\n" + l.strip()).strip()
            skip.append(i)
        elif l.strip():
            last = None
    info = {"title": title, "props": props, "skip": skip, "mt": int(st.st_mtime * 1000), "sz": st.st_size}
    _doc_cache[path] = (key, info)
    return info


def load_docs():
    """문서 목록(README)과 폴더를 맞춰 봐요. 돌려주는 real 은 화면 경로 → 실제 파일 경로예요."""
    docs, real, missing, others = [], {}, [], []
    listed = {}
    text = read_text(README)
    rows = []
    if text is not None:
        for t in md_tables(text):
            if t["h2"].startswith("목록") and len(t["head"]) >= 4:
                rows = [c for _l, c in t["rows"]]
    for cells in rows:
        cells = (cells + [""] * 4)[:4]
        name, owner, status, where = [c.replace("**", "").strip() for c in cells]
        where = where.strip("` ")
        full = os.path.normpath(os.path.join(DOCS, where))
        row = {"name": name, "owner": owner, "status": status, "where": where}
        if not (full + "/").startswith(ROOT + "/"):
            missing.append(dict(row, why="폴더 밖이라 읽지 않아요"))
            continue
        found = find_real(full)
        if found is None:
            missing.append(dict(row, why="파일이 없어요"))
        elif os.path.isdir(found):
            names = sorted(nfc(n) for n in os.listdir(found) if not n.startswith("."))
            others.append(dict(row, kind="폴더", files=names[:60], more=max(0, len(names) - 60)))
            for n in os.listdir(found):
                if n.endswith(".md") and not n.startswith("."):
                    rel = nfc(os.path.relpath(os.path.join(found, n), DOCS))
                    listed.setdefault(rel, dict(row, via="폴더"))
                    real[rel] = os.path.join(found, n)
        elif found.endswith(".md"):
            rel = nfc(os.path.relpath(found, DOCS))
            listed[rel] = row
            real[rel] = found
        else:
            others.append(dict(row, kind="파일", files=[], more=0))
    extra_count = {}
    for base, dirs, files in os.walk(DOCS):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in sorted(files):
            if n.startswith("."):
                continue
            p = os.path.join(base, n)
            if n.endswith(".md"):
                real[nfc(os.path.relpath(p, DOCS))] = p
            else:
                d = nfc(os.path.relpath(base, DOCS))
                extra_count[d] = extra_count.get(d, 0) + 1
    for rel in sorted(real):
        info = doc_head(real[rel])
        if info is None:
            continue
        row = listed.get(rel)
        docs.append({"p": rel, "title": info["title"] or os.path.basename(rel)[:-3], "mt": info["mt"], "sz": info["sz"],
                     "props": info["props"], "skip": info["skip"],
                     "listed": {"name": row["name"], "owner": row["owner"], "status": row["status"]} if row else None})
    return {"list": docs, "missing": missing, "others": others, "extra": extra_count,
            "readme": text is not None}, real


def find_real(full):
    """경로를 NFC·NFD 둘 다로 찾아요."""
    for cand in (full, unicodedata.normalize("NFD", full), unicodedata.normalize("NFC", full)):
        if os.path.exists(cand):
            return cand
    return None


def doc_body(real, rel, limit=600000):
    path = real.get(nfc(rel))
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            s = nfc(f.read(limit + 1))
    except OSError:
        return None
    if len(s) > limit:
        s = s[:limit] + "\n\n…(문서가 너무 길어서 여기까지만 보여 줘요)"
    return s


# ───────────────────────── 조직도·사내규칙·사내 라이브러리 ─────────────────────────
# 강의·마케팅 화면으로도 쓰여요. 여기서 내보내는 글은 모두 public() 을 거쳐요.
ORG_MD = doc_path("org_chart", "")
ROLE_MD = doc_path("role_doc", "운영/역할.md")
WORKFLOW_MD = doc_path("workflow", "운영/문서_규칙.md")
MEMORY_DIR = PROJ + "memory/"
AGENCY_DIR = os.path.join(DOCS, cfg("hide.client_dir", "") or "") if cfg("hide.client_dir") else ""
CLIENT_SKIP = cfg("hide.client_dir_skip", [])
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
POSITION_RE = re.compile("(" + "|".join(re.escape(w) for w in sorted({CEO_LABEL} | {x for r in cfg("org.ranks", [["팀장", "팀"]]) for x in r} | {"사업부"}, key=len, reverse=True)) + ")$")
HOOK_EVENTS = {"PreToolUse": "도구를 쓰기 직전", "PostToolUse": "도구를 쓴 뒤", "UserPromptSubmit": "지시를 받을 때",
               "Stop": "답을 마칠 때", "SubagentStop": "팀원이 일을 마칠 때", "SessionStart": "직원이 일을 시작할 때",
               "Notification": "알림을 띄울 때", "PreCompact": "대화를 줄이기 전"}


def client_block():
    """대행 폴더 아래 이름을 고객사로 보고, 그 이름이 든 줄은 통째로 빼요."""
    names = [nfc(x) for x in cfg("hide.names", [])]
    try:
        for n in (os.listdir(AGENCY_DIR) if AGENCY_DIR else []):
            if not n.startswith(".") and os.path.isdir(os.path.join(AGENCY_DIR, n)) and n not in CLIENT_SKIP:
                names.append(nfc(n))
    except OSError:
        pass
    return names


def md_plain(s):
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s or "")
    s = re.sub(r"\*\*|`", "", s)
    return re.sub(r"\s+", " ", s).strip()


def public(s, block, n=0, raw=False):
    s = nfc(s or "").strip() if raw else md_plain(nfc(s or ""))
    if any(b in s for b in block):
        return None
    s = EMAIL_RE.sub("[가림]", redact(s)).replace(HOME, "~")
    return short(s, n) if n else s


def first_sentence(s):
    m = re.match(r"(.+?[.!?。])(?:\s|$)", s or "")
    return m.group(1) if m else (s or "")


def front(path):
    """앞머리(--- 사이)의 키: 값과 목록(- 항목)을 읽어요."""
    text = read_text(path) or ""
    meta, lists, body = {}, {}, text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            body, key = text[end + 4:], None
            for line in text[3:end].split("\n"):
                m = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
                if m:
                    key, v = m.group(1), m.group(2).strip()
                    meta[key] = "" if v in (">", "|", ">-", "|-") else v.strip("\"'")
                elif key and line.strip():
                    li = re.match(r"^\s+-\s+(.*)$", line)
                    if li:
                        lists.setdefault(key, []).append(li.group(1).strip().strip("\"'"))
                    elif line.startswith((" ", "\t")):
                        meta[key] = (meta[key] + " " + line.strip()).strip()
    return meta, lists, body


def first_heading(text):
    lines = (text or "").split("\n")
    for l in lines:
        if l.startswith("#"):
            return l.lstrip("#").strip()
    return next((l.strip().lstrip("> ").strip() for l in lines if l.strip() and not l.startswith("@")), "")


def org_note(s):
    s = re.sub(r"\([^()]*(?:장부|\d+-\d+)[^()]*\)", "", s or "")
    parts = [p.strip() for p in re.split(r"[,.](?:\s|$)|,", s) if p.strip()]
    keep = [p for p in parts if not re.search(r"장부|\d{1,2}-\d{1,2}|^지금 |[\"“”]", p)]
    return " · ".join(keep[:2])


def org_parts(raw, block):
    raw = re.sub(r"\s*\[[^\]]*\]", "", raw).strip()
    planned = "소속 미정" if "확인 전" in raw else ("예정" if re.search(r"예정|나중에", raw) else "")
    pieces = [raw] if ("(" in raw or ":" in raw) else [p.strip() for p in raw.split(" · ") if p.strip()]
    out = []
    for p in pieces:
        label, note = p, ""
        if "──" in label:
            label, note = [x.strip() for x in label.split("──", 1)]
        colon = ":" in label
        if colon:
            label, note = [x.strip() for x in label.split(":", 1)]
            note = org_note(note)
        else:
            m = re.match(r"^(.*?)\s*\((.*)\)\s*$", label)
            if m:
                label = m.group(1).strip()
                note = " · ".join(x for x in [org_note(m.group(2)), note] if x)
        label, note = public(label, block), public(note, block) or ""
        if not label:
            continue
        duty = not colon and not POSITION_RE.search(label)
        out.append({"name": label, "note": note, "plan": planned, "duty": duty})
    return out


def role_lines(block):
    """역할 정의서 역할표의 '맡는 일'을 세션 이름별 한 줄로 줄여요."""
    out = {}
    for t in md_tables(read_text(ROLE_MD) or ""):
        if "세션" not in t["head"] or "맡는 일" not in t["head"]:
            continue
        si, wi = t["head"].index("세션"), t["head"].index("맡는 일")
        for _ln, row in t["rows"]:
            if len(row) <= max(si, wi):
                continue
            name = re.sub(r"\s*\([^)]*\)", "", md_plain(row[si])).strip()
            text = re.sub(r"\s*\([^)]*\)", "", md_plain(row[wi])).strip()
            parts = [x.strip() for x in re.split(r"(?<=[.요])\s+", text) if x.strip()]
            line = parts[0] if parts else ""
            if len(line) < 12 and len(parts) > 1:
                line += " " + parts[1]
            line = public(line.rstrip("."), block, 52)
            if name and line:
                out[name] = line
    return out


def org_unlisted(root, extras, sessions, people, roles, block):
    seen, stack = set(), [root]
    while stack:
        n = stack.pop()
        seen.add(n["key"])
        stack.extend(n["kids"])
    for x in extras:
        seen.update(mb["key"] for mb in x["members"])
    out = []
    for s in sessions:
        k = s["key"]
        if s["files"] and k not in seen and not k.startswith("x:기록 "):
            nm = public(people.get(k, {}).get("n") or k[2:], block)
            if nm:
                out.append({"key": k, "name": nm, "note": roles.get(nm, "")})
    return out


def load_org_cfg(block, people, sessions):
    """company.json 의 org.tree 로 조직도를 만들어요. 문서 조직도와 같은 모양이에요."""
    tree = cfg("org.tree")
    if not isinstance(tree, dict) or not tree.get("name"):
        return None
    roles = role_lines(block)

    def node(t):
        nm = public(nfc(t.get("name") or ""), block)
        if not nm:
            return None
        k = "ceo" if nm == CEO_LABEL else person_key(nm)
        if k not in people:
            color, icon = extra_look(nm)
            if nm.endswith("부") and not nm.endswith("본부장"):
                color, icon = "#334155", "building"
            people[k] = {"n": nm, "full": nm, "c": color, "i": icon, "kind": "staff"}
        plan = t.get("plan") or ""
        nd = {"name": nm, "note": public(t.get("note") or "", block) or ("" if plan else roles.get(nm, "")), "plan": plan,
              "duty": False, "key": k, "kids": [], "duty_list": [public(x, block) for x in t.get("duties", []) if public(x, block)]}
        nd["kids"] = [c for c in (node(x) for x in t.get("kids", [])) if c]
        return nd

    root = node(tree)
    if not root:
        return None
    extras = []
    for x in cfg("org.extras", []):
        members = []
        for name in x.get("members", []):
            k = who_key(name)
            if k not in people:
                color, icon = extra_look(name)
                people[k] = {"n": name, "full": name, "c": color, "i": icon, "kind": "other"}
            members.append({"name": name, "key": k})
        label = x.get("label") or ""
        extras.append({"label": label, "text": x.get("text") or "", "note": x.get("note") or "", "members": members,
                       "kind": x.get("kind") or "note"})
    try:
        mt = int(os.path.getmtime(CFG_PATH) * 1000)
    except OSError:
        mt = 0
    return {"root": root, "extras": extras, "unlisted": org_unlisted(root, extras, sessions, people, roles, block),
            "src": os.path.basename(CFG_PATH), "mt": mt, "status": ""}


def load_org(block, people, sessions):
    if cfg("org.tree"):
        return load_org_cfg(block, people, sessions)
    text = read_text(ORG_MD) if ORG_MD else None
    if not text:
        return None
    lines = text.split("\n")
    blocks, head, i = [], "", 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("#"):
            head = l
        elif l.strip().startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            blocks.append((head, lines[i + 1:j]))
            i = j
        i += 1
    if not blocks:
        return None
    pick = next((b for h, b in blocks if "확정" in h), blocks[-1][1])

    grade_role = []
    for t in md_tables(text):
        if "직급" in t["head"] and "하는 일" in t["head"]:
            si, wi = t["head"].index("세션") if "세션" in t["head"] else 1, t["head"].index("하는 일")
            for _ln, row in t["rows"]:
                if len(row) > max(si, wi):
                    toks = set(x for x in re.split(r"[\s,·()]+", md_plain(row[si])) if x)
                    grade_role.append((toks, first_sentence(md_plain(row[wi])).rstrip(".")))

    roles = role_lines(block)

    def keyed(nd):
        nm = nd["name"]
        if nm in roles and not nd["plan"]:
            nd["note"] = roles[nm]
        k = "ceo" if nm == "대표" else person_key(nm)
        if k not in people:
            color, icon = extra_look(nm)
            if nm.endswith("부") and not nm.endswith("본부장"):
                color, icon = "#334155", "building"
            people[k] = {"n": nm, "full": nm, "c": color, "i": icon, "kind": "staff"}
        if not nd["note"]:
            base = TITLE_TAIL.sub("", nm).strip()
            nd["note"] = next((r for toks, r in grade_role if nm in toks or base in toks), "")
        nd.update({"key": k, "kids": [], "duty_list": []})
        return nd

    root, stack, extras = None, [], []
    for l in pick:
        if not l.strip():
            continue
        m = re.match(r"^([│\s]*)[├└]─+\s*(.+)$", l)
        if m and root:
            depth = (len(m.group(1)) + 1) // 4 + 1
            del stack[depth:]
            parent = stack[-1]
            last = None
            for nd in org_parts(m.group(2), block):
                if nd["duty"]:
                    parent["duty_list"].append(nd["name"] + (" (" + nd["note"] + ")" if nd["note"] else ""))
                else:
                    last = keyed(nd)
                    parent["kids"].append(last)
            stack.append(last or parent)
        elif root is None:
            nodes = org_parts(l.strip(), block)
            if nodes:
                root = keyed(nodes[0])
                stack = [root]
        elif ":" in l:
            label, rest = [x.strip() for x in l.split(":", 1)]
            head_txt, note = (rest.split("—", 1) + [""])[:2]
            label, note = public(label, block), public(first_sentence(note.strip()).rstrip("."), block) or ""
            if not label:
                continue
            members = []
            if "=" not in head_txt:
                for name in [x.strip() for x in head_txt.split(",") if x.strip()]:
                    name = public(name, block)
                    if not name:
                        continue
                    k = who_key(name)
                    if k not in people:
                        color, icon = extra_look(name)
                        people[k] = {"n": name, "full": name, "c": color, "i": icon, "kind": "other"}
                    members.append({"name": name, "key": k})
            extras.append({"label": label, "text": public(head_txt.strip(), block) or "", "note": note, "members": members,
                           "kind": "vendor" if "외주" in label else ("contract" if "계약" in label else "note")})
    if not root:
        return None
    try:
        mt = int(os.path.getmtime(ORG_MD) * 1000)
    except OSError:
        mt = 0
    status = ""
    m = re.search(r"상태:\s*([^/\n]+)", text)
    if m:
        status = public(re.sub(r"\(.*", "", m.group(1)).strip(), block) or ""
    seen = set()
    stack = [root]
    while stack:
        n = stack.pop()
        seen.add(n["key"])
        stack.extend(n["kids"])
    for x in extras:
        seen.update(mb["key"] for mb in x["members"])
    unlisted = []
    for s in sessions:
        k = s["key"]
        if s["files"] and k not in seen and not k.startswith("x:기록 "):
            nm = public(people.get(k, {}).get("n") or k[2:], block)
            if nm:
                unlisted.append({"key": k, "name": nm, "note": roles.get(nm, "")})
    return {"root": root, "extras": extras, "unlisted": unlisted, "src": ORG_MD.replace(DOCS + "/", ""), "mt": mt, "status": status}


def hook_desc(path):
    try:
        src = nfc(open(path, encoding="utf-8", errors="replace").read(20000))
    except OSError:
        return "", False
    name = os.path.basename(path)
    para, started = [], False
    for l in src.split("\n")[1:40]:
        if not l.startswith("#"):
            if started:
                break
            continue
        t = l.lstrip("#").strip()
        if not t or t == name:
            if started:
                break
            continue
        started = True
        para.append(t)
    desc = re.sub(r"^\w+ hook\s*[—\-:]\s*", "", " ".join(para))
    code = "\n".join(l for l in src.split("\n") if not l.lstrip().startswith("#"))
    blocks = bool(re.search(r"exit 2\b|\"decision\"\s*:\s*\"block\"|permissionDecision\"?\s*:\s*\"?deny", code))
    return desc, blocks


def hook_wiring():
    """settings.json 의 hooks 에서 파일 이름별로 어떤 때·어떤 도구에 걸리는지 모아요."""
    out = {}
    for where, path in (("전역", CLAUDE_HOME + "/settings.json"), ("저장소", REPO + "/.claude/settings.json"),
                        ("저장소 개인", REPO + "/.claude/settings.local.json")):
        try:
            hooks = json.load(open(path, encoding="utf-8")).get("hooks") or {}
        except Exception:
            continue
        for ev, groups in hooks.items():
            for g in groups if isinstance(groups, list) else []:
                for h in g.get("hooks") or []:
                    cmd = h.get("command") or ""
                    m = re.search(r"([\w.\-]+\.(?:sh|py|js|mjs|ts))\b", cmd)
                    fname = m.group(1) if m else ""
                    out.setdefault(fname, []).append({"ev": ev, "evk": HOOK_EVENTS.get(ev, ev), "on": g.get("matcher") or "모든 도구",
                                                      "where": where})
    return out


def load_rules(block):
    g_path = CLAUDE_HOME + "/CLAUDE.md"
    g = read_text(g_path) or ""
    secs, cur = [], None
    for l in g.split("\n"):
        if l.startswith("## "):
            cur = {"t": public(re.sub(r"\s*\([^)]*\)\s*$", "", l[3:]), block, 60), "items": [], "n": 0}
            if cur["t"]:
                secs.append(cur)
        elif cur and re.match(r"^\s*[-*]\s+", l):
            cur["n"] += 1
            if len(cur["items"]) < 2:
                x = public(re.sub(r"^\s*[-*]\s+", "", l), block, 120)
                if x:
                    cur["items"].append(x)

    repo_files = []
    for rel in ["CLAUDE.md", "AGENTS.md"] + ["rules/" + os.path.basename(p) for p in sorted(glob.glob(REPO + "/.claude/rules/*.md"))]:
        path = REPO + "/" + (rel if not rel.startswith("rules/") else ".claude/" + rel)
        meta, lists, body = front(path)
        t = public(re.sub(r"^\d+(?:\.\d+)*\.\s*", "", meta.get("description") or first_heading(body)), block, 110)
        if t is None:
            continue
        paths = [public(p, block, 40, raw=True) for p in lists.get("paths", [])]
        repo_files.append({"name": rel, "t": t, "paths": [p for p in paths if p],
                           "lines": len((read_text(path) or "").split("\n"))})

    wiring = hook_wiring()
    hooks = []
    for p in sorted(glob.glob(REPO + "/.claude/hooks/*")):
        if not os.path.isfile(p):
            continue
        name = os.path.basename(p)
        desc, exits = hook_desc(p)
        on = wiring.get(name, [])
        evs = set(w["ev"] for w in on)
        mode = "막아요" if exits and "PreToolUse" in evs else ("바로 고치게 해요" if exits else "알려 줘요")
        hooks.append({"name": name, "d": public(desc, block, 150) or "", "mode": mode, "on": on})

    wf = read_text(WORKFLOW_MD) or ""
    wsecs = []
    for l in wf.split("\n"):
        if l.startswith("## "):
            t = public(l[3:], block, 50)
            if t:
                wsecs.append({"t": t, "sub": []})
        elif l.startswith("### ") and wsecs:
            t = public(l[4:], block, 40)
            if t:
                wsecs[-1]["sub"].append(t)
    teams = []
    for p in sorted(glob.glob(DOCS + "/*/" + cfg("docs.team_procedure", "업무절차.md"))):
        team = nfc(os.path.basename(os.path.dirname(p)))
        if (AGENCY_DIR and team == os.path.basename(AGENCY_DIR)) or public(team, block) is None:
            continue
        teams.append({"team": team, "t": public(first_heading(read_text(p) or ""), block, 60) or "", "path": team + "/" + cfg("docs.team_procedure", "업무절차.md")})

    mem_lines = (read_text(MEMORY_DIR + "MEMORY.md") or "").split("\n")
    mems, total = [], 0
    for l in mem_lines:
        m = re.match(r"^\s*-\s*\[(.+?)\]\((.+?)\)\s*[—\-–]+\s*(.*)$", l)
        if not m:
            continue
        total += 1
        t, f, d = public(m.group(1), block, 40), m.group(2), public(m.group(3), block, 90)
        if t is None or d is None or any(b in f for b in block):
            continue
        try:
            mt = int(os.path.getmtime(MEMORY_DIR + f) * 1000)
        except OSError:
            mt = 0
        mems.append({"t": t, "d": d, "mt": mt})
    mems.sort(key=lambda x: -x["mt"])
    return {"global": {"path": "~/.claude/CLAUDE.md", "lines": len(g.split("\n")) if g else 0, "secs": secs},
            "repo": repo_files, "hooks": hooks, "workflow": {"path": WORKFLOW_MD.replace(DOCS + "/", ""), "secs": wsecs},
            "teams": teams, "memory": {"path": "~/.claude/projects/…/memory/MEMORY.md", "total": total,
                                       "lines": sum(1 for l in mem_lines if l.strip()), "list": mems},
            "counts": {"rules": (1 if g else 0) + len(repo_files), "hooks": len(hooks), "teams": len(teams), "memory": total}}


def mcp_names(path, bare_ok=True):
    """연결 이름만 돌려줘요. 주소·토큰·헤더 같은 값은 읽어도 내보내지 않아요."""
    try:
        j = json.load(open(path, encoding="utf-8"))
    except Exception:
        return []
    servers = j.get("mcpServers") if isinstance(j.get("mcpServers"), dict) else (j if bare_ok else {})
    return [k for k, v in servers.items() if isinstance(v, dict)]


def load_library(block):
    skills, cmds, agents, plugins, conns = {}, [], [], [], {}

    def add_skill(path, where):
        meta, _l, _b = front(path)
        name = public(meta.get("name") or os.path.basename(os.path.dirname(path)), block, 50)
        d = public(first_sentence(md_plain(meta.get("description", ""))), block, 170)
        if not name or d is None:
            return
        s = skills.setdefault(name, {"name": name, "d": d, "where": []})
        if where not in s["where"]:
            s["where"].append(where)

    for where, pat in (("전역", CLAUDE_HOME + "/skills/*/SKILL.md"), ("전역 · 조직 공유", CLAUDE_HOME + "/skills/synced/*/*/SKILL.md"),
                       ("저장소", REPO + "/.claude/skills/*/SKILL.md"), ("저장소 공용", REPO + "/.agents/skills/*/SKILL.md")):
        for p in sorted(glob.glob(pat)):
            add_skill(p, where)

    def add_md(lst, path, where, slash):
        meta, _l, body = front(path)
        stem = os.path.splitext(os.path.basename(path))[0]
        name = public(meta.get("name") or stem, block, 50)
        d = meta.get("description") or next((l for l in body.split("\n") if l.strip() and not l.startswith("#")), "")
        d = public(first_sentence(md_plain(d)), block, 170)
        if name and d is not None:
            lst.append({"name": ("/" if slash else "") + name, "d": d, "where": where})

    for where, base in (("전역", CLAUDE_HOME), ("저장소", REPO + "/.claude")):
        for p in sorted(glob.glob(base + "/commands/*.md")):
            add_md(cmds, p, where, True)
        for p in sorted(glob.glob(base + "/agents/*.md")):
            add_md(agents, p, where, False)

    def add_conn(name, where):
        name = public(name, block, 40)
        if name:
            conns.setdefault(name, {"name": name, "where": []})
            if where not in conns[name]["where"]:
                conns[name]["where"].append(where)

    try:
        enabled = json.load(open(CLAUDE_HOME + "/settings.json", encoding="utf-8")).get("enabledPlugins") or {}
    except Exception:
        enabled = {}
    try:
        installed = json.load(open(CLAUDE_HOME + "/plugins/installed_plugins.json", encoding="utf-8")).get("plugins") or {}
    except Exception:
        installed = {}
    for pid in sorted(set(installed) | set(enabled)):
        name, _, market = pid.partition("@")
        inst = (installed.get(pid) or [{}])[-1]
        ip = inst.get("installPath") or ""
        meta = {}
        try:
            meta = json.load(open(ip + "/.claude-plugin/plugin.json", encoding="utf-8"))
        except Exception:
            pass
        label = "플러그인 " + name
        for p in sorted(glob.glob(ip + "/skills/*/SKILL.md")) if ip else []:
            add_skill(p, label)
        for p in sorted(glob.glob(ip + "/commands/*.md")) if ip else []:
            add_md(cmds, p, label, True)
        for p in sorted(glob.glob(ip + "/agents/*.md")) if ip else []:
            add_md(agents, p, label, False)
        mcps = mcp_names(ip + "/.mcp.json") if ip else []
        for k in mcps:
            add_conn(k, label)
        d = public(first_sentence(meta.get("description") or ""), block, 170)
        if public(name, block) is None or d is None:
            continue
        plugins.append({"name": name, "market": public(market, block) or "", "ver": str(inst.get("version") or meta.get("version") or ""),
                        "on": bool(enabled.get(pid)), "d": d,
                        "has": {"skills": len(glob.glob(ip + "/skills/*/SKILL.md")) if ip else 0,
                                "cmds": len(glob.glob(ip + "/commands/*.md")) if ip else 0,
                                "agents": len(glob.glob(ip + "/agents/*.md")) if ip else 0, "mcp": len(mcps)}})

    for k in mcp_names(HOME + "/.claude.json", bare_ok=False):
        add_conn(k, "전역")
    try:
        proj = (json.load(open(HOME + "/.claude.json", encoding="utf-8")).get("projects") or {}).get(REPO) or {}
        for k in (proj.get("mcpServers") or {}):
            add_conn(k, "저장소 개인")
    except Exception:
        pass
    for k in mcp_names(REPO + "/.mcp.json"):
        add_conn(k, "저장소")

    sk = sorted(skills.values(), key=lambda s: (0 if any(w.startswith("저장소") for w in s["where"]) else 1, s["name"]))
    cl = sorted(conns.values(), key=lambda c: c["name"])
    return {"skills": sk, "cmds": cmds, "agents": agents, "plugins": plugins, "conns": cl,
            "counts": {"skills": len(sk), "cmds": len(cmds), "agents": len(agents), "plugins": len(plugins), "conns": len(cl)}}


# ───────────────────────── 한데 모으기 ─────────────────────────
# ───────────────────────── 사무실 ─────────────────────────
# 사무실 탭은 마케팅 화면으로도 쓰여요. 여기서 내보내는 글은 모두 public() 을 거치고, 세션 제목 대신 직급을 써요.
PRINCIPLE_RE = re.compile(r"^(상시\s*)?" + re.escape(cfg("board.principle_prefix", "원칙")))
QUOTE_RE = re.compile(r"[\"“]([^\"”]+)[\"”]")
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
DONE_WORDS = {"끝남": "완료", "끝남(때 모름)": "완료(때 모름)"}


def done_word(s):
    """예전에 '끝남'으로 적어 둔 기록도 화면에는 '완료'로 보여 줘요."""
    return DONE_WORDS.get(s, s)


def day_of(ms):
    return time.strftime("%Y-%m-%d", time.localtime(ms / 1000))


def public_body(text, block):
    """문서 본문을 줄마다 public() 에 걸러요. 고객사 이름이 든 줄은 통째로 빠져요."""
    out = []
    for l in (text or "").split("\n"):
        x = public(l, block, raw=True)
        if x is None:
            continue
        out.append(l[:len(l) - len(l.lstrip())] + x)
    return "\n".join(out)


# 사무실 TV 는 우리 서비스 그림만 틀어요. 고객 자료가 섞이지 않게 이 목록에 있는 파일만 내보내요.
MEDIA_TYPE = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
              "svg": "image/svg+xml", "mp4": "video/mp4", "webm": "video/webm"}


def media_list():
    """설정에 적은 내 그림·영상 파일만 내줘요. 이 목록 밖의 파일은 /media/ 로 열리지 않아요."""
    out = []

    def add(src):
        src = nfc(src or "").strip()
        if not src or re.match(r"^(https?:|data:)", src) or ".." in src.replace("\\", "/").split("/"):
            return
        real = cfg_path(src)
        ext = os.path.splitext(real)[1].lower().lstrip(".")
        if ext in MEDIA_TYPE and os.path.isfile(real) and real not in out:
            out.append(real)

    add(cfg("company.logo.image"))
    for ch in cfg("office.tv.channels", []):
        add(ch.get("src"))
    for x in cfg("departments", []) + cfg("vendors", []):
        for h in (x.get("head"), x.get("icon")):
            if isinstance(h, dict):
                add(h.get("image"))
    return out


def media_url(src, inline=False):
    """설정의 그림 주소를 화면에서 쓰는 주소로 바꿔요. 저장본은 파일을 글자로 넣어 파일 하나로 열리게 해요."""
    src = nfc(src or "").strip()
    if not src or re.match(r"^(https?:|data:)", src):
        return src
    real = cfg_path(src)
    lst = media_list()
    if real not in lst:
        return ""
    if inline:
        import base64
        ext = os.path.splitext(real)[1].lower().lstrip(".")
        if MEDIA_TYPE[ext].startswith("video/") or os.path.getsize(real) > 3 * 1024 * 1024:
            return ""
        with open(real, "rb") as f:
            return "data:%s;base64,%s" % (MEDIA_TYPE[ext], base64.b64encode(f.read()).decode("ascii"))
    return "/media/%d" % lst.index(real)


def public_cfg(inline=False):
    """화면에 보내는 설정이에요. 경로·서버 값·외주 명령은 빼요."""
    import copy
    c = copy.deepcopy(CFG)
    for k in ("paths", "server", "_about"):
        c.pop(k, None)
    for v in c.get("vendors", []):
        v.pop("call", None)
    c["vendors"] = [v for v in c.get("vendors", []) if not v.get("off")]
    logo = (c.get("company") or {}).get("logo")
    if isinstance(logo, dict) and logo.get("image"):
        logo["image"] = media_url(logo["image"], inline)
    for x in c.get("departments", []) + c["vendors"]:
        for k in ("head", "icon"):
            if isinstance(x.get(k), dict) and x[k].get("image"):
                x[k]["image"] = media_url(x[k]["image"], inline)
    tv = (c.get("office") or {}).get("tv") or {}
    chans = []
    for ch in tv.get("channels", []):
        t = ch.get("type")
        if t in ("image", "video"):
            url = media_url(ch.get("src"), inline)
            if url:
                chans.append({"type": t, "url": url, "title": ch.get("title") or ""})
        elif t:
            chans.append({"type": t, "title": ch.get("title") or ""})
    if tv:
        tv["channels"] = chans
    c["credit"] = BUILDING
    return c


def tv_images(inline=False):
    return [x["url"] for x in ((public_cfg(inline).get("office") or {}).get("tv") or {}).get("channels", []) if x["type"] == "image"]


def load_office(block, people, msgs, board, docs, sessions, vendors, org):
    """사무실 그림에 쓰는 자료예요. 돌려주는 두 번째 값은 사무실에서 펼쳐 볼 수 있는 문서 경로예요."""
    roles = {}

    def walk(n):
        if n.get("key") and n.get("name"):
            roles.setdefault(n["key"], n["name"])
        for k in n.get("kids", []):
            walk(k)

    if org:
        walk(org["root"])
        for x in org.get("extras", []):
            for m in x.get("members", []):
                roles.setdefault(m["key"], m["name"])

    def role(k):
        if k in roles:
            return roles[k]
        p = people.get(k)
        return (public(p["n"], block) if p else None) or "직원"

    staff = {}
    for s in sessions:
        staff[s["key"]] = {"role": role(s["key"]), "say": [], "todo": 0, "wait": 0,
                           "mates": [{"run": bool(a["run"]), "d": public(a.get("d"), block, 70) or "", "t": a["t"]}
                                     for a in s.get("team", [])]}
    cal = {}

    def day(k):
        return cal.setdefault(k, {"c": 0, "led": [], "ledn": 0, "docs": 0, "doct": [], "meet": []})

    ceo, by_id = [], {}
    for m in sorted(msgs, key=lambda m: -m["t"]):
        by_id[m["id"]] = m
        if m["k"] == "c":
            day(day_of(m["t"]))["c"] += 1
            if len(ceo) < 15:
                x = public(m["x"], block, 220)
                if x:
                    ceo.append({"t": m["t"], "to": role(m["o"]), "x": x})
        elif m["f"] in staff and len(staff[m["f"]]["say"]) < 2:
            x = public(m["x"], block, 120)
            if x:
                staff[m["f"]]["say"].append({"t": m["t"], "to": role(m["o"]), "x": x})

    hun = []
    for c in board["cards"]:
        for k in c.get("owners", []):
            if k in staff and c["col"] == "하는 중":
                staff[k]["todo"] += 1
            elif k in staff and c["col"] == "확인 대기":
                staff[k]["wait"] += 1
        ts = [by_id[i]["t"] for i in c.get("said", []) if i in by_id]
        dk = day_of(min(ts)) if ts else (c.get("sec") if DAY_RE.fullmatch(c.get("sec") or "") else None)
        q = public(c["quote"], block, raw=True)
        if dk:
            e = day(dk)
            e["ledn"] += 1
            if q and len(e["led"]) < 6:
                e["led"].append({"no": c["no"], "q": short(q, 70)})
        if q and PRINCIPLE_RE.match(c.get("status") or ""):
            lines = [short(x, 34) for x in QUOTE_RE.findall(q) if x.strip()] or [short(q, 34)]
            hun.append({"no": c["no"], "q": q, "lines": lines[:3], "said": len(ts)})

    drawers, meets, pub = {}, [], set()
    agency = os.path.basename(AGENCY_DIR)
    for x in sorted(docs["list"], key=lambda x: -x["mt"]):
        p = x["p"]
        parts = p.split("/")
        if parts[0] in ("..", agency):
            continue
        t = public(x["title"], block)
        if not t or public(p, block, raw=True) is None:
            continue
        pub.add(nfc(p))
        item = {"p": p, "t": t, "mt": x["mt"]}
        if parts[0] == MEET_DIR:
            item["concl"] = public((x.get("props") or {}).get("결론"), block, 120) or ""
            meets.append(item)
            day(day_of(x["mt"]))["meet"].append(t)
        else:
            drawers.setdefault(parts[0] if len(parts) > 1 else "공통", []).append(item)
            e = day(day_of(x["mt"]))
            e["docs"] += 1
            if len(e["doct"]) < 8:
                e["doct"].append(t)

    prio = {}
    backlog = []
    for b in board["backlog"]:
        prio[b["prio"]] = prio.get(b["prio"], 0) + 1
        t = public(b["title"], block, 110)
        if t:
            backlog.append({"prio": b["prio"], "t": t, "owners": [role(k) for k in b.get("owners", [])]})
    summary = {"cards": len(board["cards"]), "bl": len(board["backlog"]),
               "cols": [[c, sum(1 for k in board["cards"] if k["col"] == c)] for c in board["cols"]],
               "prio": prio, "backlog": backlog,
               "wait": [w for w in (public(w, block, 140) for w in board["waiting"]) if w]}

    vs = []
    for v in vendors:
        jobs = [{"state": j["state"], "t": j["t"], "d": public(j["d"], block, 90) or "",
                 "hirer": role(j["hirer"]) if (j["hirer"] in staff or j["hirer"] in roles) else ""}
                for j in sorted(v["jobs"], key=lambda j: -j["t"])[:60]]
        vs.append({"key": v["key"], "name": role(v["key"]), "jobs": jobs})

    office = {"staff": staff, "hunhwa": hun, "ceo": ceo, "cal": cal, "meets": meets, "board": summary, "vendors": vs,
              "tv": tv_images(),
              "drawers": [{"name": k, "docs": v} for k, v in sorted(drawers.items(), key=lambda kv: (-len(kv[1]), kv[0]))]}
    return office, pub


class Office:
    def __init__(self, use_cache=True):
        self.sc = Scanner(use_cache)
        self.real = {}
        self.pub_docs = set()
        self.data = None
        self.led_memo = {}
        self.led_stamp = None

    def refresh(self):
        self.sc.scan()
        self.data = self.build()
        return self.data

    def build(self):
        sc = self.sc
        live = live_sessions()
        now_ms = int(time.time() * 1000)
        board = load_board()
        lidx = ledger_index(board)
        if self.led_stamp != board["mt"].get("ledger"):
            self.led_stamp, self.led_memo = board["mt"].get("ledger"), {}
        docs, self.real = load_docs()
        names = sorted(sc.files)

        # 기록 파일 → 그때그때의 사람
        role_at = {}
        for name in names:
            fs = sc.files[name]
            rs = [role_of(t) for t in fs["titles"]]
            nxt = None
            for i in range(len(rs) - 1, -1, -1):
                nxt = rs[i] or nxt
                rs[i] = nxt
            prev = None
            for i in range(len(rs)):
                prev = rs[i] or prev
                rs[i] = prev
            lv = live.get(name[:-6])
            label = (lv["name"] if lv and lv["name"] else "") or (fs["titles"][-1] if fs["titles"] else "")
            fallback = (rs[-1] if rs else None) or (person_key(label) if label and len(short_name(label)) <= 24 else "x:기록 " + name[:8])
            role_at[name] = (rs, fallback)

        def who(name, ti):
            rs, fb = role_at[name]
            return (rs[ti] if 0 <= ti < len(rs) and rs[ti] else None) or (rs[0] if rs and ti < 0 and rs[0] else None) or fb

        # 같은 줄이 포크로 여러 파일에 있으면 한 번만 써요
        seen, hum, rep, sends, recvs = set(), [], [], [], []
        for fi, name in enumerate(names):
            for e in sc.files[name]["ev"]:
                key = e["k"] + (e.get("m") or e["u"])
                if key in seen:
                    continue
                seen.add(key)
                e = dict(e, fi=fi, me=who(name, e["ti"]))
                {"h": hum, "a": rep, "s": sends, "r": recvs}[e["k"]].append(e)

        final = {name: role_at[name][0][-1] if role_at[name][0] and role_at[name][0][-1] else role_at[name][1] for name in names}
        for name in names:
            lv = live.get(name[:-6])
            if lv and lv["name"]:
                final[name] = person_key(lv["name"])

        # 보낸 쪽은 세션 고유 번호(host)로 알아봐요. 이름이 바뀌어도 같은 사람이에요.
        host_last, host_fixed, uds_obs, name_obs = {}, {}, {}, {}
        for r in recvs:
            if r["h"]:
                if r["h"] not in host_last or host_last[r["h"]][0] < r["t"]:
                    host_last[r["h"]] = (r["t"], r["n"])
                name_obs.setdefault(r["n"], []).append((r["t"], r["h"]))
                if r["fr"].startswith("uds:"):
                    uds_obs.setdefault(r["fr"], []).append((r["t"], r["h"]))
        pid_host = {}
        for sid, lv in live.items():
            if not lv["host"]:
                continue
            pid_host[lv["pid"]] = lv["host"]
            fin = final.get(sid + ".jsonl")
            if fin and not fin.startswith("x:기록 "):
                host_fixed[lv["host"]] = fin
            if lv["name"]:
                host_last[lv["host"]] = (now_ms, lv["name"])

        def host_person(h):
            if h in host_fixed:
                return host_fixed[h]
            n = host_last.get(h, (0, ""))[1]
            return person_key(n)

        def nearest(obs, t):
            best = obs[0]
            for o in obs:
                if abs(o[0] - t) < abs(best[0] - t):
                    best = o
                elif o[0] > t:
                    break
            return best[1]

        def resolve_to(raw, t):
            if SUBAGENT_ID.match(raw):
                return None
            if raw.startswith("uds:"):
                if raw in uds_obs:
                    return host_person(nearest(uds_obs[raw], t))
                m = re.search(r"/(\d+)\.sock", raw)
                if m and int(m.group(1)) in pid_host:
                    return host_person(pid_host[int(m.group(1))])
                return "x:알 수 없는 세션"
            if raw.startswith("local_"):
                return host_person(raw) if (raw in host_last or raw in host_fixed) else "x:알 수 없는 세션"
            if raw in name_obs:
                return host_person(nearest(name_obs[raw], t))
            return person_key(raw)

        for obs in list(uds_obs.values()) + list(name_obs.values()):
            obs.sort()
        sends = [s for s in sends if not SUBAGENT_ID.match(s["to"])]
        sends.sort(key=lambda e: e["t"])
        recvs.sort(key=lambda e: e["t"])
        by_key = {}
        for s in sends:
            s["to_p"] = resolve_to(s["to"], s["t"])
            s["got"] = None
            by_key.setdefault(match_key(s["x"]), []).append(s)
        msgs = []
        for r in recvs:
            sender = host_person(r["h"]) if r["h"] else person_key(r["n"])
            cands = [s for s in by_key.get(match_key(r["x"]), []) if s["got"] is None and s["t"] <= r["t"] + 5000
                     and r["t"] - s["t"] < 36 * 3600 * 1000 and s["me"] != r["me"]]
            pick = None
            for strict in (True, False):
                pool = [s for s in cands if (s["me"] == sender or sender.startswith("x:")) and (not strict or s["to_p"] == r["me"])]
                if pool:
                    pick = pool[-1]
                    break
            if pick:
                pick["got"] = r["me"]
            else:
                if sender != r["me"]:
                    msgs.append({"id": "r" + (r["m"] or r["u"])[:13], "t": r["t"], "f": sender, "o": r["me"], "x": r["x"],
                                 "k": "p", "fi": r["fi"]})
        for s in sends:
            to = s["got"] or s["to_p"]
            if to is None or to == s["me"]:
                continue
            msgs.append({"id": "s" + s["u"][-13:], "t": s["t"], "f": s["me"], "o": to, "x": s["x"], "k": "p", "fi": s["fi"]})

        hum.sort(key=lambda e: e["t"])
        last_h = {}
        for h in hum:
            k = (h["me"], norm_loose(h["x"])[:200])
            if k in last_h and h["t"] - last_h[k] < 120000:
                continue
            last_h[k] = h["t"]
            msgs.append({"id": "h" + h["u"][:13], "t": h["t"], "f": "ceo", "o": h["me"], "x": h["x"], "k": "c", "fi": h["fi"],
                         "led": self._led(h, lidx)})
        for a in rep:
            msgs.append({"id": "a" + a["u"][:13], "t": a["t"], "f": a["me"], "o": "ceo", "x": a["x"], "k": "a", "fi": a["fi"]})
        msgs.sort(key=lambda m: (m["t"], m["id"]))
        used = set()
        for m in msgs:
            while m["id"] in used:
                m["id"] += "_"
            used.add(m["id"])
        said = {}
        for m in msgs:
            for no in m.get("led", []):
                said.setdefault(no, []).append(m["id"])
        for c in board["cards"]:
            c["said"] = said.get(c["no"], [])[-12:]

        # 사람 목록
        people = {"ceo": {"n": "대표", "full": "대표", "c": "#111827", "i": "crown", "kind": "ceo"}}
        for k, n, c, i, _a in ROLES:
            people[k] = {"n": n, "full": n, "c": c, "i": i, "kind": "staff"}
        for k, n, c, i, _a in VENDORS:
            people[k] = {"n": n, "full": n, "c": c, "i": i, "kind": "vendor"}
        for m in msgs:
            for k in (m["f"], m["o"]):
                if k not in people:
                    people[k] = {"n": k[2:], "full": k[2:], "c": "#9CA3AF", "i": "person", "kind": "other"}

        # 세션 현황
        team = sc.team(only_since_ms=today_start_ms())
        sub_last = {}
        for d in glob.glob(PROJ + "*/subagents"):
            sid = os.path.basename(os.path.dirname(d))
            try:
                sub_last[sid] = max([os.path.getmtime(f) for f in glob.glob(d + "/agent-*.jsonl")] or [0])
            except OSError:
                pass
        sessions, unmatched = [], []
        order = [k for k, *_ in ROLES]
        for name in names:
            k = final[name]
            if k not in order and not k.startswith("x:기록 "):
                order.append(k)
        for k in order:
            mine = [name for name in names if final[name] == k]
            mine.sort(key=lambda x: -sc.files[x]["mt"])
            title, alive, last = "", False, 0
            for name in mine:
                lv = live.get(name[:-6])
                if lv and lv["alive"]:
                    alive = True
                    title = title or lv["name"]
                last = max(last, sc.files[name]["mt"], sub_last.get(name[:-6], 0))
            if not title and mine and sc.files[mine[0]]["titles"]:
                title = sc.files[mine[0]]["titles"][-1]
            if k not in people:
                color, icon = extra_look(k[2:])
                people[k] = {"n": k[2:], "full": title or k[2:], "c": color, "i": icon, "kind": "staff"}
            elif people[k]["kind"] == "other":
                color, icon = extra_look(k[2:])
                people[k].update({"c": color, "i": icon, "kind": "staff"})
            if alive and title and k in ROLE_NICK:
                people[k]["n"] = short_name(title)
            people[k]["full"] = title or people[k]["n"]
            mates = [a for a in team if (a["sid"] + ".jsonl") in mine]
            sessions.append({"key": k, "title": title, "alive": alive, "last": int(last * 1000),
                             "files": [{"id": x[:-6], "sz": sc.files[x]["sz"], "mt": int(sc.files[x]["mt"] * 1000)} for x in mine],
                             "team": [{"d": a["d"], "type": a["type"], "t": a["t"], "last": a["last"], "run": a["run"]} for a in mates],
                             "use": sc.use_of([x[:-6] for x in mine])})
        for name in names:
            if final[name].startswith("x:기록 "):
                fs = sc.files[name]
                unmatched.append({"file": name, "sz": fs["sz"], "mt": int(fs["mt"] * 1000), "titles": fs["titles"][-2:],
                                  "msgs": len(fs["ev"])})
        # 장부·현황판 담당 칸에 새로 생긴 사람 이름이 있으면 얼굴을 붙여요
        extra = [(k, [people[k]["n"], TITLE_TAIL.sub("", people[k]["n"]).strip()]) for k in order if k.startswith("x:")]
        for row in board["cards"] + board["backlog"]:
            for k, forms in extra:
                if k not in row["owners"] and any(len(f) >= 2 and f in row["owner"] for f in forms):
                    row["owners"].append(k)

        # 외주
        procs, parent = list_procs()
        pid_sid = {lv["pid"]: sid for sid, lv in live.items()}
        jobs = []
        for name in names:
            for jb in sc.files[name]["jobs"]:
                jobs.append(dict(jb, hirer=who(name, jb["ti"]), src=name, live=False, n=0))
        jobs.sort(key=lambda j: j["t"])
        for p in procs:
            pid, hop, sid = p["ppid"], 0, None
            while pid and hop < 40:
                if pid in pid_sid:
                    sid = pid_sid[pid]
                    break
                pid, hop = parent.get(pid, 0), hop + 1
            hirer = final.get(sid + ".jsonl") if sid else None
            cands = [j for j in jobs if j["v"] == p["v"] and j["t"] <= p["t"] + 5000 and (hirer is None or j["hirer"] == hirer)]
            folder, out, q = job_bits(p["cmd"], p["v"], from_ps=True)
            folder = folder if folder and "$" not in folder else p.get("cwd", "")
            near = [j for j in cands if p["t"] - j["t"] < 24 * 3600 * 1000]
            # 같은 결과 파일 이름 → 부른 지 2분 안에 뜬 것 → 같은 작업 폴더 순서로 짝을 지어요
            pick = ([j for j in near if out and j["o"] and os.path.basename(j["o"]) == os.path.basename(out)]
                    or [j for j in near if p["t"] - j["t"] < 120000]
                    or [j for j in near if same_dir(j["C"], p.get("cwd", ""))] or [None])[-1]
            if pick:
                pick["live"], pick["n"] = True, pick["n"] + 1
                if folder:
                    pick["C"] = folder
                if out and "$" not in out:
                    pick["o"] = out
            else:
                aft = (VENDOR_CALL.get(p["v"]) or {}).get("after") or ""
                m = re.search(r"\s" + re.escape(aft) + r"[=\s]\s*(.*)", p["cmd"], re.S) if aft.startswith("-") else None
                first = next((l.strip(" #") for l in (m.group(1) if m else "").splitlines() if l.strip(" #")), "")
                jobs.append({"v": p["v"], "t": p["t"], "d": short(redact(first), 140), "q": q, "C": folder, "o": out, "bg": True,
                             "end": 0, "st": "", "hirer": hirer or "x:누가 맡겼는지 몰라요", "src": "", "live": True, "n": 1})
        day0 = today_start_ms()
        vendors = []
        for vk, vn, _c, _i, _a in VENDORS:
            vj, older = [], 0
            for j in jobs:
                if j["v"] != vk:
                    continue
                state = "일하는 중" if j["live"] else done_word(j["st"] or "완료(때 모름)")
                if not j["live"] and max(j["t"], j["end"]) < day0:
                    older += 1
                    continue
                if j["hirer"] not in people:
                    people[j["hirer"]] = {"n": j["hirer"][2:], "full": j["hirer"][2:], "c": "#9CA3AF", "i": "person", "kind": "other"}
                vj.append({"hirer": j["hirer"], "t": j["t"], "end": j["end"], "state": state, "d": j["d"], "q": j["q"],
                           "dir": j["C"], "out": j["o"], "n": j["n"], "src": j["src"]})
            vj.sort(key=lambda j: -j["t"])
            vendors.append({"key": vk, "jobs": vj, "older": older})

        pair, dm = {}, {}
        for m in msgs:
            if m["k"] == "p":
                key = "|".join(sorted([m["f"], m["o"]]))
                pair[key] = pair.get(key, 0) + 1
            else:
                key = m["o"] if m["k"] == "c" else m["f"]
                dm[key] = dm.get(key, 0) + 1
        cols = {c: 0 for c in COLS}
        for c in board["cards"]:
            cols[c["col"]] += 1
        stats = {"files": len(names), "bytes": sum(sc.files[n]["sz"] for n in names),
                 "peer": sum(1 for m in msgs if m["k"] == "p"), "ceo": sum(1 for m in msgs if m["k"] == "c"),
                 "reply": sum(1 for m in msgs if m["k"] == "a"), "ceo_in_ledger": sum(1 for m in msgs if m.get("led")),
                 "sent_only": sum(1 for s in sends if s["got"] is None), "matched": sum(1 for s in sends if s["got"]),
                 "recv_only": sum(1 for m in msgs if m["id"].startswith("r")),
                 "pair_rooms": pair, "dm_rooms": dm, "cols": cols, "cards": len(board["cards"]), "backlog": len(board["backlog"]),
                 "docs": len(docs["list"]), "docs_listed": sum(1 for d in docs["list"] if d["listed"]),
                 "docs_unlisted": sum(1 for d in docs["list"] if not d["listed"]), "docs_missing": len(docs["missing"]),
                 "meetings": sum(1 for d in docs["list"] if d["p"].startswith(MEET_DIR + "/")),
                 "team_today": len(team), "team_running": sum(1 for a in team if a["run"]),
                 "vendor_jobs": {v["key"]: len(v["jobs"]) for v in vendors},
                 "vendor_running": {v["key"]: sum(1 for j in v["jobs"] if j["state"] == "일하는 중") for v in vendors}}
        self.files_by_index = names
        self.team_today = team
        self.all_jobs = jobs
        block = client_block()
        org = load_org(block, people, sessions)
        office, self.pub_docs = load_office(block, people, msgs, board, docs, sessions, vendors, org)
        return {"now": now_ms, "people": people, "msgs": msgs, "board": board, "docs": docs, "sessions": sessions,
                "unmatched": unmatched, "vendors": vendors, "stats": stats, "busy_sec": BUSY_SEC,
                "org": org, "rules": load_rules(block), "lib": load_library(block), "office": office}

    def _led(self, h, lidx):
        if h["u"] not in self.led_memo:
            self.led_memo[h["u"]] = ledger_hits(h["x"], lidx)
        return self.led_memo[h["u"]]

    # ── 찾기 ──
    def find(self, query, who=None, where=None, limit=8):
        d = self.data
        words = [nfc(w).casefold() for w in query.split() if w.strip()]
        P = d["people"]
        wk = who_key(who) if who else None
        if wk and wk not in P:
            w = wk[2:] if wk.startswith("x:") else wk
            wk = next((k for k, v in P.items() if w and (w == v["n"] or w in v["n"] or w in v.get("full", ""))), wk)
        wheres = where or ["대표말", "장부", "메신저", "문서", "회의", "일감"]

        def nm(k):
            return P[k]["n"] if k in P else k[2:] if k.startswith("x:") else k

        def ok(text):
            t = nfc(text).casefold()
            return all(w in t for w in words)

        def snip(text, n=220):
            flat = re.sub(r"\s+", " ", text).strip()
            if len(flat) <= n + 60:
                return flat
            low = flat.casefold()
            pos = min([low.find(w) for w in words if low.find(w) >= 0] or [0])
            a = max(0, pos - n // 3)
            return ("…" if a else "") + flat[a:a + n] + ("…" if a + n < len(flat) else "")

        out = []
        if "대표말" in wheres:
            hits = [m for m in d["msgs"] if m["k"] == "c" and ok(m["x"]) and (wk in (None, "ceo") or m["o"] == wk)]
            out.append(("대표말", len(hits), [{
                "t": m["t"], "who": "대표 → " + nm(m["o"]), "ref": ("지시사항 " + "·".join(m["led"])) if m.get("led") else "",
                "text": snip(m["x"], 400), "path": PROJ + self.files_by_index[m["fi"]], "nav": {"msg": m["id"], "room": "ceo-all"}}
                for m in reversed(hits[-limit:])]))
        if "장부" in wheres:
            hits = [c for c in d["board"]["cards"] if ok(" ".join([c["no"], c["quote"], c["owner"], c["status"], c["note"]]))
                    and (wk in (None, "ceo") or wk in c["owners"])]
            out.append(("장부", len(hits), [{
                "t": None, "who": "담당 " + (c["owner"] or "없음"), "ref": "지시사항 %s번 · %s%s" % (c["no"], c["status"], (" · " + c["prio"]) if c["prio"] else ""),
                "text": snip(c["quote"] + ((" ┃ " + c["note"]) if c["note"] else ""), 320), "path": "%s:%d" % (LEDGER, c["line"]),
                "nav": {"card": c["no"]}} for c in reversed(hits[-limit:])]))
            if wk in (None,):
                bl = [b for b in d["board"]["backlog"] if ok(" ".join([b["rank"], b["title"], b["owner"], b["status"], b["done"]]))]
                if bl:
                    out.append(("현황판", len(bl), [{
                        "t": None, "who": "담당 " + (b["owner"] or "없음"), "ref": "현황판 %s" % (b["rank"] or b["prio"]),
                        "text": snip(b["title"] + " ┃ " + b["status"], 320), "path": "%s:%d" % (BOARD, b["line"]),
                        "nav": {"backlog": b["rank"]}} for b in bl[:limit]]))
        if "메신저" in wheres:
            hits = [m for m in d["msgs"] if m["k"] != "c" and ok(m["x"]) and (wk is None or m["f"] == wk)]
            out.append(("메신저", len(hits), [{
                "t": m["t"], "who": nm(m["f"]) + " → " + nm(m["o"]),
                "ref": "대표 개인톡" if m["k"] == "a" else "방 " + " ↔ ".join(sorted([nm(m["f"]), nm(m["o"])])),
                "text": snip(m["x"]), "path": PROJ + self.files_by_index[m["fi"]],
                "nav": {"msg": m["id"], "room": ("dm:" + m["f"]) if m["k"] == "a" else "p:" + "|".join(sorted([m["f"], m["o"]]))}}
                for m in reversed(hits[-limit:])]))
        for label, is_meet in (("문서", False), ("회의", True)):
            if label not in wheres:
                continue
            hits = []
            for doc in sorted(d["docs"]["list"], key=lambda x: -x["mt"]):
                if doc["p"].startswith(MEET_DIR + "/") != is_meet:
                    continue
                owner = (doc["props"].get("책임자·확인일", "") + " " + ((doc["listed"] or {}).get("owner", "")))
                if wk and wk != "ceo" and wk not in owners_of(owner):
                    continue
                if wk == "ceo":
                    continue
                body = doc_body(self.real, doc["p"]) or ""
                if not ok(doc["p"] + " " + doc["title"] + " " + body):
                    continue
                lines = []
                for i, l in enumerate(body.split("\n")):
                    low = l.casefold()
                    c = sum(1 for w in words if w in low)
                    if c:
                        lines.append((-c, i + 1, l.strip()))
                lines.sort()
                best = sorted(lines[:3], key=lambda x: x[1])
                hits.append({"t": doc["mt"], "who": "책임자 " + (short(doc["props"].get("책임자·확인일", ""), 30) or (doc["listed"] or {}).get("owner", "") or "안 적힘"),
                             "ref": doc["p"] + (":%d" % best[0][1] if best else ""),
                             "text": " ┃ ".join("%d줄 %s" % (n, short(t, 170)) for _c, n, t in best) or doc["title"],
                             "path": self.real[doc["p"]], "nav": {"doc": doc["p"]}})
            out.append((label, len(hits), hits[:limit]))
        if "일감" in wheres and wk != "ceo":
            hits = []
            for j in self.all_jobs:
                vn = VENDOR_NAME.get(j["v"], j["v"])
                if wk and wk not in (j["v"], j["hirer"]):
                    continue
                if ok(" ".join([vn, j["d"], j["q"], j["C"], j["o"]])):
                    state = "일하는 중" if j["live"] else done_word(j["st"] or "완료(때 모름)")
                    hits.append({"t": j["t"], "who": vn + " ← " + nm(j["hirer"]), "ref": state + ((" · 결과 " + j["o"]) if j["o"] else ""),
                                 "text": (j["d"] + " ┃ " if j["d"] else "") + j["q"], "path": (PROJ + j["src"]) if j["src"] else "ps",
                                 "nav": {"view": "sessions"}})
            for a in self.sc.team():
                hirer = next((s["key"] for s in d["sessions"] if any(f["id"] == a["sid"] for f in s["files"])), None)
                if wk and wk not in ("team", hirer):
                    continue
                if ok(" ".join([a["d"], a["p"], "팀원"])):
                    hits.append({"t": a["t"], "who": (nm(hirer) if hirer else "이름 모르는 직원") + "의 팀원",
                                 "ref": "일하는 중" if a["run"] else "완료", "text": a["d"] + ((" ┃ " + a["p"]) if a["p"] and a["p"] != a["d"] else ""),
                                 "path": a["path"], "nav": {"view": "sessions"}})
            hits.sort(key=lambda h: -h["t"])
            out.append(("일감", len(hits), hits[:limit]))
        return out


def fmt_time(ms):
    return time.strftime("%m-%d %H:%M", time.localtime(ms / 1000)) if ms else ""


def print_hits(groups):
    home = HOME
    lines = []
    for label, total, hits in groups:
        if not total:
            continue
        lines.append("== %s %d건%s" % (label, total, "" if total == len(hits) else " (최근 %d건만)" % len(hits)))
        for h in hits:
            headline = " | ".join(x for x in [fmt_time(h["t"]), h["who"], h["ref"]] if x)
            lines.append(headline)
            lines.append("  " + h["text"])
            lines.append("  " + h["path"].replace(home, "~"))
    print("\n".join(lines) if lines else "찾은 것이 없어요.")


# ───────────────────────── 서버 ─────────────────────────
class State:
    """서버가 들고 있는 상태예요. 새로 읽기는 한 번에 하나만 돌고, 오래 걸리면 직전 내용을 먼저 돌려줘요."""

    def __init__(self):
        self.work = threading.Lock()
        self.cv = threading.Condition()
        self.running = False
        self.office = Office()
        self.boot = "%x" % int(time.time() * 1000)
        self.gen = 0
        self.sig = {}
        self.gone = []
        self.last = 0
        self.view = None

    def _refresh(self):
        with self.work:
            d = self.office.refresh()
            self.gen += 1
            now_ids = set()
            for m in d["msgs"]:
                sig = (m["t"], m["f"], m["o"], len(m["x"]), tuple(m.get("led", ())))
                now_ids.add(m["id"])
                old = self.sig.get(m["id"])
                if old is None or old[1] != sig:
                    self.sig[m["id"]] = (self.gen, sig)
            for mid in [i for i in self.sig if i not in now_ids]:
                del self.sig[mid]
                self.gone.append((self.gen, mid))
            self.gone = self.gone[-5000:]
            self.view = (d, self.gen, {k: v[0] for k, v in self.sig.items()}, list(self.gone))
            self.last = time.time()
            self.office.sc.save()

    def _bg(self):
        try:
            self._refresh()
        except Exception as e:
            sys.stderr.write("새로 읽다가 멈췄어요: %r\n" % (e,))
        finally:
            with self.cv:
                self.running = False
                self.cv.notify_all()

    def ensure(self, wait=2.5):
        if self.view is None:
            self._refresh()
            return
        with self.cv:
            if time.time() - self.last < 8:
                return
            if not self.running:
                self.running = True
                threading.Thread(target=self._bg, daemon=True).start()
            self.cv.wait_for(lambda: not self.running, timeout=wait)

    def payload(self, boot, since):
        self.ensure()
        d, gen, sig, gone = self.view
        out = {k: v for k, v in d.items() if k != "msgs"}
        out.update({"boot": self.boot, "gen": gen, "stale": self.running})
        if boot == self.boot and since > 0:
            out["full"] = False
            out["msgs"] = [m for m in d["msgs"] if sig.get(m["id"], gen) > since]
            out["gone"] = [i for g, i in gone if g > since]
        else:
            out["full"] = True
            out["msgs"] = d["msgs"]
        return out


def make_handler(state):
    class H(BaseHTTPRequestHandler):
        server_version = "office"

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False, separators=(",", ":")), "application/json; charset=utf-8")

        def do_GET(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if host not in ("127.0.0.1", "localhost"):
                return self._send(403, "이 컴퓨터에서만 열 수 있어요.", "text/plain; charset=utf-8")
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, gw_page(), "text/html; charset=utf-8")
                if u.path == "/lounge":
                    body = read_text(cfg_path(cfg("paths.lounge_html", "./lounge/index.html")))
                    if body is None:
                        return self._send(404, "사내라운지 화면을 아직 만들지 않았어요.", "text/plain; charset=utf-8")
                    return self._send(200, body, "text/html; charset=utf-8")
                if u.path.startswith("/media/"):
                    lst = media_list()
                    n = u.path[len("/media/"):]
                    fp = lst[int(n)] if n.isdigit() and int(n) < len(lst) else ""
                    if not fp:
                        return self._send(404, "없는 그림이에요.", "text/plain; charset=utf-8")
                    with open(fp, "rb") as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", MEDIA_TYPE[os.path.splitext(fp)[1].lower().lstrip(".")])
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "max-age=3600")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if u.path == "/api/data":
                    try:
                        since = int(q.get("since", ["0"])[0])
                    except ValueError:
                        since = 0
                    return self._json(state.payload(q.get("boot", [""])[0], since))
                if u.path == "/api/doc":
                    rel = q.get("p", [""])[0]
                    with state.work:
                        if q.get("pub", [""])[0] == "1":
                            # 사무실 탭에서 펼치는 글이에요. 걸러 둔 문서만, 줄마다 public() 을 거쳐서 내보내요.
                            body = doc_body(state.office.real, rel) if nfc(rel) in state.office.pub_docs else None
                            body = public_body(body, client_block()) if body is not None else None
                        else:
                            body = doc_body(state.office.real, rel)
                    return self._json({"body": body}, 200 if body is not None else 404)
                if u.path == "/api/find":
                    where = [w for w in nfc(q.get("where", [""])[0]).split(",") if w] or None
                    with state.work:
                        groups = state.office.find(nfc(q.get("q", [""])[0]), where=where, limit=30)
                    return self._json([{"src": g, "total": t, "hits": h} for g, t, h in groups])
                return self._send(404, "없는 주소예요.", "text/plain; charset=utf-8")
            except BrokenPipeError:
                pass
            except Exception as e:
                try:
                    self._json({"error": str(e)}, 500)
                except Exception:
                    pass

    return H


GW_DIR = os.path.join(HERE, "gw")


def gw_page(inline=False):
    """그룹웨어 화면은 gw/ 폴더에 화면마다 따로 있어요. 열 때마다 읽어서 서버를 다시 켜지 않아도 바뀐 화면이 보여요."""
    js, css = [], []
    for path in sorted(glob.glob(os.path.join(GW_DIR, "*.js"))):
        js.append("/* %s */\n%s" % (os.path.basename(path), read_text(path) or ""))
    for path in sorted(glob.glob(os.path.join(GW_DIR, "*.css"))):
        css.append(read_text(path) or "")
    page = PAGE.replace("/*GWJS*/", "\n".join(js).replace("</script", "<\\/script")).replace("/*GWCSS*/", "\n".join(css).replace("</style", "<\\/style"))
    return fill_page(page, inline)


def js_str(v):
    return json.dumps(v, ensure_ascii=False).replace("</", "<\\/")


def fill_page(page, inline=False):
    title = cfg("company.portal_title") or " ".join(x for x in [cfg("company.name", ""), cfg("company.portal_name", "사내포털")] if x)
    vals = {"/*CFG*/{}": js_str(public_cfg(inline)), "/*DOCS_ROOT*/''": js_str(DOCS), "/*POLL_MS*/30000": str(int(cfg("server.poll_sec", 30)) * 1000),
            "/*REPO_NAME*/''": js_str(os.path.basename(REPO) if REPO else ""), "/*DOCS_NAME*/''": js_str(os.path.basename(DOCS)),
            "/*TITLE*/": title.replace("&", "&amp;").replace("<", "&lt;")}
    for k, v in vals.items():
        page = page.replace(k, v, 1)
    return page


def build_lounge():
    """켤 때 라운지를 한 번 다시 만들어 company.json 값을 반영해요. 실패해도 포털은 켜요."""
    script = os.path.join(HERE, "lounge", "build.py")
    if not os.path.isfile(script):
        return
    try:
        r = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=60, env=dict(os.environ, OFFICE_CONFIG=CFG_PATH))
        if r.returncode:
            print("라운지를 다시 만들지 못했어요. 예전 화면을 그대로 써요.", file=sys.stderr)
    except Exception:
        print("라운지를 다시 만들지 못했어요. 예전 화면을 그대로 써요.", file=sys.stderr)


def cmd_serve(port):
    build_lounge()
    state = State()
    t0 = time.time()
    state.ensure()
    state.office.sc.save(force=True)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    srv.daemon_threads = True
    print("사내포털이 열렸어요: http://127.0.0.1:%d  (처음 읽는 데 %.1f초, 끄려면 Ctrl+C)" % (port, time.time() - t0), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.office.sc.save(force=True)
        srv.server_close()


def lounge_inline(html):
    """저장본은 라운지를 iframe srcdoc 로 보여 줘요. 아티팩트 검토가 속성 안의 <head> 를 못 읽어서 문서 껍데기 태그를 걷어 내요."""
    return re.sub(r"<!DOCTYPE[^>]*>|</?html\b[^>]*>|</?head\b[^>]*>|</?body\b[^>]*>", "", html, flags=re.I)


def cmd_build(out_path, msg_cap=6000, doc_cap=80000):
    office = Office()
    d = office.refresh()
    office.sc.save(force=True)
    snap = dict(d, boot="snap", gen=0, full=True, snapshot=True)
    snap["msgs"] = [dict(m, x=m["x"] if len(m["x"]) <= msg_cap else m["x"][:msg_cap] + "\n…(저장본이라 뒤는 잘랐어요)") for m in d["msgs"]]
    snap["bodies"] = {doc["p"]: doc_body(office.real, doc["p"], limit=doc_cap) or "" for doc in d["docs"]["list"]}
    snap["office"] = dict(snap.get("office") or {}, tv=tv_images(inline=True))
    snap["lounge"] = lounge_inline(read_text(cfg_path(cfg("paths.lounge_html", "./lounge/index.html"))) or "")
    blob = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/").replace("<!--", "<\\u0021--")
    html = gw_page(inline=True).replace('<script id="snap" type="application/json"></script>',
                                                   '<script id="snap" type="application/json">' + blob + "</script>")
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print("저장본을 만들었어요: %s (%.1fMB, 메시지 %d개, 문서 %d개)" % (out_path, len(html.encode("utf-8")) / 1e6, len(d["msgs"]), len(d["docs"]["list"])))


def cmd_find(args):
    office = Office()
    office.refresh()
    office.sc.save(force=True)
    where = None
    if args.where:
        where = [nfc(w).strip() for w in re.split(r"[,\s]+", args.where) if w.strip()]
    print_hits(office.find(nfc(args.query), who=nfc(args.who) if args.who else None, where=where, limit=args.limit))


def cmd_stats():
    office = Office()
    d = office.refresh()
    office.sc.save(force=True)
    print(json.dumps(d["stats"], ensure_ascii=False, indent=1))
    print(json.dumps([{k: v for k, v in s.items() if k != "team"} | {"team": len(s["team"])} for s in d["sessions"]], ensure_ascii=False))
    print("unmatched", json.dumps(d["unmatched"], ensure_ascii=False))


PAGE = r'''<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="referrer" content="no-referrer">
<title>/*TITLE*/</title>
<style>
:root{--bg:#F4F5F7;--panel:#fff;--line:#E3E6EB;--ink:#16191F;--sub:#6B7280;--rail:#10131A;--accent:#4F46E5;--soft:#EEF0FF;--gold:#B45309;--ok:#059669;--warn:#B45309}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Pretendard","Noto Sans KR","Malgun Gothic",sans-serif;font-size:14px;line-height:1.55;color:var(--ink);background:var(--bg);-webkit-text-size-adjust:100%}
button,input,select{font:inherit;color:inherit}
button{cursor:pointer;border:0;background:none;padding:0;text-align:left}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.92em;background:#EEF0F3;border-radius:4px;padding:1px 5px;word-break:break-all}
mark{background:#FDE68A;border-radius:2px;padding:0 1px}
#app{display:flex;height:100vh;height:100dvh}
#rail{flex:0 0 84px;background:var(--rail);display:flex;flex-direction:column;align-items:stretch;padding:10px 0;gap:2px;overflow:auto}
#rail .logo{color:#fff;font-weight:700;font-size:11.5px;text-align:center;padding:6px 2px 12px;line-height:1.3;letter-spacing:-.4px;word-break:keep-all}
#rail .logo small{display:block;color:#8B93A7;font-weight:500;font-size:10.5px}
#rail .foot{margin-top:auto;padding:10px 4px 2px;color:#8B93A7;font-size:9.5px;line-height:1.45;text-align:center;word-break:break-all}
#rail .foot b{display:block;color:#C3C9D6;font-weight:600;margin-bottom:3px}
.rb{position:relative;display:flex;flex-direction:column;align-items:center;gap:3px;color:#A4ACBD;padding:9px 2px;font-size:11.5px;border-left:3px solid transparent;width:100%;text-align:center}
.rb svg{width:22px;height:22px}
.rb:hover{color:#fff;background:#1A1F2B}
.rb.on{color:#fff;border-left-color:#818CF8;background:#1D2333}
.rb .bd{position:absolute;top:4px;right:14px}
.bd{display:inline-block;min-width:18px;height:18px;line-height:18px;padding:0 5px;border-radius:9px;background:#EF4444;color:#fff;font-size:11px;font-weight:700;text-align:center}
#col{flex:1;min-width:0;min-height:0;display:flex;flex-direction:column}
#top{flex:0 0 56px;display:flex;align-items:center;gap:14px;padding:0 18px;background:var(--panel);border-bottom:1px solid var(--line)}
#ttl{font-weight:700;font-size:16px;white-space:nowrap}
#qbox{flex:1;max-width:560px;display:flex;align-items:center;gap:8px;background:#F1F3F6;border:1px solid transparent;border-radius:9px;padding:0 11px;height:36px}
#qbox:focus-within{border-color:#A5B4FC;background:#fff}
#qbox svg{width:16px;height:16px;color:var(--sub);flex:0 0 auto}
#q{flex:1;min-width:0;border:0;outline:0;background:transparent;height:34px}
#stat{margin-left:auto;font-size:12px;color:var(--sub);white-space:nowrap;display:flex;align-items:center;gap:8px}
#stat .dot{width:8px;height:8px;border-radius:50%;background:var(--ok);display:inline-block}
#stat .dot.off{background:#DC2626}
#stat .dot.snap{background:#9CA3AF}
#stat button{color:var(--accent);font-size:12px}
#view{flex:1;min-height:0;overflow:auto}
.scroll{overflow:auto;-webkit-overflow-scrolling:touch}
.empty{color:var(--sub);text-align:center;padding:48px 20px}
.pad{padding:18px 20px 60px;max-width:1500px}
.av{display:inline-flex;align-items:center;justify-content:center;border-radius:50%;flex:0 0 auto;vertical-align:middle}
.av.sq{border-radius:28%}
.av.logo{box-shadow:inset 0 0 0 1px #E5E7EB}
.av2{display:inline-flex;flex:0 0 auto}
.av2 .av+.av{margin-left:-10px;box-shadow:0 0 0 2px #fff}
.avs{display:inline-flex;align-items:center}
.avs .av+.av{margin-left:-6px;box-shadow:0 0 0 2px #fff}
.chip{display:inline-block;font-size:11.5px;line-height:18px;padding:0 7px;border-radius:9px;background:#EEF0F3;color:#374151;white-space:nowrap}
.chip.p0{background:#FEE2E2;color:#991B1B}.chip.p1{background:#FFEDD5;color:#9A3412}.chip.p2{background:#FEF9C3;color:#854D0E}.chip.p3{background:#E5E7EB;color:#374151}
.chip.led{background:#FEF3C7;color:#92400E}
.chip.run{background:#D1FAE5;color:#065F46}.chip.rest{background:#E5E7EB;color:#4B5563}.chip.off{background:#F3F4F6;color:#9CA3AF}.chip.bad{background:#FEE2E2;color:#991B1B}.chip.warn{background:#FEF3C7;color:#92400E}
.fin{height:32px;border:1px solid var(--line);border-radius:8px;padding:0 10px;background:#fff;outline:0;min-width:0}
.fin:focus{border-color:#A5B4FC}
select{height:32px;border:1px solid var(--line);border-radius:8px;padding:0 8px;background:#fff;max-width:100%}
.link{color:var(--accent);font-size:12.5px;padding:2px 0}
.two{display:flex;height:100%}
.side{flex:0 0 310px;display:flex;flex-direction:column;background:var(--panel);border-right:1px solid var(--line);min-height:0}
.main{flex:1;min-width:0;display:flex;flex-direction:column;min-height:0;background:#fff}
.sidehead{padding:10px 12px;border-bottom:1px solid var(--line);display:flex;gap:8px;flex-wrap:wrap}
.sidehead .fin{flex:1}
#roomlist,#tree{flex:1;min-height:0}
.rsec{font-size:11.5px;color:var(--sub);font-weight:600;padding:12px 14px 4px}
.room{display:flex;align-items:center;gap:10px;width:100%;padding:8px 12px}
.room:hover{background:#F5F6F8}
.room.on{background:var(--soft)}
.room .rbd{flex:1;min-width:0;display:flex;flex-direction:column}
.room .rt{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.room .rt em{font-style:normal;font-weight:500;font-size:11px;color:var(--gold);margin-left:5px}
.room .rp{font-size:12.5px;color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.room .rr{flex:0 0 auto;display:flex;flex-direction:column;align-items:flex-end;gap:3px;font-size:11px;color:var(--sub)}
.shead{flex:0 0 auto;display:flex;align-items:center;gap:10px;padding:10px 16px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.shead .st{display:flex;flex-direction:column;min-width:0;flex:1}
.shead .st b{font-size:15px}
.shead .st span{font-size:12px;color:var(--sub)}
.shead .sr{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.back{display:none;width:32px;height:32px;border-radius:8px;align-items:center;justify-content:center;color:var(--sub)}
.back svg{width:20px;height:20px}
.stream{flex:1;min-height:0;padding:8px 0 20px}
.sfoot{flex:0 0 auto;font-size:12px;color:var(--sub);padding:8px 16px;border-top:1px solid var(--line);background:#FAFBFC}
.day{display:flex;align-items:center;gap:12px;color:var(--sub);font-size:12px;padding:14px 18px 6px}
.day:before,.day:after{content:"";flex:1;height:1px;background:var(--line)}
.msg{display:flex;gap:10px;padding:7px 18px;align-items:flex-start}
.msg:hover{background:#FAFBFC}
.msg.me{background:#FFFBEB}
.msg.flash{animation:fl 2.4s ease-out}
@keyframes fl{0%,40%{background:#FDE68A}100%{background:transparent}}
.msg .mb{min-width:0;flex:1}
.msg .mh{display:flex;align-items:baseline;gap:7px;flex-wrap:wrap}
.msg .mh .to{color:var(--sub);font-size:12.5px}
.msg .mh .tm{color:#9CA3AF;font-size:11.5px}
.msg .mh .new{color:#DC2626;font-size:11px;font-weight:700}
.msg .mx{white-space:pre-wrap;word-break:break-word;overflow-wrap:anywhere}
.more{display:block;margin:10px auto;padding:7px 16px;border:1px solid var(--line);border-radius:16px;background:#fff;color:var(--accent);font-size:12.5px}
.tabs{display:flex;gap:4px;border-bottom:1px solid var(--line);padding:0 18px;background:#fff;position:sticky;top:0;z-index:2;flex-wrap:wrap;align-items:center}
.tab{padding:11px 12px;color:var(--sub);font-weight:600;border-bottom:2px solid transparent}
.tab.on{color:var(--ink);border-bottom-color:var(--accent)}
.tabs .sp{flex:1}
.tabs .fl{display:flex;gap:8px;padding:8px 0;align-items:center;flex-wrap:wrap;font-size:12.5px;color:var(--sub)}
.note{background:#FFFBEB;border:1px solid #FDE68A;border-radius:10px;padding:10px 14px;margin:14px 18px 0;font-size:13px}
.note summary{cursor:pointer;font-weight:600}
.note ul{margin:8px 0 2px;padding-left:20px}
.kan{display:flex;gap:12px;padding:14px 18px 40px;align-items:flex-start;overflow-x:auto}
.kcol{flex:0 0 272px;background:#EBEDF1;border-radius:12px;padding:8px;max-height:calc(100vh - 190px);display:flex;flex-direction:column}
.kcol.sub{background:#F1F2F5}
.kh{display:flex;align-items:center;gap:8px;padding:4px 6px 8px;font-weight:700;font-size:13px}
.kh span{color:var(--sub);font-weight:600}
.kb{overflow:auto;display:flex;flex-direction:column;gap:8px;min-height:30px}
.card{display:block;width:100%;background:#fff;border-radius:9px;padding:9px 10px;box-shadow:0 1px 2px rgba(16,19,26,.08);border:1px solid transparent}
.card:hover{border-color:#A5B4FC}
.card .ch{display:flex;align-items:center;gap:6px;margin-bottom:4px}
.card .no{font-size:11.5px;color:var(--sub);font-weight:700}
.card .ch .avs{margin-left:auto}
.card .cq{font-size:13px;line-height:1.45;word-break:break-word}
.card .cs{font-size:11.5px;color:var(--sub);margin-top:5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card .ot{font-size:11px;color:var(--sub)}
.tw{overflow-x:auto;margin:10px 0}
table{border-collapse:collapse;font-size:13px;min-width:100%}
th,td{border:1px solid var(--line);padding:6px 9px;vertical-align:top;text-align:left}
th{background:#F5F6F8;font-weight:600;white-space:nowrap}
h2.sec{font-size:15px;margin:22px 0 10px}
h2.sec small{font-weight:500;color:var(--sub);font-size:12.5px;margin-left:6px}
.bl{background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden}
.blr{display:flex;gap:10px;padding:10px 12px;border-top:1px solid var(--line);align-items:flex-start}
.blr:first-child{border-top:0}
.blr .rk{flex:0 0 54px}
.blr .bt{flex:1;min-width:0}
.blr .bt b{font-weight:600}
.blr .bt div{font-size:12.5px;color:var(--sub);margin-top:2px;word-break:break-word}
.blr .br{flex:0 0 auto;display:flex;flex-direction:column;align-items:flex-end;gap:4px;max-width:36%}
.refs{display:flex;gap:4px;flex-wrap:wrap;justify-content:flex-end}
.tree{padding:6px 6px 30px}
.tree details{margin-left:6px}
.tree summary{cursor:pointer;padding:5px 8px;border-radius:6px;font-weight:600;font-size:13px;list-style-position:inside}
.tree summary:hover{background:#F5F6F8}
.tree summary span{color:var(--sub);font-weight:500;font-size:11.5px;margin-left:4px}
.tdoc{display:flex;align-items:center;gap:6px;width:100%;padding:5px 8px 5px 22px;border-radius:6px;font-size:13px}
.tdoc:hover{background:#F5F6F8}
.tdoc.on{background:var(--soft);font-weight:600}
.tdoc .tn{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tdoc .x{flex:0 0 auto;font-size:10.5px;color:var(--warn);background:#FEF3C7;border-radius:7px;padding:0 5px}
.tflag{margin:8px 8px 0;padding:8px 10px;border-radius:8px;background:#FEF2F2;border:1px solid #FECACA;font-size:12.5px}
.tflag.g{background:#F5F6F8;border-color:var(--line)}
.tflag summary{cursor:pointer;font-weight:600}
.tflag ul{margin:6px 0 0;padding-left:18px}
.seg{display:flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;font-size:12px;width:100%}
.seg button{flex:1;padding:5px 4px;text-align:center;color:var(--sub);background:#fff}
.seg button.on{background:var(--soft);color:var(--accent);font-weight:700}
.page{padding:22px 30px 80px;max-width:920px;overflow-wrap:anywhere}
.page h1.pt{font-size:24px;margin:0 0 6px;line-height:1.3}
.pmeta{font-size:12.5px;color:var(--sub);display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.props{border:1px solid var(--line);border-radius:10px;background:#FAFBFC;margin:0 0 20px;overflow:hidden}
.props .pr{display:flex;border-top:1px solid var(--line)}
.props .pr:first-child{border-top:0}
.props .pk{flex:0 0 118px;padding:8px 12px;font-weight:600;color:#374151;background:#F1F3F6;font-size:12.5px}
.props .pv{flex:1;min-width:0;padding:8px 12px;white-space:pre-wrap;word-break:break-word}
.props .none{color:#9CA3AF}
.mdb h1{font-size:21px;margin:26px 0 10px}.mdb h2{font-size:18px;margin:26px 0 8px;padding-bottom:5px;border-bottom:1px solid var(--line)}.mdb h3{font-size:15.5px;margin:20px 0 6px}.mdb h4,.mdb h5,.mdb h6{font-size:14px;margin:16px 0 4px}
.mdb p{margin:8px 0}.mdb ul,.mdb ol{margin:6px 0;padding-left:24px}.mdb li{margin:2px 0}
.mdb pre{background:#10131A;color:#E5E7EB;border-radius:8px;padding:12px 14px;overflow:auto;font-size:12.5px;line-height:1.5}
.mdb pre code{background:none;color:inherit;padding:0;word-break:normal}
.mdb blockquote{margin:10px 0;padding:4px 14px;border-left:3px solid #C7D2FE;background:#F8F9FF;color:#374151}
.mdb hr{border:0;border-top:1px solid var(--line);margin:20px 0}
.dead{color:#6B7280;border-bottom:1px dotted #9CA3AF}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:14px}
.sc{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px}
.sc .sh{display:flex;align-items:center;gap:10px;margin-bottom:10px}
.sc .sh .sn{flex:1;min-width:0}
.sc .sh .sn b{font-size:15px;display:block}
.sc .sh .sn span{font-size:12px;color:var(--sub);display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sc .row{display:flex;gap:8px;font-size:12.5px;padding:3px 0}
.sc .row .k{flex:0 0 78px;color:var(--sub)}
.sc .row .v{flex:1;min-width:0;word-break:break-word}
.sc .row .v button{color:inherit;text-align:left}
.sc .row .v button:hover{color:var(--accent)}
.sc .tm{color:#9CA3AF;font-size:11.5px}
.mates{margin-top:10px;border-top:1px dashed var(--line);padding-top:9px}
.mates .mt{font-weight:600;font-size:12.5px;margin-bottom:4px}
.mate{display:flex;gap:8px;align-items:flex-start;font-size:12.5px;padding:3px 0}
.mate .chip{flex:0 0 auto}
.mate .md{flex:1;min-width:0;word-break:break-word}
.mate .md small{display:block;color:#9CA3AF;font-size:11px}
details.fold{margin-top:6px}
details.fold>summary{cursor:pointer;font-size:12.5px;color:var(--sub)}
.job{border:1px solid var(--line);border-radius:9px;padding:8px 10px;margin:6px 0;font-size:12.5px;background:#FAFBFC}
.job .jh{display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:3px}
.job .jd{font-weight:600;word-break:break-word}
.job .jq{color:#4B5563;word-break:break-word;font-family:ui-monospace,Menlo,monospace;font-size:11.5px;margin-top:3px}
.job .jp{color:var(--sub);font-size:11.5px;word-break:break-all}
.hire{display:flex;align-items:center;gap:7px;font-weight:600;font-size:12.5px;margin:12px 0 2px}
.sum{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:6px}
.sum .box{background:#fff;border:1px solid var(--line);border-radius:10px;padding:9px 14px;min-width:120px}
.sum .box b{display:block;font-size:19px}
.sum .box span{font-size:12px;color:var(--sub)}
.hit{display:block;width:100%;background:#fff;border:1px solid var(--line);border-radius:10px;padding:9px 12px;margin:7px 0}
.hit:hover{border-color:#A5B4FC}
.hit .hh{font-size:12px;color:var(--sub);display:flex;gap:8px;flex-wrap:wrap}
.hit .hh b{color:var(--ink)}
.hit .hx{margin-top:3px;word-break:break-word;white-space:pre-wrap}
#modal{position:fixed;inset:0;background:rgba(16,19,26,.45);display:flex;align-items:flex-start;justify-content:center;padding:6vh 16px;z-index:20;overflow:auto}
#modal[hidden]{display:none}
.mbox{background:#fff;border-radius:14px;max-width:720px;width:100%;padding:20px 22px 24px;box-shadow:0 20px 50px rgba(0,0,0,.25)}
.mbox .mhd{display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap}
.mbox .mhd b{font-size:17px}
.mbox .cl{margin-left:auto;width:30px;height:30px;border-radius:8px;color:var(--sub);font-size:20px;text-align:center;line-height:30px}
.mbox .cl:hover{background:#F1F3F6}
.mbox .fk{font-size:12px;color:var(--sub);font-weight:600;margin:14px 0 3px}
.mbox .fv{word-break:break-word;white-space:pre-wrap}
.mbox .q{background:#FFFBEB;border-left:3px solid #F59E0B;padding:9px 12px;border-radius:0 8px 8px 0}
.said{display:block;width:100%;border:1px solid var(--line);border-radius:8px;padding:6px 10px;margin:5px 0;font-size:12.5px}
.said:hover{border-color:#A5B4FC}
.hero{background:linear-gradient(135deg,#10131A 0%,#1E1B4B 55%,#3730A3 100%);color:#fff;border-radius:16px;padding:22px 26px 20px;margin-bottom:18px}
.hero h1{margin:0;font-size:22px;letter-spacing:-.3px;line-height:1.3}
.hero p{margin:6px 0 0;color:#C7D2FE;font-size:13.5px;max-width:760px}
.hero .nums{display:flex;gap:10px 34px;flex-wrap:wrap;margin-top:18px}
.hero .nums div b{display:block;font-size:30px;line-height:1.1;font-weight:800;letter-spacing:-.5px}
.hero .nums div span{font-size:12px;color:#A5B4FC}
.hero .flow{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:16px;font-size:12px}
.hero .flow span{background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.18);border-radius:14px;padding:3px 10px;color:#E0E7FF}
.hero .flow i{font-style:normal;color:#818CF8}
.srcline{font-size:12px;color:var(--sub);display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:-6px 0 16px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--sub);margin:0 0 14px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.lg-dot{width:10px;height:10px;border-radius:50%;background:#10B981;display:inline-block}
.lg-dash{width:18px;height:11px;border:1.5px dashed #9CA3AF;border-radius:4px;display:inline-block}
.og{display:flex;flex-direction:column;align-items:center;min-width:0}
.og-top{display:flex;justify-content:center}
.og-top .og-node{min-width:240px}
.og-stem{width:2px;height:20px;background:#C7CDD8}
.og-lanes{display:grid;grid-template-columns:repeat(var(--n),minmax(190px,1fr));gap:14px;width:100%;position:relative;padding-top:20px}
.og-lanes:before{content:"";position:absolute;top:0;height:2px;background:#C7CDD8;left:calc((100% - (var(--n) - 1) * 14px) / (2 * var(--n)));right:calc((100% - (var(--n) - 1) * 14px) / (2 * var(--n)))}
.og-lane{position:relative;min-width:0}
.og-lane:before{content:"";position:absolute;top:-20px;left:50%;width:2px;height:20px;background:#C7CDD8}
.og-node{position:relative;display:flex;gap:10px;align-items:center;background:#fff;border:1px solid var(--line);border-radius:12px;padding:9px 11px;box-shadow:0 1px 2px rgba(16,19,26,.06);min-width:0}
.og-node.head{border-top:3px solid var(--c);padding:11px 12px}
.og-node.plan{border-style:dashed;border-color:#B8BEC9;background:#FAFBFC;box-shadow:none}
.og-node .nb{min-width:0;flex:1}
.og-node .nb b{display:flex;align-items:center;gap:6px;font-size:13.5px;line-height:1.3;flex-wrap:wrap}
.og-node.head .nb b{font-size:14.5px}
.og-node .nb span{display:block;font-size:11.5px;color:var(--sub);line-height:1.4;margin-top:2px}
.og-mates{display:inline-block;margin-top:4px;font-style:normal;font-size:11px;font-weight:600;color:#065F46;background:#D1FAE5;border-radius:8px;padding:0 6px}
.og-av{position:relative;display:inline-flex;flex:0 0 auto}
.og-av .live{position:absolute;right:-1px;bottom:-1px;width:12px;height:12px;border-radius:50%;background:#10B981;box-shadow:0 0 0 2px #fff}
.og-av .live.busy{animation:pulse 1.8s ease-out infinite}
@keyframes pulse{0%{box-shadow:0 0 0 2px #fff,0 0 0 2px rgba(16,185,129,.55)}100%{box-shadow:0 0 0 2px #fff,0 0 0 9px rgba(16,185,129,0)}}
.og-kids{margin:10px 0 0 18px;padding-left:14px;border-left:2px solid #DDE1E7;display:flex;flex-direction:column;gap:8px}
.og-kids>.og-node:before{content:"";position:absolute;left:-16px;top:50%;width:14px;height:2px;background:#DDE1E7}
.og-duty{display:flex;gap:6px;align-items:flex-start;font-size:11.5px;color:var(--sub);margin:9px 0 0 4px;line-height:1.45}
.og-duty svg{flex:0 0 auto;margin-top:2px}
.og-ext{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;width:100%;margin-top:26px}
.og-x{border:1.5px dashed #C7CDD8;border-radius:14px;padding:12px;background:#FAFBFC}
.og-xl{font-weight:700;font-size:13px;margin-bottom:8px;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.og-xl span{font-weight:500;color:var(--sub);font-size:12px}
.og-xm{display:flex;flex-direction:column;gap:8px}
.og-foot{display:flex;gap:8px;align-items:center;justify-content:center;font-size:12.5px;color:#374151;background:var(--soft);border-radius:10px;padding:9px 14px;margin-top:14px;width:100%}
.ly{display:flex;gap:16px;position:relative}
.ly-rail{flex:0 0 36px;display:flex;flex-direction:column;align-items:center}
.ly-rail:after{content:"";flex:1;width:2px;background:#DDE1E7;margin:6px 0 -6px}
.ly:last-child .ly-rail:after{display:none}
.ly-n{width:36px;height:36px;border-radius:50%;color:#fff;font-weight:800;display:flex;align-items:center;justify-content:center;font-size:15px;flex:0 0 auto}
.ly-b{flex:1;min-width:0;background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px 16px;margin-bottom:16px}
.ly-h{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.ly-h b{font-size:16px}
.ly-how{font-size:12px;font-weight:700;border:1px solid;border-radius:12px;padding:1px 9px}
.ly-m{display:flex;gap:6px 18px;flex-wrap:wrap;font-size:12.5px;margin:6px 0 12px;color:#374151}
.ly-m em{font-style:normal;color:var(--sub);margin-right:6px}
.rl-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px}
.rl-c{border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:#FAFBFC;min-width:0}
.rl-c>b{display:block;font-size:13px;margin-bottom:4px}
.rl-c ul{margin:0;padding-left:16px;font-size:12px;color:#374151}
.rl-c li{margin:2px 0}
.rl-c small{display:block;color:#9CA3AF;font-size:11px;margin-top:5px}
.rl-c p{margin:5px 0 6px;font-size:12px;color:#374151}
.rl-hh{display:flex;gap:7px;align-items:center;flex-wrap:wrap}
.rl-hh code{font-weight:600}
.rl-on{display:flex;gap:4px;flex-wrap:wrap}
.rl-files{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:6px 14px}
.rl-f{display:flex;gap:8px;align-items:center;font-size:12.5px;padding:5px 0;border-bottom:1px dashed var(--line);min-width:0}
.rl-f code{flex:0 0 auto}
.rl-f span{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#374151}
.rl-f .chip{flex:0 0 auto}
.rl-steps{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.rl-steps .chip{font-size:12px;line-height:22px;padding:0 10px;background:#FEF3C7;color:#92400E}
.rl-steps small{color:var(--sub);font-size:11.5px}
.rl-mem{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px}
.rl-mem div{border-left:3px solid #A78BFA;background:#F8F7FF;border-radius:0 8px 8px 0;padding:7px 10px;font-size:12px;color:#4B5563}
.rl-mem b{display:block;color:var(--ink);font-size:12.5px}
.lb-sec{display:flex;align-items:center;gap:8px}
.lb-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:10px}
.lb-c{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 13px;display:flex;gap:11px;min-width:0}
.lb-i{flex:0 0 34px;height:34px;border-radius:9px;display:flex;align-items:center;justify-content:center}
.lb-b{flex:1;min-width:0}
.lb-b b{font-size:13.5px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all}
.lb-b p{margin:4px 0 0;font-size:12px;color:#4B5563;line-height:1.45}
.lb-w{display:flex;gap:4px;flex-wrap:wrap;margin-top:5px}
.chip.rp{background:#EEF0FF;color:#3730A3}.chip.gl{background:#F1F5F9;color:#334155}.chip.pl{background:#FEF3C7;color:#92400E}
.lb-conn{display:flex;gap:10px;flex-wrap:wrap}
.lb-conn div{display:flex;align-items:center;gap:8px;background:#fff;border:1px solid var(--line);border-radius:22px;padding:6px 12px 6px 8px;font-size:13px}
.lb-conn div b{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-weight:600}
@media (max-width:720px){
 #app{flex-direction:column-reverse}
 #rail{flex:0 0 auto;flex-direction:row;padding:0 0 env(safe-area-inset-bottom);gap:0;overflow:visible}
 #rail .logo,#rail .foot{display:none}
 .rb{border-left:0;border-top:2px solid transparent;padding:6px 0 5px;font-size:10px;flex:1;gap:1px}
 .rb.on{border-top-color:#818CF8;border-left-color:transparent}
 .rb svg{width:20px;height:20px}
 .rb .bd{right:calc(50% - 22px);top:1px}
 #top{flex:0 0 auto;flex-wrap:wrap;padding:8px 10px;gap:6px 10px}
 #ttl{font-size:15px}
 #qbox{order:3;flex:1 0 100%;max-width:none}
 #stat{font-size:11px;white-space:normal;text-align:right;justify-content:flex-end;flex:1;flex-wrap:wrap}
 .two .side{flex:1 1 auto;border-right:0}
 .two.show-main .side{display:none}
 .two.show-side .main{display:none}
 .back{display:inline-flex}
 .msg{padding:7px 10px}
 .shead{padding:8px 10px}
 .shead .sr{width:100%}
 .shead .sr .fin{flex:1}
 .kan{padding:12px 10px 30px;scroll-snap-type:x mandatory}
 .kcol{flex:0 0 84vw;scroll-snap-align:center;max-height:none}
 .tabs{padding:0 8px}
 .tab{padding:10px 8px}
 .page{padding:16px 14px 60px}
 .page h1.pt{font-size:20px}
 .props .pk{flex:0 0 86px;padding:7px 8px}
 .props .pv{padding:7px 8px}
 .pad{padding:14px 10px 50px}
 .grid{grid-template-columns:1fr}
 .blr{flex-wrap:wrap}
 .blr .br{max-width:none;flex:1 0 100%;flex-direction:row;align-items:center;justify-content:flex-start}
 .note{margin:10px 10px 0}
 #rail{overflow-x:auto}
 .rb{flex:1 0 56px}
 .og-lanes{grid-template-columns:1fr;padding-top:10px}
 .og-lanes:before,.og-lane:before{display:none}
 .og-top .og-node{min-width:0}
 .rl-files{grid-template-columns:1fr}
 .ly{gap:10px}
 .ly-rail{flex:0 0 28px}
 .ly-n{width:28px;height:28px;font-size:13px}
 .hero{padding:18px 16px}
 .hero .nums div b{font-size:24px}
}
/* 사무실 */
.of-wrap{min-height:100%;display:flex;align-items:center;justify-content:center;background:#0E1016;padding:10px}
.of-stage{position:relative;flex:0 0 auto;width:min(100%,calc((100vh - 76px)*1.52));aspect-ratio:760/500;background:#1B1D2A;box-shadow:0 0 0 3px #2B3147,0 12px 40px rgba(0,0,0,.5);user-select:none;-webkit-user-select:none;overflow:hidden}
.of-svg{display:block;width:100%;height:100%;font-weight:700}
.of-svg text{pointer-events:none}
.of-serif{font-family:"Nanum Myeongjo","AppleMyungjo",Batang,"Apple SD Gothic Neo",serif}
.of-o{fill:transparent;stroke:transparent;stroke-width:1.2;cursor:pointer;outline:none}
.of-o:hover,.of-o:focus,.of-o.sel{fill:rgba(255,214,10,.12);stroke:#FFD60A;stroke-dasharray:4 2;animation:ofAnts .5s steps(6) infinite}
@keyframes ofAnts{to{stroke-dashoffset:-6}}
.of-typing .of-hl{animation:ofTap .34s steps(1) infinite}
.of-typing .of-hr{animation:ofTap .34s steps(1) infinite .17s}
@keyframes ofTap{0%{transform:translateY(0)}50%{transform:translateY(-1px)}}
.of-blink{animation:ofBlink 1.3s steps(1) infinite}
.of-blink.b{animation-duration:.9s;animation-delay:.3s}
@keyframes ofBlink{0%{opacity:1}50%{opacity:.3}}
.of-spark{animation:ofBlink .5s steps(1) infinite}
.of-spark.b{animation-delay:.25s}
.of-zz{animation:ofZz 2.4s steps(4) infinite}
.of-static{opacity:0;animation:ofStatic 8.4s steps(1) infinite}
@keyframes ofStatic{0%{opacity:0}95.24%,100%{opacity:1}}
.of-fan{animation:ofFan 1.1s linear infinite}
.of-fan.b{animation-duration:.8s}
@keyframes ofFan{to{transform:rotate(360deg)}}
.of-yay .of-bd{animation:ofYay .45s ease-out 2}
@keyframes ofYay{50%{transform:translateY(-5px)}}
.of-heart{animation:ofHeart 1.6s ease-out forwards}
@keyframes ofHeart{0%{opacity:0;transform:translateY(0)}20%{opacity:1}100%{opacity:0;transform:translateY(-10px)}}
.of-neon{animation:ofNeon 3.2s steps(1) infinite}
@keyframes ofNeon{0%,100%{opacity:1}46%{opacity:.35}48%{opacity:1}51%{opacity:.5}53%{opacity:1}}
@keyframes ofZz{0%{transform:translate(0,0);opacity:1}100%{transform:translate(2px,-4px);opacity:.15}}
.of-alert{animation:ofTap .4s steps(1) infinite}
.of-run .of-la{animation:ofLeg .22s steps(1) infinite}
.of-run .of-lb{animation:ofLeg .22s steps(1) infinite .11s}
@keyframes ofLeg{0%{transform:translateY(0)}50%{transform:translateY(-2px)}}
@media (prefers-reduced-motion:reduce){.of-svg *{animation:none!important}.of-svg .of-ch:not([data-i="0"]),.of-svg .of-ad:not([data-j="0"]),.of-svg .of-static{display:none}}
.of-tip{position:absolute;transform:translate(-50%,-135%);background:#10131A;color:#fff;font-size:12.5px;font-weight:700;padding:3px 9px;border-radius:4px;border:2px solid #FFD60A;white-space:nowrap;pointer-events:none;z-index:3;box-shadow:3px 3px 0 rgba(0,0,0,.35)}
.of-tip[hidden]{display:none}
.of-help{position:absolute;right:8px;bottom:6px;font-size:11px;color:#FFFDF4;background:rgba(16,19,26,.7);padding:2px 9px;border-radius:4px;pointer-events:none;z-index:2}
.of-btn kbd,.of-tip kbd{display:inline-block;margin-left:6px;font:700 11px ui-monospace,SFMono-Regular,Menlo,monospace;background:#FFD60A;color:#1B1D2A;border-radius:3px;padding:0 5px}
.of-bub{position:absolute;transform:translateX(-50%);width:min(350px,46%);max-height:62%;overflow:auto;background:#FFFDF4;border:3px solid #1B1D2A;border-radius:6px;box-shadow:5px 5px 0 rgba(0,0,0,.35);padding:12px 14px;z-index:4;font-size:13px;user-select:text;-webkit-user-select:text}
.of-bh{display:flex;gap:10px;align-items:center;margin-bottom:6px;padding-right:26px}
.of-bn{display:flex;flex-direction:column;gap:3px;align-items:flex-start;min-width:0}
.of-bn b{font-size:15px}
.of-bk{font-size:11.5px;font-weight:700;color:#6B7280;margin:8px 0 3px}
.of-bl{background:#fff;border:1px solid #E3E6EB;border-radius:6px;padding:6px 9px;margin-bottom:5px;word-break:break-word}
.of-bl small{display:block;color:#9CA3AF;font-size:11px;margin-top:2px}
.of-bl.none{color:#9CA3AF}
.of-br{display:flex;justify-content:space-between;gap:10px;padding:4px 0;border-top:1px dashed #D9D0BB;font-size:12.5px}
.of-br span{color:#6B7280;flex:0 0 auto}
.of-br b{text-align:right}
.of-ba{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}
.of-btn{background:#1B1D2A;color:#fff;border:2px solid #1B1D2A;border-radius:5px;padding:4px 10px;font-weight:700;font-size:12.5px;box-shadow:2px 2px 0 rgba(0,0,0,.25);white-space:nowrap}
.of-btn.ghost{background:#fff;color:#1B1D2A}
.of-btn:hover{filter:brightness(1.15)}
.of-x{position:absolute;right:8px;top:6px;width:26px;height:26px;border-radius:5px;font-size:19px;line-height:24px;text-align:center;color:#6B7280;background:rgba(255,255,255,.85);z-index:2}
.of-x:hover{background:#E5E7EB}
.of-md{flex:0 0 auto;width:30px;height:30px;border-radius:50%;border:3px solid #1B1D2A;position:relative}
.of-md:after{content:"";position:absolute;left:8px;top:8px;width:8px;height:8px;background:#fff;transform:rotate(45deg)}
.of-tr{display:flex;gap:6px;margin-bottom:5px}
.of-tr input{flex:1;min-width:0;border:2px solid #1B1D2A;border-radius:5px;padding:5px 9px;background:#fff;outline:0}
.of-tr input:focus{border-color:#4F46E5}
.of-bub small{color:#6B7280;font-size:11.5px}
.of-sq{background:#fff;border:2px solid #1B1D2A;border-radius:10px 10px 10px 2px;padding:8px 11px;white-space:pre-wrap;word-break:break-word;max-height:140px;overflow:auto}
.of-sn{margin-top:8px;font-size:12.5px;color:#065F46;background:#D1FAE5;border-radius:5px;padding:5px 9px}
.of-sn.bad{color:#92400E;background:#FEF3C7}
.of-dim{position:absolute;inset:0;background:rgba(8,10,16,.62);display:flex;align-items:center;justify-content:center;z-index:5;padding:3%}
.of-pan{position:relative;max-width:100%;max-height:100%;width:min(760px,100%);display:flex;flex-direction:column;background:#FFFDF4;border-radius:4px;box-shadow:0 18px 50px rgba(0,0,0,.5);user-select:text;-webkit-user-select:text;font-size:13.5px;animation:ofPop .16s steps(3)}
.of-pan.again{animation:none}
@keyframes ofPop{0%{transform:scale(.92);opacity:.4}100%{transform:none;opacity:1}}
.of-scrl{overflow:auto;min-height:0;-webkit-overflow-scrolling:touch}
.of-pan>.of-scrl{padding:22px 26px 24px}
.of-h{font-size:20px;margin:0 0 4px;padding-right:30px}
.of-h small{font-size:12.5px;font-weight:500;color:#6B7280;margin-left:8px}
.of-sub{color:#6B7280;margin:0 0 10px;font-size:12.5px}
.of-pan h3{font-size:14.5px;margin:18px 0 6px;padding-bottom:4px;border-bottom:2px solid #1B1D2A}
.of-pan h4{font-size:13.5px;margin:12px 0 2px}
.of-pan ul{margin:4px 0;padding-left:20px}
.of-pan li{margin:3px 0;word-break:break-word}
.of-ph{color:#9CA3AF;text-align:center;padding:40px 16px}
.p-frame{border:14px solid #6B4A2B;outline:3px solid #C9A227;outline-offset:-11px;border-radius:2px}
.p-scroll{width:min(640px,100%);background:none;box-shadow:none;padding:0 14px}
.p-scroll .of-x{top:22px;right:30px}
.of-rod{flex:0 0 16px;background:#3B2A1A;border-radius:8px;margin:0 -14px;box-shadow:0 3px 0 rgba(0,0,0,.3);position:relative;z-index:1}
.of-silk{background:#FBF6E6;border-left:10px solid #7A1F1F;border-right:10px solid #7A1F1F;padding:26px 34px!important;text-align:center;box-shadow:0 18px 50px rgba(0,0,0,.5)}
.of-silk .of-h{letter-spacing:6px;color:#7A1F1F;font-size:24px;border-bottom:1px solid #C9A227;padding:0 0 10px}
.of-silk blockquote{margin:20px 0 4px;font-size:16.5px;line-height:1.7;font-weight:700;color:#1B1D2A;word-break:keep-all}
.of-silk cite{font-style:normal;font-size:11.5px;color:#8A7A5A}
.p-cal{width:min(740px,100%);border-top:20px solid #D64545;border-radius:6px}
.of-calh{display:flex;align-items:center;justify-content:center;gap:18px;padding:10px 0 8px;flex:0 0 auto}
.of-calh b{font-size:18px}
.of-calh button{width:30px;height:30px;border-radius:5px;font-size:20px;line-height:24px;text-align:center;border:2px solid #1B1D2A;background:#fff}
.of-calg{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;padding:0 16px;flex:0 0 auto}
.of-calg .wd{text-align:center;font-size:11.5px;color:#6B7280;font-weight:700}
.of-cd{min-height:46px;border:1px solid #E3E6EB;border-radius:5px;background:#fff;padding:3px 5px;display:flex;flex-wrap:wrap;gap:2px;align-content:flex-start}
.of-cd.none{border:0;background:none}
.of-cd b{flex:0 0 100%;font-size:13px;line-height:20px}
.of-cd i{font-style:normal;font-size:10px;line-height:13px;border-radius:3px;padding:0 4px;white-space:nowrap}
.of-cd .c1{background:#FEF3C7;color:#92400E}.of-cd .c2{background:#FEE2E2;color:#991B1B}.of-cd .c3{background:#CCFBF1;color:#115E59}.of-cd .c4{background:#E0E7FF;color:#3730A3}
.of-cd.today b{flex:0 0 22px;width:22px;height:22px;line-height:22px;background:#D64545;color:#fff;border-radius:50%;text-align:center;margin-right:60%}
.of-cd.on{border:2px solid #1B1D2A;box-shadow:2px 2px 0 rgba(0,0,0,.2)}
.of-cald{padding:6px 22px 18px;border-top:1px dashed #C9CED8;margin-top:10px;flex:1 1 auto}
.of-cald p{margin:6px 0 2px}
.p-cab{width:min(1120px,100%);height:100%;background:#8B93A7;border:4px solid #1B1D2A;padding:10px}
.p-cab>.of-x{top:14px;right:16px}
.of-cab{display:flex;gap:10px;flex:1;min-height:0}
.of-drs{flex:0 0 150px;display:flex;flex-direction:column;gap:6px;padding-right:8px}
.of-dr{position:relative;flex:0 0 auto;background:#B7BEC9;border:2px solid #1B1D2A;border-radius:3px;padding:7px 9px 12px;display:flex;justify-content:space-between;align-items:center;gap:6px;font-weight:700;font-size:12.5px;box-shadow:inset 0 -4px 0 rgba(0,0,0,.12)}
.of-dr span{background:#FFFDF4;border:1px solid #1B1D2A;padding:0 6px;border-radius:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.of-dr em{font-style:normal;color:#2B3147}
.of-dr i{position:absolute;left:50%;bottom:3px;width:26px;height:4px;margin-left:-13px;background:#5B6275;border-radius:2px}
.of-dr.on{background:#FFD60A;transform:translateX(6px)}
.of-files{flex:0 0 260px;background:#5B6275;border:2px solid #1B1D2A;border-radius:3px;padding:8px 8px 8px 6px;display:flex;flex-direction:column;gap:3px}
.of-file{flex:0 0 auto;background:#F6D98B;border:1px solid #8A6A1F;border-radius:6px 6px 0 0;padding:5px 9px;font-size:12.5px;display:flex;justify-content:space-between;gap:8px}
.of-file span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.of-file small{color:#6B5B2A;flex:0 0 auto}
.of-file.on{background:#FFFDF4;transform:translateX(4px);font-weight:700}
.of-sheet{flex:1;min-width:0;background:#FFFDF4;border:1px solid #C9CED8;box-shadow:3px 3px 0 rgba(0,0,0,.25);padding:20px 26px 30px}
.of-sheet h1{font-size:19px;margin:0 0 4px;padding-right:30px}
.of-pm{font-size:11.5px;color:#6B7280;margin-bottom:10px}
.of-na{color:inherit;cursor:default}
.of-na:hover{text-decoration:none}
.p-shelf{background:#8A6238}
.of-spines{flex:0 0 310px;background:#5E4326;border:2px solid #1B1D2A;padding:8px;display:flex;flex-direction:column;gap:5px}
.of-spine{flex:0 0 auto;background:var(--c);color:#fff;border-radius:2px;padding:7px 10px;border-left:6px solid rgba(0,0,0,.25);display:flex;flex-direction:column}
.of-spine span{font-weight:700}
.of-spine small{opacity:.88;font-size:11.5px}
.of-spine.on{transform:translateX(8px);box-shadow:-3px 3px 0 rgba(0,0,0,.3)}
.p-book{width:min(920px,100%);height:88%;background:#4F46E5;border:4px solid #1B1D2A;padding:10px;border-radius:6px}
.of-book{display:flex;flex:1;min-height:0;background:#FFFDF4;border-radius:3px}
.of-pg{flex:1;min-width:0;padding:22px 24px}
.of-pg.left{flex:0 0 38%;border-right:2px solid #D9D0BB;box-shadow:inset -14px 0 14px -14px rgba(0,0,0,.25);display:flex;flex-direction:column;gap:6px}
.of-pg.right h3{margin-top:0}
.of-bkc{display:flex;justify-content:space-between;border:2px solid #1B1D2A;border-left:10px solid var(--c);border-radius:3px;padding:6px 10px;font-weight:700;background:#fff}
.of-bkc.on{background:var(--c);color:#fff;transform:translateX(6px)}
.of-bkc em{font-style:normal}
.of-li{padding:7px 0;border-bottom:1px dashed #D9D0BB}
.of-li b{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px}
.of-li p{margin:2px 0 0;color:#4B5563;font-size:12.5px}
.p-wb{border:10px solid #9AA3B2;background:#FDFEFF;border-radius:6px}
.of-mag{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0}
.of-mag div{border:2px solid #1B1D2A;border-radius:6px;padding:6px 14px;text-align:center;box-shadow:3px 3px 0 rgba(0,0,0,.15);background:#fff}
.of-mag b{display:block;font-size:24px;line-height:1.15}
.of-mag span{font-size:12px;color:#475569}
.of-mag.sm b{font-size:17px}
.of-wl{display:flex;gap:8px;align-items:baseline;padding:5px 0;border-bottom:1px dashed #D5D9E2}
.of-wl>span:nth-child(2){flex:1;min-width:0;word-break:break-word}
.of-wl small{color:#6B7280;white-space:nowrap}
.p-memo{background:#8A5A2B;border:4px solid #1B1D2A}
.p-memo .of-h,.p-memo .of-sub{color:#FFFDF4}
.of-note{background:#FFF3A3;color:#1B1D2A;padding:9px 12px;margin:8px 0;box-shadow:2px 3px 0 rgba(0,0,0,.3);word-break:break-word}
.of-note:nth-child(odd){background:#FDE68A}
.of-note small{display:block;font-size:11px;color:#6B5B2A;margin-bottom:2px}
.p-org{width:min(1180px,100%);border:12px solid #7A5C3A;background:#F7F2E6}
.p-org .og{padding:6px 0 0}
@media (max-width:720px){
 .of-wrap{align-items:flex-start;justify-content:flex-start;padding:6px}
 .of-stage{width:1150px}
 .of-dim{position:fixed;padding:10px 8px 70px}
 .of-bub{position:fixed;left:8px!important;right:8px;top:auto!important;bottom:74px!important;transform:none;width:auto;max-height:60vh}
 .of-cab{flex-direction:column}
 .of-drs{flex:0 0 auto;flex-direction:row;overflow:auto}
 .of-files,.of-spines{flex:0 0 150px}
 .of-book{flex-direction:column}
 .of-pg.left{flex:0 0 auto}
 .of-help{display:none}
}
/*GWCSS*/
</style>
</head>
<body>
<div id="app">
<nav id="rail"></nav>
<div id="col">
<header id="top">
<div id="ttl">사내포털</div>
<label id="qbox"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></svg><input id="q" type="search" placeholder="대표 말씀·메신저·지시사항·문서·회의록에서 찾기" autocomplete="off"></label>
<div id="stat"></div>
</header>
<main id="view"><div class="empty">읽는 중이에요.</div></main>
</div>
</div>
<div id="modal" hidden></div>
<noscript><div style="padding:30px">이 화면은 스크립트가 켜진 브라우저(사파리·크롬)에서 열어야 보여요.</div></noscript>
<script id="snap" type="application/json"></script>
<script>var CFG=/*CFG*/{};</script>
<script>
(function(){
'use strict';
var DOCS_ROOT=/*DOCS_ROOT*/'';
var POLL_MS=/*POLL_MS*/30000,REPO_NAME=/*REPO_NAME*/'',DOCS_NAME=/*DOCS_NAME*/'';
function cfgv(path,dflt){var c=CFG,a=path.split('.');for(var i=0;i<a.length;i++){if(!c||typeof c!=='object'||!(a[i] in c))return dflt;c=c[a[i]]}return c==null?dflt:c}
var S={d:null,msgs:[],rooms:{},known:null,fresh:{},unread:{},view:'chat',room:'all',pane:'side',win:{},open:{},det:{},inq:'',roomq:'',ceoTo:'',btab:'ledger',fOwner:'',fPrio:'',doc:null,meet:null,docq:'',docf:'all',bodies:{},find:null,q:'',boot:'',gen:0,snap:false,err:false,readAt:0,docIdx:{},pbodies:{},ofDraft:'',of:{sel:null,open:null,talk:null,said:null,calM:null,calD:null,drawer:null,doc:null,meet:null,bk:'skills',pos:null,alert:{},hi:0,fresh:false}};
var ICON={
clipboard:'<rect x="6" y="5" width="12" height="15" rx="2"/><rect x="9" y="3" width="6" height="4" rx="1" fill="#fff"/><path d="M9 11h6M9 15h4"/>',
bulb:'<path d="M9.5 17h5M10.5 20h3M8.5 14a5.5 5.5 0 1 1 7 0c-.7.6-1 1.2-1 2h-5c0-.8-.3-1.4-1-2z"/>',
gear:'<circle cx="12" cy="12" r="3.2"/><path d="M12 3.5v2.6M12 17.9v2.6M3.5 12h2.6M17.9 12h2.6M6 6l1.9 1.9M16.1 16.1L18 18M6 18l1.9-1.9M16.1 7.9L18 6"/>',
window:'<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M3.5 9.5h17"/><path d="M6.5 7.3h.01M9 7.3h.01"/>',
search:'<circle cx="11" cy="11" r="5.5"/><path d="M15.2 15.2L20 20"/>',
brush:'<path d="M18.5 3.5l2 2L11 15l-3 1 1-3z"/><path d="M8 16c-2.5 0-3.5 1.6-3.5 4 2.4 0 4.5-.8 4.5-3"/>',
megaphone:'<path d="M4 10v4h3l7 4V6l-7 4z"/><path d="M17 9.5a3.5 3.5 0 0 1 0 5M7.5 14l1 5h2.3"/>',
flask:'<path d="M9.5 3h5M10.5 3v6l-5 9a1.5 1.5 0 0 0 1.3 2.2h10.4a1.5 1.5 0 0 0 1.3-2.2l-5-9V3"/><path d="M8 15h8"/>',
shield:'<path d="M12 3l7 2.5V11c0 4.5-3 8-7 10-4-2-7-5.5-7-10V5.5z"/><path d="M9 12l2 2 4-4"/>',
chart:'<path d="M4 20V4M4 20h16"/><path d="M8 16v-4M12 16V8M16 16v-6"/>',
people:'<circle cx="9" cy="9" r="3"/><path d="M3.5 19c0-3 2.5-5 5.5-5s5.5 2 5.5 5"/><circle cx="16.5" cy="8" r="2.3"/><path d="M16.5 13.2c2.4 0 4 1.8 4 4.3"/>',
briefcase:'<rect x="3.5" y="8" width="17" height="11" rx="2"/><path d="M9 8V6a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 6v2M3.5 13h17"/>',
building:'<rect x="6" y="4" width="12" height="16" rx="1"/><path d="M9.5 8h1M13.5 8h1M9.5 12h1M13.5 12h1M11 20v-3h2v3"/>',
crown:'<path d="M4 17l-1-9 5 4 4-7 4 7 5-4-1 9z" fill="#FBBF24" stroke="#FBBF24"/><path d="M5 20h14" stroke="#FBBF24"/>',
rocket:'<path d="M12 3c3 2 4.5 5.5 4.5 9l-2 3h-5l-2-3C7.5 8.5 9 5 12 3z"/><circle cx="12" cy="10" r="1.5"/><path d="M9.5 18l-1 3M14.5 18l1 3M12 18v3"/>',
terminal:'<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M7.5 10l3 2.5-3 2.5M12.5 15.5h4"/>',
lock:'<rect x="5.5" y="10.5" width="13" height="9.5" rx="2"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5M12 14.5v2"/>',
scale:'<path d="M12 4v16M7.5 20h9M5.5 8h13M5.5 8L3 14a3 3 0 0 0 5 0zM18.5 8L16 14a3 3 0 0 0 5 0z"/>',
database:'<ellipse cx="12" cy="6.5" rx="6.5" ry="2.8"/><path d="M5.5 6.5v11c0 1.5 2.9 2.8 6.5 2.8s6.5-1.3 6.5-2.8v-11M5.5 12c0 1.5 2.9 2.8 6.5 2.8s6.5-1.3 6.5-2.8"/>',
headset:'<path d="M5 14v-2a7 7 0 0 1 14 0v2"/><rect x="3.5" y="13" width="3.5" height="5.5" rx="1.2"/><rect x="17" y="13" width="3.5" height="5.5" rx="1.2"/><path d="M19 18.5c0 1.5-1.5 2.5-4 2.5h-2"/>',
person:'<circle cx="12" cy="9" r="3.5"/><path d="M5 20c0-3.5 3-6 7-6s7 2.5 7 6"/>',
chat:'<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4A2.5 2.5 0 0 1 4 13.5z"/>',
board:'<rect x="3.5" y="4" width="5" height="16" rx="1.2"/><rect x="9.5" y="4" width="5" height="11" rx="1.2"/><rect x="15.5" y="4" width="5" height="7" rx="1.2"/>',
doc:'<path d="M7 3.5h7l4 4V19a1.5 1.5 0 0 1-1.5 1.5h-9.5A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5z"/><path d="M14 3.5V8h4M8.5 12h7M8.5 16h5"/>',
meet:'<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M8 3v4M16 3v4M4 10h16M8 14h5"/>',
back:'<path d="M15 5l-7 7 7 7"/>',
pie:'<path d="M12 3.5a8.5 8.5 0 1 0 8.5 8.5H12z"/><path d="M15 3.8A8.5 8.5 0 0 1 20.2 9H15z"/>',
coin:'<circle cx="12" cy="12" r="8"/><path d="M14.5 9.2c-.5-.8-1.4-1.2-2.5-1.2-1.4 0-2.5.8-2.5 1.9 0 2.6 5 1.5 5 4.2 0 1.1-1.1 1.9-2.5 1.9-1.2 0-2.1-.5-2.6-1.3M12 6.5V8M12 16v1.5"/>',
box:'<path d="M4 8l8-4 8 4v8l-8 4-8-4z"/><path d="M4 8l8 4 8-4M12 12v8"/>',
org:'<rect x="9" y="3" width="6" height="5" rx="1.2"/><rect x="3" y="16" width="6" height="5" rx="1.2"/><rect x="15" y="16" width="6" height="5" rx="1.2"/><path d="M12 8v4M6 16v-4h12v4"/>',
rules:'<path d="M6 4.5A1.5 1.5 0 0 1 7.5 3H18v15H7.5A1.5 1.5 0 0 0 6 19.5z"/><path d="M6 19.5A1.5 1.5 0 0 0 7.5 21H18v-3M9.5 7.5h5M9.5 11h5"/>',
library:'<rect x="3.5" y="4" width="4" height="16" rx="1"/><rect x="9.5" y="4" width="4" height="16" rx="1"/><path d="M15.6 5.4l3-.8 2.9 14.6-3 .8z"/>',
bolt:'<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
memory:'<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9.5 3v3M14.5 3v3M9.5 18v3M14.5 18v3M3 9.5h3M3 14.5h3M18 9.5h3M18 14.5h3"/>',
slash:'<rect x="3.5" y="4" width="17" height="16" rx="3"/><path d="M14 8l-4 8"/>',
robot:'<rect x="5" y="8" width="14" height="11" rx="3"/><path d="M12 5v3M9.5 13h.01M14.5 13h.01M9.5 16h5"/><circle cx="12" cy="4" r="1"/>',
puzzle:'<path d="M10 4h4v1.5a1.5 1.5 0 0 0 3 0V4h3v6h-1.5a1.5 1.5 0 0 0 0 3H20v7h-6v-1.5a1.5 1.5 0 0 0-3 0V20H4v-7h1.5a1.5 1.5 0 0 0 0-3H4V4z"/>',
plug:'<path d="M9 3v5M15 3v5M6.5 8h11v3a5.5 5.5 0 0 1-11 0zM12 16.5V21"/>',
spark:'<path d="M12 3l2.2 5.8L20 11l-5.8 2.2L12 19l-2.2-5.8L4 11l5.8-2.2z"/>'
};
var LOGO={
logo_claude:'<g stroke="#D97757" stroke-width="2.3" stroke-linecap="round"><path d="M12 12L12 3.2M12 12L16.6 4.4M12 12L19.8 7.6M12 12L20.8 12.6M12 12L18.6 17.8M12 12L14.2 20.6M12 12L9.6 20.4M12 12L5 17.6M12 12L3.2 12.4M12 12L4.6 7M12 12L8.2 4.2"/></g>'
};
function svg(name,px,color){return '<svg viewBox="0 0 24 24" width="'+px+'" height="'+px+'" fill="none" stroke="'+(color||'currentColor')+'" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+(ICON[name]||ICON.person)+'</svg>'}
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function pad2(n){return n<10?'0'+n:''+n}
function tm(ms){var d=new Date(ms),h=d.getHours();return(h<12?'오전 ':'오후 ')+(h%12||12)+':'+pad2(d.getMinutes())}
function dkey(ms){var d=new Date(ms);return d.getFullYear()*10000+(d.getMonth()+1)*100+d.getDate()}
function dlabel(ms){var d=new Date(ms);return d.getFullYear()+'년 '+(d.getMonth()+1)+'월 '+d.getDate()+'일 '+'일월화수목금토'.charAt(d.getDay())+'요일'}
function mdd(ms){var d=new Date(ms);return pad2(d.getMonth()+1)+'-'+pad2(d.getDate())}
function dt(ms){return ms?mdd(ms)+' '+tm(ms):''}
function shortT(ms){return dkey(ms)===dkey(S.d.now)?tm(ms):mdd(ms)}
function ago(ms){if(!ms)return'기록 없음';var s=Math.max(0,(S.d.now-ms)/1000);if(s<60)return'방금';if(s<3600)return Math.floor(s/60)+'분 전';if(s<86400)return Math.floor(s/3600)+'시간 전';return Math.floor(s/86400)+'일 전'}
function cut(s,n){s=String(s||'').replace(/\s+/g,' ').trim();return s.length>n?s.slice(0,n-1)+'…':s}
function words(q){return String(q||'').normalize('NFC').toLowerCase().split(/\s+/).filter(Boolean)}
function has(text,ws){var t=String(text||'').toLowerCase();for(var i=0;i<ws.length;i++){if(t.indexOf(ws[i])<0)return false}return true}
function escMark(s,ws){s=String(s||'');if(!ws||!ws.length)return esc(s);var low=s.toLowerCase(),cuts=[];ws.forEach(function(w){var i=0;while(w&&(i=low.indexOf(w,i))>=0){cuts.push([i,i+w.length]);i+=w.length}});if(!cuts.length)return esc(s);cuts.sort(function(a,b){return a[0]-b[0]});var out='',pos=0;cuts.forEach(function(c){if(c[0]<pos)return;out+=esc(s.slice(pos,c[0]))+'<mark>'+esc(s.slice(c[0],c[1]))+'</mark>';pos=c[1]});return out+esc(s.slice(pos))}
function P(k){return(S.d&&S.d.people[k])||{n:String(k||'').replace(/^x:/,''),full:'',c:'#9CA3AF',i:'person',kind:'other'}}
function nm(k){return P(k).n}
function av(k,size){var p=P(k);size=size||36;var sq=p.kind==='vendor'?' sq':'',st='width:'+size+'px;height:'+size+'px;';if(LOGO[p.i])return '<span class="av logo'+sq+'" style="'+st+'background:'+p.c+'" title="'+esc(p.n)+'"><svg viewBox="0 0 24 24" width="'+Math.round(size*.66)+'" height="'+Math.round(size*.66)+'">'+LOGO[p.i]+'</svg></span>';return '<span class="av'+sq+'" style="'+st+'background:'+p.c+'" title="'+esc(p.n)+'">'+svg(p.i,Math.round(size*.62),'#fff')+'</span>'}
function avs(keys,size){return '<span class="avs">'+keys.map(function(k){return k==='all'?'<span class="chip">모두</span>':av(k,size)}).join('')+'</span>'}
function empty(t){return '<div class="empty">'+esc(t)+'</div>'}
function opt(v,label,cur){return '<option value="'+esc(v)+'"'+(v===cur?' selected':'')+'>'+esc(label)+'</option>'}
function det(key){return ' data-det="'+esc(key)+'"'+(S.det[key]?' open':'')}

/* ── 메신저 ── */
function roomIdsOf(m){if(m.k==='p')return['all','p:'+[m.f,m.o].sort().join('|')];if(m.k==='c')return['ceo-all','dm:'+m.o];return['dm:'+m.f]}
function buildRooms(){var R={};S.msgs.forEach(function(m){roomIdsOf(m).forEach(function(id){var r=R[id]||(R[id]={id:id,n:0,last:null,list:[]});r.n++;r.last=m;r.list.push(m)})});S.rooms=R}
function roomMeta(id){
 if(id==='all')return{t:'전체방',s:'직원끼리 주고받은 모든 말이에요',a:'<span class="av" style="width:40px;height:40px;background:#4338CA">'+svg('people',25,'#fff')+'</span>'};
 if(id==='ceo-all')return{t:'대표 말씀',s:'대표가 모든 직원에게 한 말을 시간 순서로 모았어요',a:av('ceo',40)};
 if(id.slice(0,3)==='dm:'){var k=id.slice(3);return{t:nm(k),s:'대표와 둘이 나눈 말이에요',a:av(k,40),tag:'대표 개인톡'}}
 var ab=id.slice(2).split('|');return{t:nm(ab[0])+', '+nm(ab[1]),s:'둘이 주고받은 말이에요',a:'<span class="av2">'+av(ab[0],30)+av(ab[1],30)+'</span>'};
}
function roomBtn(id){var r=S.rooms[id],me=roomMeta(id),u=S.unread[id]||0;var pv=r&&r.last?esc(nm(r.last.f))+': '+esc(cut(r.last.x,46)):'아직 말이 없어요';
 return '<button class="room'+(S.room===id&&S.view==='chat'?' on':'')+'" data-act="room" data-id="'+esc(id)+'">'+me.a+'<span class="rbd"><span class="rt">'+esc(me.t)+(me.tag?'<em>'+esc(me.tag)+'</em>':'')+'</span><span class="rp">'+pv+'</span></span><span class="rr"><span>'+(r&&r.last?shortT(r.last.t):'')+'</span>'+(u?'<span class="bd">'+u+'</span>':'')+'</span></button>'}
function roomListHtml(){var ws=words(S.roomq),ids=Object.keys(S.rooms);
 function ok(id){return !ws.length||has(roomMeta(id).t+' '+(roomMeta(id).tag||''),ws)}
 function byLast(a,b){return S.rooms[b].last.t-S.rooms[a].last.t}
 var dm=ids.filter(function(i){return i.slice(0,3)==='dm:'&&ok(i)}).sort(byLast),pr=ids.filter(function(i){return i.slice(0,2)==='p:'&&ok(i)}).sort(byLast);
 var h='';var top=['all','ceo-all'].filter(ok);
 if(top.length)h+='<div class="rsec">모아 보기</div>'+top.map(roomBtn).join('');
 if(dm.length)h+='<div class="rsec">대표 개인톡 '+dm.length+'</div>'+dm.map(roomBtn).join('');
 if(pr.length)h+='<div class="rsec">직원끼리 나눈 방 '+pr.length+'</div>'+pr.map(roomBtn).join('');
 return h||empty('맞는 방이 없어요.')}
function isLong(x){return x.length>700||(x.match(/\n/g)||[]).length>16}
function cutLong(x){var lines=x.split('\n');if(lines.length>12)x=lines.slice(0,12).join('\n');return x.length>520?x.slice(0,520)+'…':x+'…'}
function txt(s){return esc(s).replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/`([^`\n]+)`/g,'<code>$1</code>')}
function msgHtml(m,room,ws){var showTo=room==='all'||room==='ceo-all'||room==='find';var long=isLong(m.x),open=S.open[m.id]||(ws&&ws.length);var body=long&&!open?cutLong(m.x):m.x;
 var chips=(m.led||[]).map(function(n){return '<a href="#" class="chip led" data-act="card" data-no="'+esc(n)+'">지시사항 '+esc(n)+'번</a>'}).join('');
 return '<div class="msg'+(m.f==='ceo'?' me':'')+'" id="m-'+esc(m.id)+'">'+av(m.f,36)+'<div class="mb"><div class="mh"><b>'+esc(nm(m.f))+'</b>'+(showTo?'<span class="to">→ '+esc(nm(m.o))+'</span>':'')+'<span class="tm">'+tm(m.t)+'</span>'+(S.fresh[m.id]?'<span class="new">새 글</span>':'')+chips+'</div><div class="mx">'+(ws&&ws.length?escMark(body,ws):txt(body))+'</div>'+(long&&!(ws&&ws.length)?'<button class="link" data-act="toggle" data-id="'+esc(m.id)+'">'+(open?'접기':'더 보기')+'</button>':'')+'</div></div>'}
function roomList(id){var r=S.rooms[id],list=r?r.list:[];if(id==='ceo-all'&&S.ceoTo)list=list.filter(function(m){return m.o===S.ceoTo});return list}
function streamHtml(id){var list=roomList(id),ws=words(S.inq);if(ws.length)list=list.filter(function(m){return has(m.x,ws)});
 if(!list.length)return empty(ws.length?'찾는 말이 이 방에 없어요.':'아직 주고받은 말이 없어요.');
 var win=S.win[id]||120,from=Math.max(0,list.length-win),h='',last=0;
 if(from>0)h+='<button class="more" data-act="older">이전 대화 '+from+'개 더 보기</button>';
 for(var i=from;i<list.length;i++){var m=list[i],d=dkey(m.t);if(d!==last){h+='<div class="day">'+dlabel(m.t)+'</div>';last=d}h+=msgHtml(m,id,ws)}
 return h}
function streamWrap(id,solo){var me=roomMeta(id),r=S.rooms[id],extra='';
 if(id==='ceo-all'){var seen={},ks=[];(r?r.list:[]).forEach(function(m){if(!seen[m.o]){seen[m.o]=1;ks.push(m.o)}});extra='<select data-ch="ceoTo" aria-label="들은 직원 고르기">'+opt('','모든 직원',S.ceoTo)+ks.map(function(k){return opt(k,nm(k)+'에게 한 말',S.ceoTo)}).join('')+'</select>'}
 return '<div class="shead">'+(solo?'':'<button class="back" data-act="back" aria-label="목록으로">'+svg('back',20)+'</button>')+me.a+'<div class="st"><b>'+esc(me.t)+'</b><span>'+esc(me.s)+' · '+roomList(id).length+'개</span></div><div class="sr">'+extra+'<input class="fin" data-in="inq" placeholder="이 방에서 찾기" value="'+esc(S.inq)+'"></div></div><div id="stream" class="scroll stream" data-keep="stream">'+streamHtml(id)+'</div><div class="sfoot">읽기만 할 수 있어요. 여기서 말을 보낼 수는 없어요.</div>'}
function chatHtml(){return '<div class="two '+(S.pane==='main'?'show-main':'show-side')+'"><aside class="side"><div class="sidehead"><input class="fin" data-in="roomq" placeholder="방 이름으로 찾기" value="'+esc(S.roomq)+'"></div><div id="roomlist" class="scroll" data-keep="rooms">'+roomListHtml()+'</div></aside><section class="main">'+streamWrap(S.room)+'</section></div>'}
function ceoHtml(){return '<div class="two show-main"><section class="main">'+streamWrap('ceo-all',true)+'</section></div>'}

/* ── 보드 ── */
function prioChip(p){return p?'<span class="chip '+p.toLowerCase()+'">'+esc(p)+'</span>':''}
function plain(s){return String(s||'').replace(/\*\*/g,'').replace(/`/g,'')}
function cardOk(c){if(S.fOwner&&c.owners.indexOf(S.fOwner)<0)return false;if(S.fPrio){if(S.fPrio==='none'?!!c.prio:c.prio!==S.fPrio)return false}return true}
function cardHtml(c){return '<button class="card" data-act="card" data-no="'+esc(c.no)+'"><div class="ch"><span class="no">'+esc(c.no)+'번</span>'+prioChip(c.prio)+(c.owners.length?avs(c.owners,22):'')+'</div><div class="cq">'+esc(cut(plain(c.quote),60))+'</div>'+(c.owners.length?'':'<div class="ot">담당 '+esc(cut(c.owner,24)||'안 적힘')+'</div>')+'<div class="cs">'+esc(cut(plain(c.status),44))+'</div></button>'}
function boardTabs(){var b=S.d.board,own={},order=[];b.cards.forEach(function(c){c.owners.forEach(function(k){if(!own[k]){own[k]=1;order.push(k)}})});
 var f='';if(S.btab==='ledger'){f='<div class="fl">담당 <select data-ch="fOwner">'+opt('','전체',S.fOwner)+order.map(function(k){return opt(k,k==='all'?'모두에게 준 지시':nm(k),S.fOwner)}).join('')+'</select> 우선순위 <select data-ch="fPrio">'+opt('','전체',S.fPrio)+['P0','P1','P2','P3'].map(function(p){return opt(p,p,S.fPrio)}).join('')+opt('none','현황판에 없음',S.fPrio)+'</select></div>'}
 return '<div class="tabs"><button class="tab'+(S.btab==='ledger'?' on':'')+'" data-act="btab" data-id="ledger">대표 지시사항 '+b.cards.length+'</button><button class="tab'+(S.btab==='backlog'?' on':'')+'" data-act="btab" data-id="backlog">우선순위 목록 '+b.backlog.length+'</button><span class="sp"></span>'+f+'</div>'}
function ledgerHtml(){var b=S.d.board,h='';
 if(b.missing.length)h+='<div class="note">'+esc(b.missing.join(', '))+' 파일을 찾지 못했어요. 파일이 생기면 여기에 보여요.</div>';
 if(b.waiting.length)h+='<details class="note"'+det('wait')+'><summary>대표 답을 기다리는 것 '+b.waiting.length+'건</summary><ul>'+b.waiting.map(function(w){return '<li>'+inline(w,'대표보고/대표_지시_장부.md')+'</li>'}).join('')+'</ul></details>';
 var cards=b.cards.filter(cardOk);
 h+='<div class="kan">'+b.cols.map(function(col,i){var cs=cards.filter(function(c){return c.col===col});return '<div class="kcol'+(i>3?' sub':'')+'"><div class="kh">'+esc(col)+' <span>'+cs.length+'</span></div><div class="kb">'+(cs.map(cardHtml).join('')||'<div class="ot" style="padding:6px">없어요</div>')+'</div></div>'}).join('')+'</div>';
 return h}
function refChips(refs){return refs.map(function(n){return '<a href="#" class="chip led" data-act="card" data-no="'+esc(n)+'">지시사항 '+esc(n)+'번</a>'}).join('')}
function backlogHtml(){var b=S.d.board,h='<div class="pad">';
 if(!b.backlog.length&&!b.tables.length)return empty('현황판에서 읽은 일이 아직 없어요.');
 b.tables.forEach(function(t){h+='<h2 class="sec">'+esc(t.title)+'</h2><div class="tw"><table><tr>'+t.head.map(function(c){return '<th>'+inline(c)+'</th>'}).join('')+'</tr>'+t.rows.map(function(r){return '<tr>'+r.map(function(c){return '<td>'+inline(c,'대표보고/프로젝트-현황판.md')+'</td>'}).join('')+'</tr>'}).join('')+'</table></div>'});
 ['P0','P1','P2','P3',''].forEach(function(p){var rows=b.backlog.filter(function(r){return r.prio===p});if(!rows.length)return;
  h+='<h2 class="sec">'+(p||'우선순위가 안 적힌 일')+'<small>'+rows.length+'건</small></h2><div class="bl">'+rows.map(function(r){return '<div class="blr"><div class="rk">'+prioChip(r.prio)+'<div class="ot">'+esc(r.rank)+'</div></div><div class="bt"><b>'+inline(r.title)+'</b>'+(r.status?'<div>상태: '+inline(r.status)+'</div>':'')+(r.done?'<div>끝난 기준: '+inline(r.done)+'</div>':'')+'</div><div class="br">'+(r.owners.length?avs(r.owners,22):'<span class="ot">'+esc(r.owner)+'</span>')+'<div class="refs">'+(r.refs.length?refChips(r.refs):(r.ref_text?'<span class="chip">'+esc(r.ref_text)+'</span>':''))+'</div></div></div>'}).join('')+'</div>'});
 return h+'</div>'}
function boardHtml(){return boardTabs()+(S.btab==='ledger'?ledgerHtml():backlogHtml())}
function cardModal(no){var b=S.d.board,c=null;b.cards.forEach(function(x){if(x.no===String(no))c=x});if(!c)return '<div class="mbox"><div class="mhd"><b>지시사항 '+esc(no)+'번</b><button class="cl" data-act="close" aria-label="닫기">×</button></div>대표 지시사항에서 이 번호를 찾지 못했어요.</div>';
 var rel=b.backlog.filter(function(r){return r.refs.indexOf(c.no)>=0});
 var said=(c.said||[]).map(function(id){return S.byId[id]}).filter(Boolean);
 var h='<div class="mbox"><div class="mhd"><b>지시사항 '+esc(c.no)+'번</b>'+prioChip(c.prio)+'<span class="chip">'+esc(c.col)+'</span><button class="cl" data-act="close" aria-label="닫기">×</button></div>';
 h+='<div class="fk">대표 원문</div><div class="fv q">'+inline(c.quote)+'</div>';
 h+='<div class="fk">담당</div><div class="fv">'+(c.owners.length?avs(c.owners,24)+' ':'')+esc(c.owner||'안 적힘')+'</div>';
 h+='<div class="fk">상태</div><div class="fv">'+inline(c.status||'안 적힘')+'</div>';
 if(c.note)h+='<div class="fk">근거·비고</div><div class="fv">'+inline(c.note,'대표보고/대표_지시_장부.md')+'</div>';
 if(rel.length)h+='<div class="fk">현황판에서 이 지시와 이어진 일</div>'+rel.map(function(r){return '<div class="fv">'+prioChip(r.prio)+' '+inline(r.title)+(r.status?' · '+inline(r.status):'')+'</div>'}).join('');
 if(said.length)h+='<div class="fk">대표가 실제로 한 말 '+said.length+'건</div>'+said.map(function(m){return '<button class="said" data-act="gomsg" data-id="'+esc(m.id)+'" data-room="ceo-all"><span class="tm">'+dt(m.t)+' · '+esc(nm(m.o))+'에게</span><br>'+esc(cut(m.x,150))+'</button>'}).join('');
 h+='<div class="fk">출처</div><div class="fv" style="font-size:12px;color:#6B7280">대표_지시_장부.md '+c.line+'번째 줄'+(c.sec?' · '+esc(c.sec):'')+'</div></div>';
 return h}

/* ── 글(마크다운) 그리기 ── */
function resolveDoc(u,cur){try{u=decodeURIComponent(u)}catch(e){}u=u.replace(/[#?].*$/,'').replace(/:\d+(-\d+)?$/,'');if(!/\.md$/i.test(u))return null;var rel;
 if(u.charAt(0)==='/'){var base=DOCS_ROOT.split('/'),up=u.split('/'),i=0;while(i<base.length&&i<up.length&&base[i]===up[i])i++;if(i<3)return null;rel=[];for(var j=i;j<base.length;j++)rel.push('..');rel=rel.concat(up.slice(i)).join('/')}
 else{var parts=(cur||'').split('/');parts.pop();u.split('/').forEach(function(seg){if(seg==='.'||seg==='')return;if(seg==='..'&&parts.length&&parts[parts.length-1]!=='..')parts.pop();else parts.push(seg)});rel=parts.join('/')}
 rel=rel.normalize('NFC');return S.docIdx[rel]?rel:null}
function mdLink(t,u,cur){var raw=u.replace(/&amp;/g,'&').replace(/&#39;/g,"'").replace(/&quot;/g,'"');if(/^https?:\/\//i.test(raw))return '<a href="'+u+'" target="_blank" rel="noopener noreferrer">'+t+'</a>';var p=resolveDoc(raw,cur);if(p)return '<a href="#" data-act="doc" data-p="'+esc(p)+'">'+t+'</a>';return '<span class="dead" title="'+u+'">'+t+'</span>'}
function inline(s,cur){var codes=[];s=String(s==null?'':s).replace(/`([^`]+)`/g,function(_,c){codes.push(c);return '\u0001'+(codes.length-1)+'\u0001'});s=esc(s);
 s=s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g,function(_,t,u){return mdLink(t,u,cur)});
 s=s.replace(/\*\*([^*]+)\*\*/g,'<b>$1</b>').replace(/~~([^~]+)~~/g,'<s>$1</s>');
 s=s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,'$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
 s=s.replace(/&lt;br\s*\/?&gt;/g,'<br>');
 return s.replace(/\u0001(\d+)\u0001/g,function(_,i){var c=codes[+i],p=resolveDoc(c,cur);return p?'<a href="#" data-act="doc" data-p="'+esc(p)+'"><code>'+esc(c)+'</code></a>':'<code>'+esc(c)+'</code>'})}
function cells(l){l=l.trim();if(l.charAt(0)==='|')l=l.slice(1);var out=[],cur='',tick=false;for(var i=0;i<l.length;i++){var ch=l.charAt(i);if(ch==='\\'&&l.charAt(i+1)==='|'){cur+='|';i++;continue}if(ch==='`')tick=!tick;if(ch==='|'&&!tick){out.push(cur.trim());cur='';continue}cur+=ch}if(cur.trim()!=='')out.push(cur.trim());return out}
var LIST=/^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
function mdRender(src,cur){var L=String(src||'').replace(/\r/g,'').split('\n'),out=[],para=[],i=0;
 function flush(){if(para.length){out.push('<p>'+para.map(function(x){return inline(x,cur)}).join('<br>')+'</p>');para=[]}}
 function item(t){return inline(t.replace(/^\[ \]\s+/,'☐ ').replace(/^\[[xX]\]\s+/,'☑ '),cur)}
 while(i<L.length){var l=L[i];
  if(/^\s*(```|~~~)/.test(l)){flush();var buf=[];i++;while(i<L.length&&!/^\s*(```|~~~)/.test(L[i])){buf.push(L[i]);i++}i++;out.push('<pre><code>'+esc(buf.join('\n'))+'</code></pre>');continue}
  var h=/^(#{1,6})\s+(.*)$/.exec(l);if(h){flush();var n=h[1].length;out.push('<h'+n+'>'+inline(h[2].replace(/\s+#+\s*$/,''),cur)+'</h'+n+'>');i++;continue}
  if(/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)){flush();out.push('<hr>');i++;continue}
  if(/^\s*\|/.test(l)&&i+1<L.length&&/^\s*\|?\s*:?-{2,}/.test(L[i+1])){flush();var head=cells(l),rows=[];i+=2;while(i<L.length&&/^\s*\|/.test(L[i])){rows.push(cells(L[i]));i++}
   out.push('<div class="tw"><table><tr>'+head.map(function(c){return '<th>'+inline(c,cur)+'</th>'}).join('')+'</tr>'+rows.map(function(r){return '<tr>'+r.map(function(c){return '<td>'+inline(c,cur)+'</td>'}).join('')+'</tr>'}).join('')+'</table></div>');continue}
  if(/^\s*>/.test(l)){flush();var q=[];while(i<L.length&&/^\s*>/.test(L[i])){q.push(L[i].replace(/^\s*>\s?/,''));i++}out.push('<blockquote>'+mdRender(q.join('\n'),cur)+'</blockquote>');continue}
  if(LIST.test(l)){flush();var st=[],html='';
   while(i<L.length){var m=LIST.exec(L[i]);
    if(!m){if(!L[i].trim()){if(i+1<L.length&&LIST.test(L[i+1])){i++;continue}break}if(/^\s{2,}\S/.test(L[i])&&st.length&&!/^\s*(```|~~~|\|)/.test(L[i])){html+='<br>'+inline(L[i].trim(),cur);i++;continue}break}
    var ind=m[1].replace(/\t/g,'  ').length,tag=/\d/.test(m[2])?'ol':'ul';
    while(st.length&&ind<st[st.length-1].ind){html+='</li></'+st.pop().tag+'>'}
    if(st.length&&ind===st[st.length-1].ind&&st[st.length-1].tag===tag){html+='</li><li>'}else{if(st.length&&ind===st[st.length-1].ind){html+='</li></'+st.pop().tag+'>'}html+='<'+tag+'><li>';st.push({ind:ind,tag:tag})}
    html+=item(m[3]);i++}
   while(st.length){html+='</li></'+st.pop().tag+'>'}
   out.push(html);continue}
  if(!l.trim()){flush();i++;continue}
  para.push(l.trim());i++}
 flush();return out.join('\n')}

/* ── 문서·회의록 ── */
function isMeet(d){return d.p.indexOf('회의/')===0}
function docsOf(kind){return S.d.docs.list.filter(function(d){return kind==='meet'?isMeet(d):!isMeet(d)})}
function docBtn(d,cur){return '<button class="tdoc'+(cur===d.p?' on':'')+'" data-act="doc" data-p="'+esc(d.p)+'" title="'+esc(d.p)+'"><span class="tn">'+esc(d.title)+'</span>'+(d.listed?'':'<span class="x">목록에 없음</span>')+'</button>'}
function treeHtml(){var D=S.d.docs,ws=words(S.docq),list=docsOf('docs').filter(function(d){if(S.docf==='in'&&!d.listed)return false;if(S.docf==='out'&&d.listed)return false;return !ws.length||has(d.p+' '+d.title,ws)});
 var h='';
 if(!D.readme)h+='<div class="tflag">문서 목록(README.md)을 찾지 못했어요. 폴더에 있는 글만 보여 드려요.</div>';
 if(D.missing.length)h+='<details class="tflag"'+det('miss')+'><summary>목록에는 있는데 파일이 없어요 '+D.missing.length+'건</summary><ul>'+D.missing.map(function(m){return '<li>'+esc(m.name)+' <span class="ot">'+esc(m.where)+' · '+esc(m.why)+'</span></li>'}).join('')+'</ul></details>';
 if(D.others.length)h+='<details class="tflag g"'+det('oth')+'><summary>목록에 있는 폴더·글이 아닌 자료 '+D.others.length+'건</summary><ul>'+D.others.map(function(o){return '<li>'+esc(o.name)+' <span class="ot">'+esc(o.where)+' · '+esc(o.kind)+(o.files.length?' · 안에 '+(o.files.length+o.more)+'개':'')+'</span></li>'}).join('')+'</ul></details>';
 if(!list.length)return h+empty('맞는 문서가 없어요.');
 if(ws.length||S.docf!=='all'){return h+'<div class="tree">'+list.map(function(d){return docBtn(d,S.doc)}).join('')+'</div>'}
 var root={dirs:{},docs:[],n:0};
 list.forEach(function(d){var parts=d.p.split('/'),node=root,path='';for(var i=0;i<parts.length-1;i++){var seg=parts[i]==='..'?'팀 문서 폴더 밖':parts[i];path+=seg+'/';node=node.dirs[seg]||(node.dirs[seg]={dirs:{},docs:[],n:0,path:path});node.n++}node.docs.push(d)});
 function walk(node){var s='';Object.keys(node.dirs).sort().forEach(function(k){var c=node.dirs[k],key='f:'+c.path;var openNow=S.det[key]!=null?S.det[key]:!!(S.doc&&S.doc.replace(/^\.\.\//,'팀 문서 폴더 밖/').indexOf(c.path)===0);s+='<details data-det="'+esc(key)+'"'+(openNow?' open':'')+'><summary>'+esc(k)+'<span>'+c.n+'</span></summary>'+walk(c)+'</details>'});
  node.docs.sort(function(a,b){return a.title<b.title?-1:1}).forEach(function(d){s+=docBtn(d,S.doc)});return s}
 return h+'<div class="tree">'+walk(root)+'</div>'}
function meetListHtml(){var list=docsOf('meet').sort(function(a,b){return b.mt-a.mt});if(!list.length)return empty('아직 회의록이 없어요. 회의 폴더에 글이 생기면 여기에 보여요.');
 return '<div class="tree">'+list.map(function(d){return '<button class="room'+(S.meet===d.p?' on':'')+'" data-act="doc" data-p="'+esc(d.p)+'"><span class="av" style="width:36px;height:36px;background:#0F766E">'+svg('meet',22,'#fff')+'</span><span class="rbd"><span class="rt">'+esc(d.title)+'</span><span class="rp">'+esc(cut(d.props['결론']||d.p,60))+'</span></span><span class="rr"><span>'+mdd(d.mt)+'</span></span></button>'}).join('')+'</div>'}
var PROPS=['결론','대표가 정할 것','상태','책임자·확인일','출처 확인'];
function docPage(p){var d=S.docIdx[p];if(!d)return empty('왼쪽에서 문서를 골라 주세요.');var b=S.bodies[p];
 var h='<div class="page"><button class="back" data-act="back" aria-label="목록으로" style="margin-bottom:6px">'+svg('back',20)+'</button><h1 class="pt">'+esc(d.title)+'</h1><div class="pmeta"><span>마지막으로 고친 때 '+dt(d.mt)+'</span><span>·</span><span>'+esc(d.p)+'</span>'+(d.listed?'<span class="chip run">문서 목록에 있어요</span>'+(d.listed.owner?'<span class="chip">책임자 '+esc(d.listed.owner)+'</span>':'')+(d.listed.status?'<span class="chip">'+esc(d.listed.status)+'</span>':''):'<span class="chip warn">문서 목록에 없는 파일이에요</span>')+'</div>';
 var any=PROPS.some(function(k){return d.props[k]});
 if(any)h+='<div class="props">'+PROPS.map(function(k){return '<div class="pr"><div class="pk">'+esc(k)+'</div><div class="pv'+(d.props[k]?'':' none')+'">'+(d.props[k]?inline(d.props[k],p).replace(/\n/g,'<br>'):'안 적혀 있어요')+'</div></div>'}).join('')+'</div>';
 else h+='<div class="props"><div class="pr"><div class="pv none">맨 위 다섯 줄(결론·대표가 정할 것·상태·책임자·출처 확인)이 없는 문서예요.</div></div></div>';
 if(!b)return h+'<div class="empty">'+(S.snap?'이 저장본에는 이 글의 본문이 들어 있지 않아요.':'글을 읽는 중이에요.')+'</div></div>';
 if(b.err)return h+'<div class="empty">'+esc(b.err)+'</div></div>';
 var lines=b.body.split('\n'),skip={};(d.skip||[]).forEach(function(i){skip[i]=1});var first=true;
 var body=lines.filter(function(l,i){if(skip[i])return false;if(first&&/^#\s+/.test(l)&&i<40){first=false;return false}return true}).join('\n');
 return h+'<div class="mdb">'+mdRender(body,p)+'</div></div>'}
function docsHtml(){var all=docsOf('docs'),nin=all.filter(function(d){return d.listed}).length;
 return '<div class="two '+(S.pane==='main'?'show-main':'show-side')+'"><aside class="side"><div class="sidehead"><input class="fin" data-in="docq" placeholder="문서 이름으로 찾기" value="'+esc(S.docq)+'"><div class="seg"><button data-act="docf" data-id="all" class="'+(S.docf==='all'?'on':'')+'">전체 '+all.length+'</button><button data-act="docf" data-id="in" class="'+(S.docf==='in'?'on':'')+'">목록에 있음 '+nin+'</button><button data-act="docf" data-id="out" class="'+(S.docf==='out'?'on':'')+'">목록에 없음 '+(all.length-nin)+'</button></div></div><div id="tree" class="scroll" data-keep="tree">'+treeHtml()+'</div></aside><section class="main"><div class="scroll" id="docmain" data-keep="doc" style="flex:1;min-height:0">'+docPage(S.doc)+'</div></section></div>'}
function meetHtml(){return '<div class="two '+(S.pane==='main'?'show-main':'show-side')+'"><aside class="side"><div id="tree" class="scroll" data-keep="tree">'+meetListHtml()+'</div></aside><section class="main"><div class="scroll" id="docmain" data-keep="doc" style="flex:1;min-height:0">'+(S.meet?docPage(S.meet):empty('왼쪽에서 회의록을 골라 주세요.'))+'</div></section></div>'}

/* ── 부서 현황 ── */
function sessStats(){var st={},d0=new Date(S.d.now);d0.setHours(0,0,0,0);d0=d0.getTime();function g(k){return st[k]||(st[k]={sent:0,recv:0,lastSent:null,lastCeo:null})}
 S.msgs.forEach(function(m){var a=g(m.f),b=g(m.o);if(m.k!=='c'){a.lastSent=m}else{b.lastCeo=m}if(m.t>=d0){a.sent++;b.recv++}});return st}
function mateHtml(a){return '<div class="mate"><span class="chip '+(a.run?'run':'rest')+'">'+(a.run?'일하는 중':'완료')+'</span><span class="md">'+esc(a.d)+'<small>'+dt(a.t)+' 시작 · 마지막 움직임 '+ago(a.last)+'</small></span></div>'}
function sessCard(s,st){var x=st[s.key]||{sent:0,recv:0},now=S.d.now,p=P(s.key);var state,cls;
 if(!s.files.length){state='기록이 없어요';cls='off'}else if(now-s.last<=S.d.busy_sec*1000){state='일하는 중';cls='run'}else if(!s.alive){state='꺼져 있어요';cls='off'}else{state='쉬는 중';cls='rest'}
 var run=s.team.filter(function(a){return a.run}),done=s.team.filter(function(a){return !a.run});
 var h='<div class="sc"><div class="sh">'+av(s.key,44)+'<div class="sn"><b>'+esc(p.n)+'</b><span>'+esc(s.title&&s.title!==p.n?s.title:(s.files.length?'기록 '+s.files.length+'개':''))+'</span></div><span class="chip '+cls+'">'+state+'</span></div>';
 h+='<div class="row"><span class="k">마지막 활동</span><span class="v">'+(s.last?ago(s.last)+' <span class="tm">'+dt(s.last)+'</span>':'기록 없음')+'</span></div>';
 h+='<div class="row"><span class="k">오늘 주고받음</span><span class="v">보낸 말 '+x.sent+'개 · 받은 말 '+x.recv+'개</span></div>';
 h+='<div class="row"><span class="k">최근에 한 말</span><span class="v">'+(x.lastSent?'<button data-act="gomsg" data-id="'+esc(x.lastSent.id)+'" data-room="'+esc(roomIdsOf(x.lastSent).pop())+'">'+esc(nm(x.lastSent.o))+'에게: '+esc(cut(x.lastSent.x,90))+' <span class="tm">'+dt(x.lastSent.t)+'</span></button>':'아직 없어요')+'</span></div>';
 h+='<div class="row"><span class="k">대표의 마지막 말</span><span class="v">'+(x.lastCeo?'<button data-act="gomsg" data-id="'+esc(x.lastCeo.id)+'" data-room="dm:'+esc(s.key)+'">'+esc(cut(x.lastCeo.x,90))+' <span class="tm">'+dt(x.lastCeo.t)+'</span></button>':'아직 없어요')+'</span></div>';
 if(s.team.length){h+='<div class="mates"><div class="mt">팀원 '+run.length+'명 일하는 중'+(done.length?' · 오늘 끝난 팀원 '+done.length+'명':'')+'</div>'+run.map(mateHtml).join('');
  if(done.length)h+='<details class="fold"'+det('t:'+s.key)+'><summary>오늘 끝난 팀원 '+done.length+'명 보기</summary>'+done.map(mateHtml).join('')+'</details>';h+='</div>'}
 return h+'</div>'}
function jobHtml(j){var cls=j.state==='일하는 중'?'run':(j.state==='실패'||j.state==='멈춤'?'bad':'rest');
 return '<div class="job"><div class="jh"><span class="chip '+cls+'">'+esc(j.state)+'</span><span class="tm">'+dt(j.t)+' 시작'+(j.end?' · '+tm(j.end)+' 끝':'')+(j.n>1?' · 프로세스 '+j.n+'개':'')+'</span></div>'+(j.d?'<div class="jd">'+esc(j.d)+'</div>':'')+'<div class="jq">'+esc(j.q)+'</div>'+(j.dir?'<div class="jp">작업 폴더 '+esc(j.dir)+'</div>':'')+(j.out?'<div class="jp">결과 파일 '+esc(j.out)+'</div>':'')+'</div>'}
function groupJobs(jobs){var by={},order=[];jobs.forEach(function(j){if(!by[j.hirer]){by[j.hirer]=[];order.push(j.hirer)}by[j.hirer].push(j)});return order.map(function(k){return '<div class="hire">'+av(k,22)+'맡긴 곳 '+esc(nm(k))+' · '+by[k].length+'건</div>'+by[k].map(jobHtml).join('')}).join('')}
function vendorCard(v){var p=P(v.key),run=v.jobs.filter(function(j){return j.state==='일하는 중'}),done=v.jobs.filter(function(j){return j.state!=='일하는 중'});
 var h='<div class="sc"><div class="sh">'+av(v.key,44)+'<div class="sn"><b>'+esc(p.n)+'</b><span>'+esc(vendorHow(v.key))+'</span></div><span class="chip '+(run.length?'run':'rest')+'">'+(run.length?'지금 '+run.length+'건 하는 중':'지금 하는 일 없음')+'</span></div>';
 h+=run.length?groupJobs(run):'<div class="ot">지금 돌고 있는 일이 없어요.</div>';
 if(done.length)h+='<details class="fold"'+det('v:'+v.key)+'><summary>오늘 끝난 일 '+done.length+'건 보기</summary>'+groupJobs(done)+'</details>';
 if(v.older)h+='<div class="ot" style="margin-top:6px">어제까지 맡긴 일 '+v.older+'건은 접어 뒀어요.</div>';
 return h+'</div>'}
function vendorHow(k){var vs=cfgv('vendors',[]);for(var i=0;i<vs.length;i++)if(vs[i].key===k)return vs[i].how||'';return ''}
function sessionsHtml(){var d=S.d,st=sessStats(),now=d.now;var work=d.sessions.filter(function(s){return s.files.length&&now-s.last<=d.busy_sec*1000}).length,mates=0,vrun=0;
 d.sessions.forEach(function(s){mates+=s.team.filter(function(a){return a.run}).length});d.vendors.forEach(function(v){vrun+=v.jobs.filter(function(j){return j.state==='일하는 중'}).length});
 var h='<div class="pad"><div class="sum"><div class="box"><b>'+work+' / '+d.sessions.length+'</b><span>일하는 중인 부서</span></div><div class="box"><b>'+mates+'명</b><span>일하는 중인 팀원</span></div><div class="box"><b>'+vrun+'건</b><span>외주가 하는 중인 일</span></div><div class="box"><b>'+S.msgs.length+'개</b><span>읽은 말(전체 기간)</span></div></div>';
 h+='<h2 class="sec">부서<small>기록이 최근 '+Math.round(d.busy_sec/60)+'분 안에 바뀌면 일하는 중으로 봐요</small></h2><div class="grid">'+d.sessions.slice().sort(function(a,b){return b.last-a.last}).map(function(s){return sessCard(s,st)}).join('')+'</div>';
 h+='<h2 class="sec">외주(파견)<small>'+esc(d.vendors.map(function(v){return P(v.key).n}).join('·')||'외주')+'가 지금 무슨 일을 하는지 보여 줘요</small></h2><div class="grid">'+d.vendors.map(vendorCard).join('')+'</div>';
 if(d.unmatched.length)h+='<h2 class="sec">이름을 못 붙인 기록<small>'+d.unmatched.length+'개</small></h2><div class="bl">'+d.unmatched.map(function(u){return '<div class="blr"><div class="bt"><b>'+esc(u.file)+'</b><div>'+(u.titles.length?'제목: '+esc(u.titles.join(' → ')):'부서 이름이 없어요')+' · 마지막으로 바뀐 때 '+dt(u.mt)+' · 읽은 말 '+u.msgs+'개</div></div></div>'}).join('')+'</div>';
 return h+'</div>'}

/* ── 찾기 ── */
function localFind(q){var ws=words(q),out=[],d=S.d;if(!ws.length)return out;function snip(t){t=String(t).replace(/\s+/g,' ');if(t.length<=300)return t;var low=t.toLowerCase(),pos=t.length;ws.forEach(function(w){var i=low.indexOf(w);if(i>=0&&i<pos)pos=i});if(pos===t.length)pos=0;var a=Math.max(0,pos-70);return(a?'…':'')+t.slice(a,a+260)+(a+260<t.length?'…':'')}
 var ceo=S.msgs.filter(function(m){return m.k==='c'&&has(m.x,ws)});
 out.push({src:'대표말',total:ceo.length,hits:ceo.slice(-30).reverse().map(function(m){return{t:m.t,who:'대표 → '+nm(m.o),ref:(m.led&&m.led.length)?'지시사항 '+m.led.join('·'):'',text:snip(m.x),nav:{msg:m.id,room:'ceo-all'}}})});
 var cs=d.board.cards.filter(function(c){return has([c.no,c.quote,c.owner,c.status,c.note].join(' '),ws)});
 out.push({src:'장부',total:cs.length,hits:cs.slice(-30).reverse().map(function(c){return{t:null,who:'담당 '+(c.owner||'없음'),ref:'지시사항 '+c.no+'번 · '+c.status,text:snip(c.quote+(c.note?' ┃ '+c.note:'')),nav:{card:c.no}}})});
 var bl=d.board.backlog.filter(function(b){return has([b.rank,b.title,b.owner,b.status,b.done].join(' '),ws)});
 if(bl.length)out.push({src:'현황판',total:bl.length,hits:bl.slice(0,30).map(function(b){return{t:null,who:'담당 '+(b.owner||'없음'),ref:'현황판 '+(b.rank||b.prio),text:snip(b.title+' ┃ '+b.status),nav:{backlog:b.rank}}})});
 var ms=S.msgs.filter(function(m){return m.k!=='c'&&has(m.x,ws)});
 out.push({src:'메신저',total:ms.length,hits:ms.slice(-30).reverse().map(function(m){return{t:m.t,who:nm(m.f)+' → '+nm(m.o),ref:m.k==='a'?'대표 개인톡':'둘이 나눈 방',text:snip(m.x),nav:{msg:m.id,room:roomIdsOf(m).pop()}}})});
 ['문서','회의'].forEach(function(label){var hits=[];d.docs.list.slice().sort(function(a,b){return b.mt-a.mt}).forEach(function(doc){if(isMeet(doc)!==(label==='회의'))return;var body=(d.bodies&&d.bodies[doc.p])||'';if(!has(doc.p+' '+doc.title+' '+body,ws))return;var best='';body.split('\n').some(function(l,i){if(ws.some(function(w){return l.toLowerCase().indexOf(w)>=0})){best=(i+1)+'줄 '+l.trim();return true}return false});hits.push({t:doc.mt,who:'책임자 '+(cut(doc.props['책임자·확인일'],30)||(doc.listed&&doc.listed.owner)||'안 적힘'),ref:doc.p,text:snip(best||doc.title),nav:{doc:doc.p}})});out.push({src:label,total:hits.length,hits:hits.slice(0,30)})});
 var jobs=[];d.vendors.forEach(function(v){v.jobs.forEach(function(j){if(has([nm(v.key),j.d,j.q,j.dir,j.out].join(' '),ws))jobs.push({t:j.t,who:nm(v.key)+' ← '+nm(j.hirer),ref:j.state,text:snip((j.d?j.d+' ┃ ':'')+j.q),nav:{view:'sessions'}})})});
 d.sessions.forEach(function(s){s.team.forEach(function(a){if(has(a.d+' 팀원',ws))jobs.push({t:a.t,who:nm(s.key)+'의 팀원',ref:a.run?'일하는 중':'완료',text:a.d,nav:{view:'sessions'}})})});
 jobs.sort(function(a,b){return b.t-a.t});out.push({src:'일감',total:jobs.length,hits:jobs.slice(0,30)});
 return out}
var SRC_LABEL={'대표말':'대표 말씀','장부':'대표 지시사항','현황판':'현황판','메신저':'메신저','문서':'문서','회의':'회의록','일감':'팀원·외주가 맡은 일'};
function findHtml(){var f=S.find,ws=words(S.q);if(!ws.length)return empty('위 칸에 찾을 말을 적어 주세요. 낱말을 여러 개 적으면 모두 들어 있는 것만 찾아요.');if(!f)return empty('찾는 중이에요.');if(f.err)return empty(f.err);
 var total=0;f.groups.forEach(function(g){total+=g.total});if(!total)return empty('"'+S.q+'"(으)로 찾은 것이 없어요.');
 var h='<div class="pad" style="max-width:980px">';
 f.groups.forEach(function(g){if(!g.total)return;h+='<h2 class="sec">'+esc(SRC_LABEL[g.src]||g.src)+'<small>'+g.total+'건'+(g.total>g.hits.length?' 중 최근 '+g.hits.length+'건':'')+'</small></h2>'+g.hits.map(function(x){return '<button class="hit" data-act="nav" data-nav="'+esc(JSON.stringify(x.nav))+'"><div class="hh">'+(x.t?'<span>'+dt(x.t)+'</span>':'')+'<b>'+esc(x.who)+'</b>'+(x.ref?'<span>'+esc(x.ref)+'</span>':'')+'</div><div class="hx">'+escMark(x.text,ws)+'</div></button>'}).join('')});
 return h+'</div>'}

/* ── 조직도 ── */
function sessOf(k){var s=null;S.d.sessions.forEach(function(x){if(x.key===k)s=x});return s}
function isBusy(s){return !!(s&&s.files.length&&S.d.now-s.last<=S.d.busy_sec*1000)}
function liveDot(k){var s=sessOf(k),v=null;S.d.vendors.forEach(function(x){if(x.key===k)v=x});
 if(v){return v.jobs.some(function(j){return j.state==='일하는 중'})?'<i class="live busy" title="지금 일하는 중이에요"></i>':''}
 if(!s||!(s.alive||isBusy(s)))return '';return '<i class="live'+(isBusy(s)?' busy':'')+'" title="'+(isBusy(s)?'지금 일하는 중이에요':'켜져 있어요')+'"></i>'}
function ogNode(n,head){var p=P(n.key),s=sessOf(n.key),mates=s?s.team.filter(function(a){return a.run}).length:0;
 return '<div class="og-node'+(head?' head':'')+(n.plan?' plan':'')+'" style="--c:'+esc(p.c)+'"><span class="og-av">'+av(n.key,head?44:36)+liveDot(n.key)+'</span><div class="nb"><b>'+esc(n.name)+(n.plan?'<span class="chip warn">'+esc(n.plan)+'</span>':'')+'</b>'+(n.note?'<span>'+esc(n.note)+'</span>':'')+(mates?'<em class="og-mates">팀원 '+mates+'명 일하는 중</em>':'')+'</div></div>'}
function ogKids(n){var h='';if(n.duty_list.length)h+='<div class="og-duty">'+svg('clipboard',13)+'<span>직접 맡아요: '+esc(n.duty_list.join(' · '))+'</span></div>';
 if(n.kids.length)h+='<div class="og-kids">'+n.kids.map(function(k){return ogNode(k,false)+((k.kids.length||k.duty_list.length)?'<div>'+ogKids(k)+'</div>':'')}).join('')+'</div>';return h}
function orgHtml(){var o=S.d.org;if(!o)return empty('조직도 문서를 읽지 못했어요.');
 var all=[];(function walk(n){all.push(n);n.kids.forEach(walk)})(o.root);
 var seats=all.filter(function(n){return n.key!=='ceo'&&!/부$/.test(n.name)&&n.plan!=='예정'}),on=0,busy=0,mates=0,vend=0;
 seats.forEach(function(n){var s=sessOf(n.key);if(s&&s.alive)on++;if(isBusy(s))busy++});
 S.d.sessions.forEach(function(s){mates+=s.team.filter(function(a){return a.run}).length});
 o.extras.forEach(function(x){if(x.kind==='vendor')vend+=x.members.length});
 var h='<div class="pad"><div class="hero"><h1>AI 에이전트로 꾸린 회사예요</h1><p>대표 아래 본부·실·팀마다 AI 직원이 한 자리씩 맡아 일해요. 팀장은 일이 많으면 팀원에게 나눠 맡기고, 결과는 직접 확인해요.</p><div class="nums">'+
  [[seats.length+'자리','AI 팀장급 직원'],[on+'부서','지금 켜진 부서'],[busy+'부서','지금 일하는 부서'],[staffCount().now+'명','지금 일하는 직원'],[mates+'명','지금 일하는 팀원'],[vend+'곳','외주 협력사']].map(function(x){return '<div><b>'+x[0]+'</b><span>'+x[1]+'</span></div>'}).join('')+'</div></div>';
 h+='<div class="srcline">'+svg('doc',14)+'<span>정본</span><button class="link" data-act="doc" data-p="'+esc(o.src)+'">'+esc(o.src)+'</button>'+(o.status?'<span class="chip run">'+esc(o.status)+'</span>':'')+(o.mt?'<span>'+dt(o.mt)+' 고침</span>':'')+'<span>문서를 고치면 이 그림도 따라 바뀌어요.</span></div>';
 h+='<div class="legend"><span><i class="lg-dot"></i>부서가 켜져 있어요(퍼지면 지금 일하는 중)</span><span><i class="lg-dash"></i>예정이거나 소속이 정해지기 전이에요</span></div>';
 var lanes=o.root.kids;
 h+='<div class="og"><div class="og-top">'+ogNode(o.root,true)+'</div><div class="og-stem"></div><div class="og-lanes" style="--n:'+Math.max(1,lanes.length)+'">'+lanes.map(function(l){return '<div class="og-lane">'+ogNode(l,true)+ogKids(l)+'</div>'}).join('')+'</div>';
 var ext=o.extras.filter(function(x){return x.kind!=='note'});
 if(ext.length)h+='<div class="og-ext">'+ext.map(function(x){return '<div class="og-x"><div class="og-xl">'+esc(x.label)+(x.note?'<span>'+esc(x.note)+'</span>':'')+'</div><div class="og-xm">'+x.members.map(function(m){return ogNode({key:m.key,name:m.name,note:'',plan:'',kids:[],duty_list:[]},false)}).join('')+'</div></div>'}).join('')+'</div>';
 if(o.unlisted&&o.unlisted.length)h+='<div class="og-ext"><div class="og-x"><div class="og-xl">조직도 문서에 아직 없는 부서<span>문서에 자리를 적으면 위 그림으로 옮겨 가요</span></div><div class="og-xm" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr))">'+o.unlisted.map(function(u){return ogNode({key:u.key,name:u.name,note:u.note,plan:'',kids:[],duty_list:[]},false)}).join('')+'</div></div></div>';
 o.extras.filter(function(x){return x.kind==='note'}).forEach(function(x){h+='<div class="og-foot">'+svg('people',15)+'<span>'+esc(x.label)+' · '+esc(x.text)+'</span></div>'});
 return h+'</div></div>'}

/* ── 사내 규정 ── */
function layer(no,color,title,where,who,how,body){return '<section class="ly"><div class="ly-rail"><span class="ly-n" style="background:'+color+'">'+no+'</span></div><div class="ly-b"><div class="ly-h"><b>'+esc(title)+'</b><span class="ly-how" style="color:'+color+';background:'+color+'14;border-color:'+color+'55">'+esc(how)+'</span></div><div class="ly-m"><span><em>어디에 있나</em>'+where+'</span><span><em>누가 읽나</em>'+esc(who)+'</span><span><em>어떻게 지켜지나</em>'+esc(how)+'</span></div>'+body+'</div></section>'}
function rulesHtml(){var r=S.d.rules;if(!r)return empty('규칙 파일을 읽지 못했어요.');var c=r.counts;
 var h='<div class="pad" style="max-width:1300px"><div class="hero"><h1>사내 규정은 프롬프트와 하네스로 지켜져요</h1><p>회사 규칙이 어디에 적혀 있고, 누가 읽고, 어떻게 강제되는지 층별로 보여 줘요. 위층은 AI가 읽고 따르는 글이고, 아래로 갈수록 코드와 절차가 직접 지켜요.</p><div class="nums">'+
  [[c.rules+'개','규칙 파일'],[c.hooks+'개','자동 내부통제'],[c.teams+'부서','업무절차 문서'],[c.memory+'개','쌓인 업무 노트']].map(function(x){return '<div><b>'+x[0]+'</b><span>'+x[1]+'</span></div>'}).join('')+'</div>'+
  '<div class="flow"><span>대표 지시</span><i>→</i><span>규칙 파일(프롬프트)</span><i>→</i><span>내부통제가 자동으로 막음</span><i>→</i><span>업무 절차 문서</span><i>→</i><span>업무 노트로 다음 직원에게 전달</span></div></div>';
 var g=r.global;
 h+=layer(1,'#2563EB','회사 전체 규칙','<code>'+esc(g.path)+'</code> · '+g.lines+'줄','모든 직원이 일을 시작할 때마다 읽어요','프롬프트로 읽혀요',
  '<div class="rl-grid">'+g.secs.map(function(s){return '<div class="rl-c"><b>'+esc(s.t)+'</b><ul>'+s.items.map(function(i){return '<li>'+esc(i)+'</li>'}).join('')+'</ul><small>항목 '+s.n+'개</small></div>'}).join('')+'</div>');
 h+=layer(2,'#4F46E5','제품 저장소 규칙','<code>'+esc(REPO_NAME||'제품 저장소')+'/</code> CLAUDE.md · AGENTS.md · .claude/rules/ '+(r.repo.length-2)+'개','제품 코드를 만지는 직원이 읽어요. 경로가 정해진 규칙은 그 파일을 만질 때만 읽혀요','프롬프트로 읽혀요',
  '<div class="rl-files">'+r.repo.map(function(f){return '<div class="rl-f"><code>'+esc(f.name)+'</code><span title="'+esc(f.t)+'">'+esc(f.t)+'</span>'+(f.paths.length?'<em class="chip">'+esc(f.paths[0])+(f.paths.length>1?' 외 '+(f.paths.length-1)+'곳':'')+'</em>':'<em class="chip run">항상</em>')+'</div>'}).join('')+'</div>');
 h+=layer(3,'#DC2626','자동 강제(내부통제)','<code>'+esc(REPO_NAME||'제품 저장소')+'/.claude/hooks/</code> · settings.json 에 연결','사람이 아니라 Claude Code가 도구를 쓸 때마다 실행해요','내부통제가 막아요',
  '<div class="rl-grid">'+r.hooks.map(function(k){return '<div class="rl-c"><div class="rl-hh">'+svg('bolt',16,'#DC2626')+'<code>'+esc(k.name)+'</code><span class="chip '+(k.mode==='막아요'?'bad':(k.mode==='알려 줘요'?'gl':'warn'))+'">'+esc(k.mode)+'</span></div><p>'+esc(k.d)+'</p><div class="rl-on">'+(k.on.length?k.on.map(function(w){return '<span class="chip">'+esc(w.evk)+' · '+esc(w.on.split('|').join(', '))+'</span>'}).join(''):'<span class="chip off">연결 안 됨</span>')+'</div></div>'}).join('')+'</div>');
 var wf=r.workflow;
 h+=layer(4,'#D97706','업무 절차','<code>'+esc(DOCS_NAME)+'/'+esc(wf.path)+'</code> · 팀별 '+esc(cfgv('docs.team_procedure','업무절차.md')),'일을 넘기거나 받는 직원이 그때 펼쳐 봐요','문서 절차로 지켜요',
  '<div class="rl-steps">'+wf.secs.map(function(s){return '<span class="chip">'+esc(s.t)+'</span>'+(s.sub.length?'<small>'+esc(s.sub.join(' · '))+'</small>':'')}).join('')+'</div>'+
  (r.teams.length?'<div class="rl-grid">'+r.teams.map(function(t){return '<div class="rl-c"><b>'+esc(t.team)+'</b><small style="margin-top:0">'+esc(t.t||t.path)+'</small></div>'}).join('')+'</div>':''));
 var m=r.memory,top=m.list.slice(0,12),rest=m.list.slice(12),mi=function(x){return '<div><b>'+esc(x.t)+'</b>'+esc(x.d)+'</div>'};
 h+=layer(5,'#7C3AED','업무 노트','<code>'+esc(m.path)+'</code> · '+m.lines+'줄','다음 직원이 일을 시작할 때 목록을 읽고, 필요한 업무 노트를 펼쳐 봐요','업무 노트로 떠올려요',
  '<div class="rl-mem">'+top.map(mi).join('')+'</div>'+(rest.length?'<details class="fold"'+det('mem')+'><summary>업무 노트 '+rest.length+'개 더 보기</summary><div class="rl-mem" style="margin-top:8px">'+rest.map(mi).join('')+'</div></details>':''));
 return h+'</div>'}

/* ── 사내 라이브러리 ── */
function whereChip(w){var cls=/^저장소/.test(w)?'rp':(/^플러그인/.test(w)?'pl':'gl');return '<span class="chip '+cls+'">'+esc(w)+'</span>'}
function lbCard(icon,color,x){var ws=x.where?[].concat(x.where):[];return '<div class="lb-c"><span class="lb-i" style="background:'+color+'14">'+svg(icon,19,color)+'</span><div class="lb-b"><b>'+esc(x.name)+'</b><div class="lb-w">'+ws.map(whereChip).join('')+(x.extra||'')+'</div><p>'+esc(x.d||'설명이 아직 없어요.')+'</p></div></div>'}
function libSec(icon,color,title,sub,body){return '<h2 class="sec lb-sec">'+svg(icon,18,color)+esc(title)+'<small>'+esc(sub)+'</small></h2>'+body}
function libHtml(){var L=S.d.lib;if(!L)return empty('라이브러리를 읽지 못했어요.');var c=L.counts;
 var h='<div class="pad" style="max-width:1300px"><div class="hero"><h1>사내 라이브러리</h1><p>AI 직원들이 꺼내 쓰는 업무 도구를 모았어요. 스킬은 일하는 방법, 명령은 단축 절차, 에이전트는 전문가, 플러그인은 묶음 도구, 연결은 바깥 서비스예요.</p><div class="nums">'+
  [[c.skills,'스킬'],[c.cmds,'슬래시 명령'],[c.agents,'전문 에이전트'],[c.plugins,'플러그인'],[c.conns,'외부 연결']].map(function(x){return '<div><b>'+x[0]+'</b><span>'+x[1]+'</span></div>'}).join('')+'</div></div>';
 h+=libSec('spark','#4F46E5','스킬',L.skills.length+'개 · 필요한 순간에만 펼쳐 읽는 일하는 방법이에요','<div class="lb-grid">'+L.skills.map(function(x){return lbCard('spark','#4F46E5',x)}).join('')+'</div>');
 h+=libSec('slash','#0284C7','슬래시 명령',L.cmds.length+'개 · /이름 으로 부르는 정해진 절차예요',L.cmds.length?'<div class="lb-grid">'+L.cmds.map(function(x){return lbCard('slash','#0284C7',x)}).join('')+'</div>':empty('아직 명령이 없어요.'));
 h+=libSec('robot','#059669','전문 에이전트',L.agents.length+'개 · 따로 불러 맡기는 전문가예요',L.agents.length?'<div class="lb-grid">'+L.agents.map(function(x){return lbCard('robot','#059669',x)}).join('')+'</div>':empty('아직 전문 에이전트가 없어요.'));
 h+=libSec('puzzle','#D97706','플러그인',L.plugins.length+'개 · 스킬·연결을 한 번에 들여오는 묶음이에요',L.plugins.length?'<div class="lb-grid">'+L.plugins.map(function(p){var has=[];if(p.has.skills)has.push('스킬 '+p.has.skills);if(p.has.cmds)has.push('명령 '+p.has.cmds);if(p.has.agents)has.push('에이전트 '+p.has.agents);if(p.has.mcp)has.push('연결 '+p.has.mcp);
  return lbCard('puzzle','#D97706',{name:p.name,d:p.d,where:['플러그인 · '+(p.market||'마켓 모름')],extra:'<span class="chip '+(p.on?'run':'off')+'">'+(p.on?'켜짐':'꺼짐')+'</span>'+(p.ver?'<span class="chip">v'+esc(p.ver)+'</span>':'')+(has.length?'<span class="chip">'+esc(has.join(' · '))+'</span>':'')})}).join('')+'</div>':empty('아직 플러그인이 없어요.'));
 h+=libSec('plug','#7C3AED','외부 연결(MCP)',L.conns.length+'개 · 이름만 보여 줘요','<div class="lb-conn">'+L.conns.map(function(x){return '<div>'+svg('plug',16,'#7C3AED')+'<b>'+esc(x.name)+'</b>'+x.where.map(whereChip).join('')+'</div>'}).join('')+'</div>');
 return h+'</div>'}

/* ── 화면 틀 ── */
var GW={};function gwReg(id,o){GW[id]=o;TITLE[id]=o.title;if(o.act)Object.keys(o.act).forEach(function(k){ACT[k]=o.act[k]})}
var MENU_ORDER=cfgv('menu.order',['office','approval','notice','chat','lounge','ceo','attend','org','archive','onboard','meet','board','sessions','rules','lib']);
function gwMenu(){var all={},out=[];VIEWS.forEach(function(v){all[v[0]]=v});Object.keys(GW).forEach(function(k){all[k]=[k,GW[k].menu||GW[k].title,GW[k].icon||'doc']});if(GW.archive)delete all.docs;MENU_ORDER.forEach(function(k){if(all[k]){out.push(all[k]);delete all[k]}});Object.keys(all).forEach(function(k){out.push(all[k])});VIEWS.length=0;out.forEach(function(v){VIEWS.push(v)})}
var VIEWS=[['office','사무실','building'],['chat','메신저','chat'],['ceo','대표 말씀','crown'],['board','보드','board'],['docs','문서','doc'],['meet','회의록','meet'],['sessions','부서 현황','people'],['org','조직도','org'],['rules','사내 규정','rules'],['lib','라이브러리','library']];
var TITLE={office:'사무실',chat:'메신저',ceo:'대표 말씀',board:'보드',docs:'문서',meet:'회의록',sessions:'부서 현황',org:'조직도',rules:'사내 규정',lib:'사내 라이브러리',find:'찾기 결과'};
(function(){var sc=cfgv('screens',{});VIEWS.forEach(function(v){if(sc[v[0]]&&v[0]!=='lib')v[1]=sc[v[0]]});Object.keys(TITLE).forEach(function(k){if(sc[k])TITLE[k]=sc[k]})})();
function railHtml(){var un=0;Object.keys(S.unread).forEach(function(k){if(k.slice(0,2)==='p:'||k.slice(0,3)==='dm:')un+=S.unread[k]});var cu=S.unread['ceo-all']||0;
 return '<div class="logo">'+esc(cfgv('company.name',''))+'<small>'+esc(cfgv('company.portal_name','사내포털'))+'</small></div>'+VIEWS.map(function(v){var b=v[0]==='chat'?un:(v[0]==='ceo'?cu:(GW[v[0]]&&GW[v[0]].badge?GW[v[0]].badge()||0:0));return '<button class="rb'+(S.view===v[0]?' on':'')+'" data-act="view" data-id="'+v[0]+'">'+svg(v[2],22,v[2]==='crown'?'#FBBF24':null)+'<span>'+v[1]+'</span>'+(b?'<span class="bd">'+(b>99?'99+':b)+'</span>':'')+'</button>'}).join('')+railFoot()}
function railFoot(){var a=cfgv('ceo.accounts',{})||{},cr=CFG.credit||'',acc=[a.instagram?'인스타 '+a.instagram:'',a.threads?'스레드 '+a.threads:''].filter(Boolean);if(!cr&&!acc.length)return '';return '<div class="foot">'+(cr?'<b>'+esc(cr)+'</b>':'')+acc.map(function(x){return '<div>'+esc(x)+'</div>'}).join('')+'</div>'}
function statHtml(){if(S.snap)return '<span class="dot snap"></span>저장본이에요 · '+dt(S.d.now)+' 기준';if(S.err)return '<span class="dot off"></span>서버가 꺼져 있어요. 마지막으로 읽은 내용이에요 <button data-act="reload">다시 읽기</button>';return '<span class="dot"></span>'+tm(S.readAt)+'에 읽었어요 · '+Math.round(POLL_MS/1000)+'초마다 새로 읽어요 <button data-act="reload">지금 읽기</button>'}
function viewHtml(){if(!S.d)return empty('읽는 중이에요.');switch(S.view){case'chat':return chatHtml();case'ceo':return ceoHtml();case'board':return boardHtml();case'docs':return docsHtml();case'meet':return meetHtml();case'sessions':return sessionsHtml();case'org':return orgHtml();case'rules':return rulesHtml();case'lib':return libHtml();case'office':return officeHtml();case'find':return findHtml()}return GW[S.view]?GW[S.view].html():''}
function apply(d){var first=!S.known,added=[],delta=(d.full||first)?0:(d.msgs||[]).length+(d.gone||[]).length;
 if(d.full||first){S.msgs=d.msgs||[]}else{var idx={};S.msgs.forEach(function(m,i){idx[m.id]=i});(d.msgs||[]).forEach(function(m){if(idx[m.id]!=null)S.msgs[idx[m.id]]=m;else S.msgs.push(m)});if(d.gone&&d.gone.length){var gone={};d.gone.forEach(function(i){gone[i]=1});S.msgs=S.msgs.filter(function(m){return !gone[m.id]})}S.msgs.sort(function(a,b){return a.t-b.t||(a.id<b.id?-1:1)})}
 var known=S.known||{};S.byId={};S.msgs.forEach(function(m){S.byId[m.id]=m;if(!first&&!known[m.id])added.push(m);known[m.id]=1});S.known=known;
 S.boot=d.boot;S.gen=d.gen;S.snap=!!d.snapshot;delete d.msgs;S.d=d;S.docIdx={};d.docs.list.forEach(function(x){S.docIdx[x.p]=x});
 if(d.bodies)Object.keys(d.bodies).forEach(function(p){S.bodies[p]={mt:S.docIdx[p]?S.docIdx[p].mt:0,body:d.bodies[p]}});
 Object.keys(S.bodies).forEach(function(p){var x=S.docIdx[p];if(!S.snap&&x&&S.bodies[p].mt!==x.mt)delete S.bodies[p]});
 buildRooms();
 added.forEach(function(m){if(m.k==='c'&&m.o)S.of.alert[m.o]=Date.now();S.fresh[m.id]=1;roomIdsOf(m).forEach(function(id){var looking=(S.view==='chat'&&S.room===id)||(S.view==='ceo'&&id==='ceo-all');if(!looking)S.unread[id]=(S.unread[id]||0)+1})});
 return added.length+delta}
/* ── 사무실 ── */
var OFW=760,OFH=500,OL='#4A3434',SKIN='#FFE0C2',CRM='#FFF6E6',WOOD='#C08A62',WOODD='#9A6A48';
/* 기본값이에요. 회사마다 다른 값은 아래 ofFromCfg 가 company.json(CFG)에서 덮어써요 */
var OF_CFG={
 co:'우리 회사',
 title:'AI 직원들이 일하는 사무실',
 rooms:{ceo:'',meet:'회의실',lounge:'휴게실',nap:'수면실',cafe:'카페',server:'서버실',small:'소회의실',vendor:'파견근무실',desk:'안내'},
 wall:{hun:'대표 훈화',board:'대표 지시',best:'우수사원',queue:'결재 기다리는 중',org:'조직도'},
 cafeBoard:['오늘의 커피','라떼'],
 tvSec:8,
 srvTv:[{y:'1950',k:'turing',s:'1950년, 기계도 생각할 수 있을까?'},{y:'1997',k:'chess',s:'1997년, 컴퓨터가 체스 세계 챔피언을 이겼어요'},{y:'2011',k:'quiz',s:'2011년, AI가 TV 퀴즈쇼에서 사람 챔피언을 이겼어요'},{y:'2016',k:'go',s:'2016년, 바둑 고수도 놀란 AI의 한 수예요'},{y:'2020',k:'fold',s:'2020년, AI가 단백질 모양을 맞혔어요'},{y:'2022',k:'chat',s:'2022년, 누구나 AI와 대화하기 시작했어요'}],
 cafeTv:[{k:'company',t:'우리 회사'},{k:'ad',t:'광고'},{k:'cat',t:'휴게실 고양이',s:'휴게실 고양이가 낮잠 자고 있어요'}]
};
(function ofFromCfg(){var c=OF_CFG,r=cfgv('office.rooms',{}),map={ceo:'ceo',meet:'meet',lounge:'lounge',nap:'sleep',cafe:'cafe',server:'server',small:'meet_small',vendor:'vendor',desk:'info'},lb=cfgv('ceo.label','대표');
 c.co=cfgv('company.name','')||'우리 회사';c.sign=cfgv('office.sign_text','')||c.co;c.slogan=(cfgv('company.slogan',[])||[]).join(' ')||'AI 직원들이 함께 일해요';
 Object.keys(map).forEach(function(k){if(r[map[k]])c.rooms[k]=r[map[k]]});if(!c.rooms.ceo)c.rooms.ceo=lb+'실';c.wall.hun=lb+' 훈화';c.wall.board=lb+' 지시';c.wall.best=cfgv('office.award.title',c.wall.best);c.tvSec=cfgv('office.tv.sec',c.tvSec);
 var st=cfgv('office.server_tv',null);if(st&&st.length)c.srvTv=st;
 var ch=cfgv('office.tv.channels',null);if(!ch||!ch.length)return;var tv=[],ad=0,cat=0;
 ch.forEach(function(x){if(x.type==='today')tv.push({k:'company',t:String(cfgv('office.tv.today_title','오늘의 {company}')).replace('{company}',c.co)});else if((x.type==='company'||x.type==='image')&&!ad){ad=1;tv.push({k:'ad',t:x.type==='company'?'우리 회사':(x.title||'우리 회사')})}else if(x.type==='video'&&x.url)tv.push({k:'video',t:x.title||'회사 영상',u:x.url});else if(x.type==='cat'){cat=1;tv.push({k:'cat',t:x.title||'휴게실 고양이',s:'휴게실 고양이가 낮잠 자고 있어요'})}});
 if(!cat)tv.push({k:'cat',t:'휴게실 고양이',s:'휴게실 고양이가 낮잠 자고 있어요'});c.cafeTv=tv})();
function ofLogo(x,y,sz){var L=cfgv('company.logo',{})||{},bc=cfgv('company.brand_color','#5B67D8'),rows=L.rows||[];if(L.image)return '<image href="'+esc(L.image)+'" x="'+x+'" y="'+y+'" width="'+sz+'" height="'+sz+'" preserveAspectRatio="xMidYMid meet"/>';
 var h=ofR(x,y,sz,sz,bc,ofK(.4)+' rx="2"');if(rows.length){var pad=sz*.2,u=(sz-2*pad)/Math.max(rows.length,rows[0].length);h+='<g transform="translate('+(x+pad).toFixed(2)+','+(y+pad).toFixed(2)+') scale('+u.toFixed(3)+')">'+ofBmp(rows,0,0,CRM)+'</g>'}return h}
function ofCfg(){var x=S.d&&S.d.ofcfg;if(!x||typeof x!=='object')return OF_CFG;var o={};Object.keys(OF_CFG).forEach(function(k){var a=OF_CFG[k],b=x[k];o[k]=b==null?a:(a&&typeof a==='object'&&!Array.isArray(a)&&typeof b==='object'?Object.assign({},a,b):b)});return o}
/* 부서 머리 그림·색 (사무실_스크린샷/머리아이콘_부서색.md · 시안_머리아이콘.svg). 열쇠가 맞으면 OF_LOOK, 아니면 이름으로 OF_LOOK_RX 를 봐요 */
var OF_ICON={
rocket:'<path d="M12 3c4 3 5 8 3 13H9C7 11 8 6 12 3z" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><circle cx="12" cy="10" r="2" fill="#9FDCC9" stroke="#4A3434"/><path d="M9 14l-3 4h4M15 14l3 4h-4" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.2"/><path d="M10.5 17h3l-1.5 4z" fill="#FFB27A" stroke="#4A3434"/>',
bulb:'<path d="M12 3a6 6 0 0 0-3.5 10.8V16h7v-2.2A6 6 0 0 0 12 3z" fill="#FFE394" stroke="#4A3434" stroke-width="1.4"/><rect x="9" y="16.5" width="6" height="2.2" fill="#FFF6E6" stroke="#4A3434"/><rect x="10" y="19.2" width="4" height="1.8" fill="#FFF6E6" stroke="#4A3434"/><path d="M12 8v4M10.5 10h3" stroke="#4A3434" stroke-width="1.2"/>',
code:'<rect x="3" y="5" width="18" height="14" rx="2" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M9 9l-3 3 3 3M15 9l3 3-3 3M13 8l-2 8" fill="none" stroke="#4A3434" stroke-width="1.6"/>',
web:'<rect x="3" y="4" width="18" height="15" rx="2" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M3 8h18" stroke="#4A3434"/><circle cx="5.5" cy="6" r=".8" fill="#FF8A80"/><circle cx="7.8" cy="6" r=".8" fill="#FFE394"/><rect x="6" y="10.5" width="7" height="2" fill="#BFE4FF" stroke="#4A3434" stroke-width=".7"/><path d="M14 11l6 3-2.5.8 1.8 2.6-1.2.8-1.8-2.6-1.8 1.6z" fill="#4A3434"/>',
pen:'<path d="M12 3l6 7-6 11-6-11z" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M12 13v8" stroke="#4A3434" stroke-width="1.2"/><circle cx="12" cy="11.5" r="1.4" fill="#4A3434"/><path d="M8 7.5h8" stroke="#4A3434"/>',
check:'<circle cx="10" cy="10" r="6" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.6"/><path d="M14.5 14.5l5 5" stroke="#4A3434" stroke-width="3" stroke-linecap="round"/><path d="M7.3 10.2l2 2 3.6-4" fill="none" stroke="#3FB3A3" stroke-width="1.8"/>',
flask:'<path d="M9.5 3h5M10.5 3v6L5 19a1.6 1.6 0 0 0 1.4 2.3h11.2A1.6 1.6 0 0 0 19 19l-5.5-10V3" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M7.2 15h9.6l2.2 4a1.6 1.6 0 0 1-1.4 2.3H6.4A1.6 1.6 0 0 1 5 19z" fill="#D9D1F2" stroke="#4A3434"/><circle cx="11" cy="17.5" r="1" fill="#FFF6E6"/><path d="M18 4l.6 1.4L20 6l-1.4.6L18 8l-.6-1.4L16 6l1.4-.6z" fill="#FFE394"/>',
db:'<ellipse cx="12" cy="5.5" rx="7" ry="2.5" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M5 5.5v13c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5v-13" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M5 10c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5M5 14.5c0 1.4 3.1 2.5 7 2.5s7-1.1 7-2.5" fill="none" stroke="#4A3434"/>',
lock:'<path d="M8 10V7a4 4 0 0 1 8 0v3" fill="none" stroke="#4A3434" stroke-width="2"/><rect x="5" y="10" width="14" height="11" rx="2" fill="#FFE394" stroke="#4A3434" stroke-width="1.4"/><circle cx="12" cy="14.5" r="1.5" fill="#4A3434"/><path d="M12 15.5v2.5" stroke="#4A3434" stroke-width="1.4"/>',
pulse:'<rect x="3" y="4" width="18" height="13" rx="2" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M5 11h3l2-4 3 7 2-3h4" fill="none" stroke="#E0675F" stroke-width="1.6"/><path d="M9 21h6M12 17v4" stroke="#4A3434" stroke-width="1.4"/>',
badge:'<rect x="6" y="4" width="12" height="17" rx="2" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><rect x="10" y="2.5" width="4" height="3" fill="#9FDCC9" stroke="#4A3434"/><circle cx="12" cy="11" r="2.4" fill="#9FDCC9" stroke="#4A3434"/><path d="M8.5 17h7M9.5 19h5" stroke="#4A3434"/>',
coin:'<circle cx="12" cy="12" r="8" fill="#FFE394" stroke="#4A3434" stroke-width="1.4"/><circle cx="12" cy="12" r="5.8" fill="none" stroke="#4A3434" stroke-width=".7"/><path d="M8.6 9l1.6 6 1.8-5 1.8 5 1.6-6M8 12h8" fill="none" stroke="#4A3434" stroke-width="1.1"/>',
box:'<path d="M4 8l8-4 8 4v9l-8 4-8-4z" fill="#E8C49A" stroke="#4A3434" stroke-width="1.4"/><path d="M4 8l8 4 8-4M12 12v9" fill="none" stroke="#4A3434"/><path d="M8 6l8 4" stroke="#FFF6E6" stroke-width="1.6"/>',
shield:'<path d="M12 3l7 3v5c0 5-3 8.5-7 10-4-1.5-7-5-7-10V6z" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M8.5 12l2.5 2.5 4.5-5" fill="none" stroke="#E0675F" stroke-width="2"/>',
cal:'<rect x="4" y="5" width="16" height="15" rx="2" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><rect x="4" y="5" width="16" height="4" fill="#FFB3B3" stroke="#4A3434"/><path d="M8 3v4M16 3v4" stroke="#4A3434" stroke-width="1.6"/><path d="M7 12h2M11 12h2M15 12h2M7 16h2M11 16h2" stroke="#4A3434" stroke-width="1.4"/><circle cx="16" cy="16" r="1.5" fill="#E0675F"/>',
bars:'<rect x="3" y="3" width="18" height="18" rx="2" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><rect x="6" y="13" width="3" height="5" fill="#FFB27A" stroke="#4A3434" stroke-width=".7"/><rect x="10.5" y="10" width="3" height="8" fill="#FFB27A" stroke="#4A3434" stroke-width=".7"/><rect x="15" y="7" width="3" height="11" fill="#FFB27A" stroke="#4A3434" stroke-width=".7"/><path d="M5 11l5-4 3 2 5-4M16 5h2.5v2.5" fill="none" stroke="#4A3434" stroke-width="1.2"/>',
mega:'<path d="M4 10h3l9-5v14l-9-5H4z" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M7 14l1.5 5h2.5L10 14" fill="#FFF6E6" stroke="#4A3434"/><path d="M18.5 9.5a3.5 3.5 0 0 1 0 5" fill="none" stroke="#4A3434" stroke-width="1.4"/>',
agency:'<rect x="4" y="7" width="9" height="14" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.3"/><path d="M6 10h2M9.5 10h1.5M6 13h2M9.5 13h1.5M6 16h2M9.5 16h1.5" stroke="#4A3434"/><path d="M13 13h2l5-3v9l-5-3h-2z" fill="#FFB27A" stroke="#4A3434" stroke-width="1.2"/>',
brief:'<rect x="3" y="8" width="18" height="12" rx="2" fill="#C08A62" stroke="#4A3434" stroke-width="1.4"/><path d="M9 8V6a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M3 13h18" fill="none" stroke="#4A3434" stroke-width="1.3"/><rect x="10.5" y="12" width="3" height="2.5" fill="#FFE394" stroke="#4A3434" stroke-width=".7"/>',
scale:'<path d="M12 4v15M7 20h10M5 7h14" stroke="#4A3434" stroke-width="1.5"/><path d="M5 7l-3 6h6zM19 7l-3 6h6z" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.1"/><path d="M2 13a3 1.6 0 0 0 6 0M16 13a3 1.6 0 0 0 6 0" fill="#FFE394" stroke="#4A3434"/><circle cx="12" cy="4" r="1.4" fill="#FFE394" stroke="#4A3434"/>',
pie:'<circle cx="11" cy="13" r="8" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M11 13V5a8 8 0 0 1 8 8z" fill="#BFE4FF" stroke="#4A3434"/><path d="M14 3.5a7 7 0 0 1 7 7h-7z" fill="#FFE394" stroke="#4A3434" transform="translate(1 -1) scale(.85) translate(2.5 1)"/><path d="M11 13l-5.5 5.7" stroke="#4A3434"/>',
headset:'<path d="M5 14v-2a7 7 0 0 1 14 0v2" fill="none" stroke="#4A3434" stroke-width="1.8"/><rect x="3.5" y="12.5" width="4" height="6" rx="1.5" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.3"/><rect x="16.5" y="12.5" width="4" height="6" rx="1.5" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.3"/><path d="M18.5 18.5c0 2-2 2.8-5 2.8" fill="none" stroke="#4A3434" stroke-width="1.2"/><rect x="11" y="20" width="3" height="2" rx=".8" fill="#4A3434"/>',
tri:'<path d="M12 4l8.5 15H3.5z" fill="none" stroke-width="3.2" stroke-linejoin="round" stroke="#4E8DF5"/><path d="M12 4l4.2 7.5" stroke="#F04E3E" stroke-width="3.2" stroke-linecap="round"/><path d="M16.2 11.5l4.3 7.5H14" stroke="#F7B529" stroke-width="3.2" stroke-linecap="round" fill="none"/><path d="M3.5 19H9" stroke="#2EA84F" stroke-width="3.2" stroke-linecap="round"/>',
knot:'<g fill="none" stroke="#FFF6E6" stroke-width="1.7" stroke-linecap="round"><path d="M12 4.5a3.6 3.6 0 0 1 6 2.6v4.3" transform="rotate(0 12 12)"/><path d="M12 4.5a3.6 3.6 0 0 1 6 2.6v4.3" transform="rotate(72 12 12)"/><path d="M12 4.5a3.6 3.6 0 0 1 6 2.6v4.3" transform="rotate(144 12 12)"/><path d="M12 4.5a3.6 3.6 0 0 1 6 2.6v4.3" transform="rotate(216 12 12)"/><path d="M12 4.5a3.6 3.6 0 0 1 6 2.6v4.3" transform="rotate(288 12 12)"/></g><circle cx="12" cy="12" r="2.2" fill="none" stroke="#FFF6E6" stroke-width="1.4"/>',
person:'<circle cx="12" cy="9" r="3.6" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/><path d="M5.5 20c.8-4 3.4-6 6.5-6s5.7 2 6.5 6z" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.4"/>',
mate:'<circle cx="12" cy="12" r="5" fill="#FFF6E6" stroke="#4A3434" stroke-width="1.6"/><circle cx="12" cy="12" r="1.8" fill="#4A3434"/>'
};
var OF_LOOK={lead:['#5B67D8','rocket'],plan:['#9A7BE0','bulb'],be:['#4C86D6','code'],fe:['#59B7E6','web'],design:['#B79AE8','pen'],qa:['#3FB3A3','check'],engine:['#7E5BC9','flask'],hr:['#5FAE6A','badge'],audit:['#E0675F','shield'],biz:['#F08A4B','bars'],mkt:['#F2A33A','mega'],agency:['#E9B949','agency'],sales:['#D98E5B','brief']};
(function(){function head(key,color,h){if(!h)return;if(typeof h==='string'){if(OF_ICON[h])OF_LOOK[key]=[color||(OF_LOOK[key]||[])[0]||'#9AA3B5',h];return}
 if(h.icon&&OF_ICON[h.icon]){OF_LOOK[key]=[h.bg||color||'#9AA3B5',h.icon];return}var id='cfg:'+key;
 if(h.image)OF_ICON[id]='<image href="'+esc(h.image)+'" x="1" y="1" width="22" height="22" preserveAspectRatio="xMidYMid slice" clip-path="circle(11px at 11px 11px)"/>';
 else if(h.rows&&h.rows.length){var u=15/Math.max(h.rows.length,h.rows[0].length);OF_ICON[id]='<g transform="translate(4.5,4.5) scale('+u.toFixed(3)+')">'+ofBmp(h.rows,0,0,'#FFF6E6',h.palette)+'</g>'}else return;
 OF_LOOK[key]=[h.bg||color||'#9AA3B5',id]}
 cfgv('departments',[]).forEach(function(d){if(d.key)head(d.key,d.office_color,d.head||(typeof d.icon==='string'&&OF_ICON[d.icon]?d.icon:(d.icon&&typeof d.icon==='object'?d.icon:null)))});
 cfgv('vendors',[]).forEach(function(v){if(v.key)head(v.key,v.color,v.head||{icon:'knot'})})})();
var OF_LOOK_RX=[[/리서치|알바/,'#9A7BE0','bulb',.85],[/DBA|인프라/,'#46A6C9','db'],[/보안/,'#4A5FA8','lock'],[/운영/,'#7D93B8','pulse'],[/재무|회계|정산/,'#8CC657','coin'],[/총무/,'#9DB87A','box'],[/비서/,'#EE9A9A','cal'],[/법무|계약/,'#C77BC2','scale'],[/데이터\s*분석|분석/,'#F08FA8','pie'],[/CS|고객|응대|상담/,'#F3A8C8','headset'],[/사업\s*기획|사업부/,'#F08A4B','bars'],[/기획/,'#9A7BE0','bulb'],[/마케/,'#F2A33A','mega'],[/영업/,'#D98E5B','brief'],[/대행/,'#E9B949','agency'],[/디자인/,'#B79AE8','pen'],[/QA/,'#3FB3A3','check'],[/백엔드/,'#4C86D6','code'],[/프론트/,'#59B7E6','web'],[/엔진/,'#7E5BC9','flask'],[/감사/,'#E0675F','shield'],[/경영지원|인사/,'#5FAE6A','badge'],[/제품/,'#5B67D8','rocket']];
function ofLook(k){var m=OF_LOOK[k];if(m)return{c:m[0],i:m[1],s:1};var n=String(P(k).n||k).replace(/^(x|plan):/,'')+' '+String(k).replace(/^(x|plan):/,'')+' '+ofRole(k);
 for(var i=0;i<OF_LOOK_RX.length;i++){var x=OF_LOOK_RX[i];if(x[0].test(n))return{c:x[1],i:x[2],s:x[3]||1}}return{c:P(k).c,i:'person',s:1}}
function ofCol(k){return ofLook(k).c}
function ofHood(k){var c=ofCol(k);return c.toUpperCase()==='#FFFFFF'?'#F4F1EC':c}
function ofR(x,y,w,h,c,extra){return '<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" fill="'+c+'"'+(extra||'')+'/>'}
function ofC(cx,cy,r,c,extra){return '<circle cx="'+cx+'" cy="'+cy+'" r="'+r+'" fill="'+c+'"'+(extra||'')+' shape-rendering="auto"/>'}
function ofPoly(pts,c,extra){return '<polygon points="'+pts+'" fill="'+c+'"'+(extra||'')+' shape-rendering="auto"/>'}
function ofK(w){return ' stroke="'+OL+'" stroke-width="'+(w||.5)+'"'}
function ofBmp(rows,x,y,c,pal){var h='';for(var r=0;r<rows.length;r++){var row=rows[r],i=0;while(i<row.length){var ch=row.charAt(i);if(ch==='.'){i++;continue}var j=i;while(j<row.length&&row.charAt(j)===ch)j++;h+=ofR(x+i,y+r,j-i,1,pal?pal[ch]:c);i=j}}return h}
function ofT(x,y,s,size,c,extra){return '<text x="'+x+'" y="'+y+'" font-size="'+size+'" fill="'+c+'" text-anchor="middle"'+(extra||'')+'>'+esc(s)+'</text>'}
function ofTW(s,size){var w=0;s=String(s);for(var i=0;i<s.length;i++){var c=s.charCodeAt(i);w+=c>0x2E80?1:(c===32?.32:(c===183?.4:.6))}return w*size}
function ofFit(s,size,max){var w=ofTW(s,size);return w>max?size*max/w:size}
function ofTag(cx,y,s,fs,dot,faded){fs=fs||3.8;var w=ofTW(s,fs)+(dot?7:5),x=cx-w/2,hh=fs+2.6;
 return '<g'+(faded?' opacity=".5"':'')+'>'+ofR(x,y,w,hh,CRM,ofK(.45)+' rx="'+(hh/2)+'"')+(dot?ofC(x+2.8,y+hh/2,1.15,dot,ofK(.3)):'')+ofT(cx+(dot?1.1:0),y+fs+.5,s,fs,OL)+'</g>'}
function ofShade(hex,f){var n=parseInt(String(hex).slice(1),16);if(isNaN(n)||String(hex).length!==7)return hex;function m(v){return Math.max(0,Math.min(255,Math.round(f<0?v*(1+f):v+(255-v)*f)))}return '#'+((1<<24)+(m(n>>16)<<16)+(m((n>>8)&255)<<8)+m(n&255)).toString(16).slice(1)}
function ofWrap(s,per,rows){s=String(s||'');var out=[];while(s&&out.length<rows){var cutAt=per;if(s.length>per){var sp=s.lastIndexOf(' ',per);if(sp>per*0.55)cutAt=sp}out.push(s.slice(0,cutAt).trim());s=s.slice(cutAt).trim()}if(s&&out.length)out[out.length-1]=out[out.length-1].replace(/.$/,'…');return out}
function ofStaffInfo(k){var O=S.d.office;return(O&&O.staff&&O.staff[k])||{role:'직원',say:[],ceo:null,todo:0,wait:0,mates:[]}}
function ofRole(k){var O=S.d.office,i,v;if(O&&O.staff&&O.staff[k])return O.staff[k].role;if(O)for(i=0;i<O.vendors.length;i++){v=O.vendors[i];if(v.key===k)return v.name}return '직원'}
function ofState(s){var now=S.d.now;if(!s||!s.files.length)return{t:'기록이 없어요',c:'off',pl:'none'};if(now-s.last<=S.d.busy_sec*1000)return{t:'일하는 중',c:'run',pl:'desk'};if(!s.alive)return{t:'꺼져 있어요',c:'off',pl:'nap'};return{t:'쉬는 중',c:'rest',pl:'lounge'}}
function ofDiv(n){return String(n).replace(/본부장$/,'본부').replace(/실장$/,'실').replace(/팀장$/,'팀')}
function ofFlat(n,out){out=out||[];n.kids.forEach(function(k){out.push(k);ofFlat(k,out)});return out}
/* 머리: 부서 색 원 + 크림 직무 그림. 외주도 사내용·공개본 모두 시안의 로고 닮은 그림(회사 이름 글자 없음)을 써요 */
function ofHead(k,x,y,o){var L=ofLook(k),c=L.c,dash=o&&o.plan;
 return '<g shape-rendering="geometricPrecision">'+ofC(x+6.5,y+6.5,7,c,ofK(.8)+(dash?' stroke-dasharray="1.7 1.2"':''))+ofC(x+4,y+3.6,1.3,'#FFFFFF',' opacity=".35"')+'<g transform="translate('+(x+1.1)+','+(y+1.1)+') scale(.45)">'+(OF_ICON[L.i]||OF_ICON.person)+'</g></g>'}
function ofBody(x,y,o){var J=o.jacket,Jd=ofShade(J,-.16),S1=ofK(.6),h='',sit=o.pose==='sit'||o.pose==='type';
 if(sit)h+='<g class="of-la">'+ofR(x+2.4,y+23.4,8.2,2.8,'#7A5C58',ofK(.4)+' rx="1"')+ofR(x+3.4,y+25.6,2.4,2.4,'#7A5C58')+ofR(x+3,y+27.6,3.4,1.6,OL,' rx=".6"')+'</g><g class="of-lb">'+ofR(x+7.2,y+25.6,2.4,2.4,'#7A5C58')+ofR(x+6.8,y+27.6,3.4,1.6,OL,' rx=".6"')+'</g>';
 else h+='<g class="of-la">'+ofR(x+3.6,y+24,2.4,2.6,'#7A5C58')+ofR(x+3,y+26.4,3.4,1.8,OL,' rx=".6"')+'</g><g class="of-lb">'+ofR(x+7,y+24,2.4,2.6,'#7A5C58')+ofR(x+6.6,y+26.4,3.4,1.8,OL,' rx=".6"')+'</g>';
 h+=ofR(x+2,y+14.6,9,10,J,S1+' rx="2"')+ofR(x+3.4,y+13.8,6.2,2.2,Jd,' rx="1"')+ofR(x+4,y+20,5,2.6,Jd,' rx=".6"')+ofR(x+5,y+15.6,.6,2.4,CRM)+ofR(x+7.4,y+15.6,.6,2.4,CRM);
 function arm(ax,ay,w,hh){return ofR(x+ax,y+ay,w,hh,J,S1+' rx=".9"')}
 function hand(hx,hy){return ofR(x+hx,y+hy,1.8,1.6,SKIN,ofK(.35)+' rx=".6"')}
 if(o.pose==='type')h+=arm(.6,16,2.2,4.6)+arm(10.2,16,2.2,4.6)+'<g class="of-hl">'+hand(2.4,20.2)+'</g><g class="of-hr">'+hand(8.8,20.2)+'</g>';
 else if(o.pose==='game')h+=arm(.8,16.4,2.4,4)+arm(9.8,16.4,2.4,4)+ofR(x+2.6,y+18.6,7.8,4,'#8E7CC3',S1+' rx="1.2"')+ofR(x+4.6,y+19.4,3.8,2.2,'#BFE4FF',' class="of-blink"')+ofR(x+3.2,y+19.8,1,1,'#FF9F8A')+ofR(x+8.9,y+19.8,1,1,'#FFE394');
 else if(o.pose==='beer'){h+=arm(.4,16,2.2,6.4)+hand(.6,22)+arm(10.4,14,2.4,3.4)+arm(12.4,11,2.4,4)+hand(13.6,10);
  h+=ofR(x+15.4,y+5.4,4.6,6.2,'#FFC94D',S1+' rx=".6"')+ofR(x+15,y+4,5.4,2.4,'#FFFDF8',S1+' rx="1.2"')+ofR(x+20,y+7,1.6,3,'none',S1)+ofR(x+16.4,y+7.4,.8,3,'#FFE9A8');
  h+='<g class="of-spark">'+ofR(x-3,y-3,1,2,'#FFE394')+ofR(x-4,y-2,3,1,'#FFE394')+'</g><g class="of-spark b">'+ofR(x+17,y-2,1,2,'#FFE394')+ofR(x+16,y-1,3,1,'#FFE394')+'</g>'}
 else if(o.pose==='coffee')h+=arm(.4,16,2.2,6.4)+hand(.6,22)+arm(9.6,16.6,2.4,3.6)+ofR(x+8.6,y+18,4,4,'#FFFDF8',S1+' rx=".6"')+ofR(x+9.1,y+18.5,3,1,'#9A6A48')+ofR(x+12.6,y+19,1.2,1.8,'none',S1)+'<g class="of-zz">'+ofR(x+9.6,y+15,.8,2,'#E8DED3')+ofR(x+11,y+14,.8,2.4,'#E8DED3')+'</g>';
 else h+=arm(.4,16,2.2,6.4)+arm(10.4,16,2.2,6.4)+hand(.6,21.4)+hand(10.6,21.4);
 return h}
function ofSprite(k,o){var L=ofLook(k),sc=1.3*(L.s||1);o.jacket=o.jacket||ofHood(k);
 var h=ofBody(0,0,o)+'<g transform="translate('+(6.5-6.5*sc).toFixed(2)+','+(-3.3+(1.3-sc)*10).toFixed(2)+') scale('+sc.toFixed(3)+')">'+ofHead(k,0,0)+'</g>';
 if(o.alert)h+='<g class="of-alert">'+ofR(4,-15,5,9,'#FFE394',ofK(.6)+' rx="1"')+ofR(6,-13,1,4,OL)+ofR(6,-8,1,1,OL)+'</g>';
 return h}
/* 바퀴 의자: 등받이는 사람 뒤, 기둥·바퀴는 책상 아래로 보여요 */
function ofChair(sx,sy,c){c=c||'#9FDCC9';var K=ofK(.5);
 return ofR(sx+5.6,sy+24,1.8,7,'#B9AEA6',K)+ofR(sx+1.4,sy+30.6,10.2,1.4,'#B9AEA6',K+' rx=".7"')+ofC(sx+1.8,sy+32.6,.9,OL)+ofC(sx+6.5,sy+32.8,.9,OL)+ofC(sx+11.2,sy+32.6,.9,OL)+ofR(sx-1.5,sy+8.4,16,13.6,c,K+' rx="3"')+ofR(sx,sy+10,13,1,ofShade(c,.45),' rx=".5"')+ofR(sx-.6,sy+21.4,14.2,2.6,ofShade(c,-.12),K+' rx="1.2"')}
/* 책상: 나무 상판 · 얇은 모니터(받침) · 키보드 · 머그 · 색 다른 파일 */
function ofDesk(sx,sy,o){var K=ofK(.5),ty=sy+23,dx=sx-10,W=33,h='',scr=o.term?'#2B3A33':(o.on?(ofNight()?'#FFE9A8':'#BFE4FF'):'#8F86A6');
 h+=ofR(dx+1.6,ty+3,1.8,10.4,WOOD,K)+ofR(dx+W-3.4,ty+3,1.8,10.4,WOOD,K)+ofR(dx+3.4,ty+6,W-6.8,.9,WOODD,' opacity=".45"');
 h+=ofR(dx,ty,W,2.6,'#F2D7B0',K+' rx=".6"')+ofR(dx+.5,ty+2.6,W-1,1.3,WOOD,ofK(.35));
 h+=ofR(sx-7.2,sy+19.4,1.6,3.8,'#D8D2CC',ofK(.35))+ofR(sx-9.2,ty-.8,5.6,1,'#D8D2CC',ofK(.35)+' rx=".4"');
 h+=ofR(sx-11.4,sy+11.6,10,7.8,CRM,K+' rx=".9"')+ofR(sx-10.5,sy+12.5,8.2,6,scr,' rx=".4"');
 if(o.term)h+=ofR(sx-9.8,sy+13.4,5,.8,'#7CE0B8',' class="of-blink"')+ofR(sx-9.8,sy+15,6.4,.8,'#7CE0B8')+ofR(sx-9.8,sy+16.6,3.6,.8,'#7CE0B8',' class="of-blink b"');
 else if(o.on)h+=ofR(sx-9.8,sy+13.4,5,.8,'#FFFFFF',' class="of-blink"')+ofR(sx-9.8,sy+15,6,.7,'#5B8FD6')+ofR(sx-9.8,sy+16.5,3.8,.7,'#5B8FD6',' class="of-blink b"');
 h+=ofR(sx+1.4,ty-1.1,10.4,1.3,CRM,ofK(.35)+' rx=".3"')+ofR(sx+2.4,ty-.7,8.4,.4,'#D8D2CC');
 if(o.mini)return h;
 if(o.pot)h+=ofPot(sx+15.6,ty,.72,ofNight());
 else h+=ofR(sx+13.2,ty-2.8,2.6,2.8,'#FFD0DC',ofK(.35)+' rx=".4"')+ofR(sx+15.6,ty-2.2,.9,1.4,'none',ofK(.3));
 var n=o.todo?Math.min(3,Math.ceil(o.todo/3)):0,FC=['#9FDCC9','#FFE394','#FFD0DC'];for(var i=0;i<n;i++)h+=ofR(sx+18.2+(i%2)*.6,ty-1.1-i*1.1,4.6,1.1,FC[i],ofK(.3));
 return h}
/* 팀원 자리: 팀장 책상을 줄인 같은 모양. 일하는 팀원은 의자에 앉아요 */
function ofMini(x,y,c,run,k){return '<g transform="translate('+(x+.6)+','+(y+1)+') scale(.36)">'+ofChair(0,0,ofShade(c,.55))+(run?'<g class="of-typing">'+ofBody(0,1,{pose:'type',jacket:c})+'<g transform="translate(-1.95,-2.3) scale(1.3)">'+ofHead2(c,0,0)+'</g></g>':'')+ofDesk(0,0,{on:run,mini:1})+'</g>'}
function ofHead2(c,x,y){return '<g shape-rendering="geometricPrecision">'+ofC(x+6.5,y+6.5,7,c,ofK(1))+'<g transform="translate('+(x+1.1)+','+(y+1.1)+') scale(.45)">'+OF_ICON.person+'</g></g>'}
var OFA={};
function ofHit(id,name,x,y,w,h,kind){OFA[id]={cx:x+w/2,y0:y,y1:y+h};return '<rect class="of-o'+(S.of.sel===id?' sel':'')+'" tabindex="0" role="button" aria-label="'+esc(name)+'" data-act="of" data-id="'+esc(id)+'" data-n="'+esc(name)+'" data-k="'+(kind||'obj')+'" data-cx="'+(x+w/2)+'" data-cy="'+(y+h/2)+'" data-y0="'+y+'" data-y1="'+(y+h)+'" x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="1.5"/>'}
function ofLayout(){var d=S.d,o=d.org,lanes=[],seen={},ROWS=3;
 if(o){o.root.kids.forEach(function(l){var seats=[];if(sessOf(l.key))seats.push(l);ofFlat(l).forEach(function(k){if(sessOf(k.key)||k.plan)seats.push(k)});
  seats=seats.filter(function(s){if(seen[s.key])return false;seen[s.key]=1;return true});if(seats.length)lanes.push({name:ofDiv(l.name),seats:seats.map(function(s){return{key:s.key,name:s.name,plan:sessOf(s.key)?'':(s.plan||''),head:s.key===l.key}})})});
  (o.root.duty_list||[]).forEach(function(t){if(!/예정/.test(t))return;var nm=String(t).replace(/\s*\(.*$/,'').trim(),k='plan:'+nm,at=-1;if(!nm||seen[k])return;seen[k]=1;
   lanes.forEach(function(x,i){if(/감사/.test(x.name))at=i});var ln={name:nm,seats:[{key:k,name:nm,plan:'예정'}]};if(at<0)lanes.push(ln);else lanes.splice(at+1,0,ln)})}
 var rest=d.sessions.filter(function(s){return !seen[s.key]}).map(function(s){return{key:s.key,name:ofRole(s.key),plan:''}});
 if(rest.length)lanes.push({name:'소속 미정',seats:rest});
 var groups=[],small=null;
 lanes.forEach(function(l){var n=l.seats.length;if(n<=1){if(small&&small.used+n<=ROWS){small.lanes.push(l);small.used+=n}else{small={lanes:[l],cols:1,used:n};groups.push(small)}}else groups.push({lanes:[l],cols:Math.ceil(n/ROWS),used:n})});
 var tc=0;groups.forEach(function(g){tc+=g.cols});var GAP=8,X0=62,AV=546,CH=44,Y0=236,cw=Math.min(58,Math.floor((AV-GAP*Math.max(0,groups.length-1))/Math.max(1,tc))),tw=cw*tc+GAP*Math.max(0,groups.length-1),x=X0+Math.floor((AV-tw)/2);
 var L={seats:[],signs:[],carpets:[],mc:cw>=56?2:(cw>=45?1:0)};
 groups.forEach(function(g,gi){var gw=g.cols*cw,i=0;L.carpets.push({x:x-3,y:Y0-13,w:gw+4,h:ROWS*CH+12,ci:gi});L.signs.push({x:x+gw/2-1,y:Y0-11,t:g.lanes.map(function(l){return l.name}).join(' · '),w:gw});
  g.lanes.forEach(function(l){l.seats.forEach(function(s){L.seats.push({key:s.key,name:s.name,plan:s.plan,head:!!s.head,x:x+(i%g.cols)*cw+9,y:Y0+Math.floor(i/g.cols)*CH});i++})});x+=gw+GAP});
 return L}
/* 사무실 안 사람 위치는 실제 기록으로만 정해요: 회의록 문서, 메신저, 보드의 확인 대기, 마지막 활동 시각 */
var OFB=null,OFB_of=null;
function ofBlock(){var d=S.d;if(OFB_of===d.docs&&OFB)return OFB;var bl=(cfgv('hide.names',[])||[]).slice(),cd=cfgv('hide.client_dir',''),sk=cfgv('hide.client_dir_skip',[])||[];
 ((d.docs&&d.docs.list)||[]).forEach(function(x){var ps=String(x.p).split('/');if(cd&&ps[0]===cd&&ps.length>2&&sk.indexOf(ps[1])<0&&bl.indexOf(ps[1])<0)bl.push(ps[1])});OFB=bl;OFB_of=d.docs;return bl}
function ofMask(s){s=String(s||'').replace(/<[^>]*>/g,' ').replace(/\[[^\]]*\]/g,' ').replace(/[`*_#>|]/g,' ').replace(/\b(sk|pk|ghp|gho|xox[bp]|AIza)[-_A-Za-z0-9]{8,}/g,'○○').replace(/\s+/g,' ').trim();var bl=ofBlock();
 return s.split(' ').map(function(w){if(w.indexOf('@')>=0||(/\d/.test(w)&&/(원|억|달러|₩|\$)/.test(w)))return '○○';for(var i=0;i<bl.length;i++)if(w.indexOf(bl[i])>=0)return '○○';return w}).join(' ')}
function ofLive(k){var O=S.d.office,pd={},live=[];((O&&O.vendors)||[]).forEach(function(v){if(v.key===k)v.jobs.forEach(function(j){pd[j.t]=j.d})});(S.d.vendors||[]).forEach(function(v){if(v.key!==k)return;(v.jobs||[]).forEach(function(jb){if(jb.state!=='일하는 중')return;var x={t:jb.t,d:pd[jb.t]!=null?pd[jb.t]:ofMask(jb.d)};for(var q=0;q<Math.max(1,+jb.n||0);q++)live.push(x)})});return live}
function ofBest(){var tk=ofDay(S.d.now);return S.d.sessions.map(function(s){var u=(s.use||{})[tk]||[0,0];return{k:s.key,tok:u[0],n:u[1]}}).filter(function(x){return x.n>0}).sort(cfgv('office.award.measure','tools')==='tokens'?function(a,b){return b.tok-a.tok||b.n-a.n}:function(a,b){return b.n-a.n||b.tok-a.tok}).slice(0,3)}
function ofCut(s,n){s=String(s||'');return s.length>n?s.slice(0,n)+'…':s}
function ofHour(){if(S.of&&S.of.hour!=null)return S.of.hour;if(typeof location!=='undefined'){var m=/[?&]ofhour=(\d+)/.exec(location.search||'');if(m)return +m[1]}return new Date().getHours()}
function ofNight(){var h=ofHour();return h>=22||h<7}
function ofPlan(){var d=S.d,now=d.now,sk={},used={},msgs=S.msgs||[],out={meet:{},meets:[],cafe:{},pairs:[],queue:[],qn:0};
 d.sessions.forEach(function(s){if(s.files.length)sk[s.key]=s});
 function lastSay(k,since,to){var t='';msgs.forEach(function(m){if(m.t>=since&&m.f===k&&m.id.charAt(0)!=='r'&&(!to||m.o===to)){var x=ofMask(m.x);if(x)t=x}});return t}
 var stems=d.sessions.map(function(s){return{k:s.key,st:String(ofRole(s.key)).replace(/(본부장|실장|팀장)$/,'')}}).filter(function(x){return x.st.length>=2}).sort(function(a,b){return b.st.length-a.st.length});
 ((d.docs&&d.docs.list)||[]).filter(function(x){return /^회의\//.test(x.p)&&now-x.mt<=20*60000&&now-x.mt>=-60000}).sort(function(a,b){return b.mt-a.mt}).slice(0,2).forEach(function(x){
  var txt=String(x.title||'')+' '+JSON.stringify(x.props||{}),who=[],cap=out.meets.length?4:5;
  stems.forEach(function(e){if(txt.indexOf(e.st)>=0){if(sk[e.k]&&!used[e.k])who.push(e.k);txt=txt.split(e.st).join(' ')}});
  if(!who.length){var base=String(x.p).split('/').pop().replace(/\.md$/,'');msgs.forEach(function(m){if(m.t>=now-20*60000&&sk[m.f]&&!used[m.f]&&who.indexOf(m.f)<0&&(m.x.indexOf(base)>=0||(x.title&&m.x.indexOf(x.title)>=0)))who.push(m.f)})}
  who=who.slice(0,cap);if(!who.length)return;var ri=out.meets.length;out.meets.push({room:ri,t:x.title,p:x.p,who:who});
  who.forEach(function(k,i){used[k]=1;out.meet[k]={room:ri,i:i,say:ofCut(lastSay(k,now-20*60000),7)}})});
 /* 대화: 같은 두 사람 사이 메시지가 10분 안에 이어지면 한 대화예요. 셋이 서로 주고받으면 회의실, 오래 주고받은 둘은 카페, 짧은 건 자리에서 메신저로 보내요 */
 var GAP=10*60000,cv={},since=now-GAP;
 msgs.filter(function(m){return m.k==='p'&&m.t>=now-3*3600000&&m.id.charAt(0)!=='r'&&sk[m.f]&&sk[m.o]&&m.f!==m.o}).sort(function(x,y){return x.t-y.t}).forEach(function(m){var a=m.f<m.o?m.f:m.o,b=m.f<m.o?m.o:m.f,c=cv[a+'|'+b];
  if(!c||m.t-c.t1>GAP)c=cv[a+'|'+b]={a:a,b:b,n:0,ab:0,ba:0,t0:m.t,t1:m.t};c.n++;c.t1=m.t;if(m.f===a)c.ab++;else c.ba++});
 var act=Object.keys(cv).map(function(k){return cv[k]}).filter(function(c){return c.t1>=since}),two={},deg={};
 act.forEach(function(c){if(c.ab&&c.ba){two[c.a+'|'+c.b]=c;deg[c.a]=(deg[c.a]||0)+c.n;deg[c.b]=(deg[c.b]||0)+c.n}});
 function ed(x,y){return two[x<y?x+'|'+y:y+'|'+x]}
 var nodes=Object.keys(deg).filter(function(k){return !used[k]}).sort(),tri=[];
 for(var i1=0;i1<nodes.length;i1++)for(var i2=i1+1;i2<nodes.length;i2++)if(ed(nodes[i1],nodes[i2]))for(var i3=i2+1;i3<nodes.length;i3++)if(ed(nodes[i1],nodes[i3])&&ed(nodes[i2],nodes[i3]))tri.push([nodes[i1],nodes[i2],nodes[i3]]);
 var gid=tri.map(function(_,i){return i});function root(i){while(gid[i]!==i)i=gid[i]=gid[gid[i]];return i}
 tri.forEach(function(t,i){tri.forEach(function(u,j){if(j>i&&t.filter(function(x){return u.indexOf(x)>=0}).length>=2)gid[root(j)]=root(i)})});
 var grp={};tri.forEach(function(t,i){var r=root(i);grp[r]=grp[r]||{};t.forEach(function(x){grp[r][x]=1})});
 Object.keys(grp).map(function(r){return Object.keys(grp[r]).sort(function(x,y){return deg[y]-deg[x]||(x<y?-1:1)})}).sort(function(x,y){return y.length-x.length}).forEach(function(g){
  if(out.meets.length>=2)return;var cap=out.meets.length?4:5,who=g.filter(function(k){return !used[k]}).slice(0,cap);if(who.length<3)return;var ri=out.meets.length;out.meets.push({room:ri,t:'여럿이 대화 중',p:'',who:who,talk:1});
  who.forEach(function(k,i){used[k]=1;out.meet[k]={room:ri,i:i,say:ofCut(lastSay(k,since),7)}})});
 act.filter(function(c){return c.n>=6&&c.ab>=2&&c.ba>=2&&c.t1-c.t0>=GAP}).sort(function(x,y){return y.n-x.n||(x.a+x.b<y.a+y.b?-1:1)}).forEach(function(e){
  if(out.pairs.length>=3||used[e.a]||used[e.b])return;used[e.a]=used[e.b]=1;var ti=out.pairs.length;out.pairs.push(e);
  out.cafe[e.a]={tb:ti,side:0,say:ofCut(lastSay(e.a,e.t0,e.b),7)};out.cafe[e.b]={tb:ti,side:1,say:ofCut(lastSay(e.b,e.t0,e.a),7)}});
 out.msg={};act.forEach(function(c){[c.a,c.b].forEach(function(k){if(!used[k])out.msg[k]=1})});
 var wq={};function addQ(k,t,say){if(!sk[k]||used[k]||!say)return;var q=wq[k];if(!q||t<q.t)wq[k]={k:k,t:t,say:say}}
 ((d.board&&d.board.cards)||[]).forEach(function(c){if(c.col!=='확인 대기')return;var ts=(c.said||[]).map(function(id){var m=S.byId&&S.byId[id];return m?m.t:0}).filter(Boolean),t=ts.length?Math.min.apply(null,ts):now;
  (c.owners||[]).forEach(function(k){addQ(k,t,ofCut(c.no+'번 '+ofMask(String(c.quote||'').replace(/["“”]/g,'')),11))})});
 var la={},lc={};msgs.forEach(function(m){if(m.k==='a'&&m.id.charAt(0)!=='r'&&(!la[m.f]||m.t>la[m.f].t))la[m.f]=m;if(m.k==='c'&&(!lc[m.o]||m.t>lc[m.o]))lc[m.o]=m.t});
 Object.keys(la).forEach(function(k){var m=la[k],x=ofMask(m.x);if(m.t>(lc[k]||0)&&/(\?|？|까요|나요|할까|될까|주세요)\s*[.!]?\s*$/.test(x))addQ(k,m.t,ofCut(x,11))});
 var all=Object.keys(wq).map(function(k){return wq[k]}).sort(function(a,b){return a.t-b.t||(a.k<b.k?-1:1)}),free=all.filter(function(q){return ofState(sk[q.k]).pl!=='desk'});
 out.queue=free.slice(0,5);out.qn=all.length-out.queue.length;return out}
function ofSay(cx,y,s){var w=ofTW(s,3.2)+5,x=cx-w/2;return{w:w,x:x,h:ofR(x,y,w,7,CRM,ofK(.5)+' rx="3.4"')+ofPoly((cx-1.6)+','+(y+6.7)+' '+(cx+1.6)+','+(y+6.7)+' '+cx+','+(y+9),CRM,ofK(.5))+ofR(cx-1.5,y+6.2,3,.9,CRM)+ofT(cx,y+5.1,s,3.2,OL)}}
function ofTok(n){n=+n||0;return n>=1e8?(n/1e8).toFixed(1)+'억':(n>=1e4?(n/1e4).toFixed(1)+'만':''+n)}
/* 문 이름표는 문 위에 달아요 */
function ofDoor(x,yb,name){var K=ofK(.6),w=ofTW(name,2.9)+5;return ofR(x,yb-26,16,26,WOOD,K+' rx="1"')+ofR(x+2.4,yb-23.6,11.2,9,'#BFE4FF',ofK(.4)+' rx="1"')+ofR(x+3.6,yb-22.4,1,4,'#E8F4FF')+ofR(x+5.4,yb-22.4,.7,2.6,'#E8F4FF')+ofR(x+2.4,yb-12,11.2,10.6,'#A8754F',' opacity=".35" rx=".6"')+ofR(x+11.2,yb-8,1.8,1.8,'#FFE394',ofK(.4)+' rx=".9"')+ofR(x+8-w/2,yb-31.4,w,5,CRM,ofK(.4)+' rx="2.5"')+ofT(x+8,yb-27.8,name,2.9,OL)}
function ofWallV(x,y,h){return ofR(x,y,4,h,'#F3E2CC',ofK(.5))+ofR(x+1.2,y,.8,h,'#FFF6E6')}
/* 직원 수(대표 정의) — 출근부와 같은 gw/attend.js 의 gwWorkers 값을 그대로 써요. gw 가 없을 때만 아래로 셈해요. 오늘 일한 직원 = 오늘 한 번이라도 일한 에이전트 전체(팀장 세션 + 팀원 + 외주 작업 1건당 1명), 지금 일하는 직원 = 지금 일하고 있는 에이전트. 화면마다 이 함수 값을 같이 써요 */
function staffCount(){var d=S.d,tk=ofDay(d.now),now=0,today=0;
 if(typeof gwWorkers==='function'){var a0=new Date(d.now);a0.setHours(0,0,0,0);var w=gwWorkers(a0.getTime(),a0.getTime()+864e5);return{now:w.nowTotal,today:w.total==null?w.nowTotal:w.total}}
 (d.sessions||[]).forEach(function(s){var b=isBusy(s);if(b)now++;if(b||(s.last&&ofDay(s.last)===tk)||((s.use||{})[tk]))today++;
  (s.team||[]).forEach(function(a){if(a.run){now++;today++}else if(a.t&&ofDay(a.t)===tk)today++})});
 (d.vendors||[]).forEach(function(v){(v.jobs||[]).forEach(function(j){if(j.state==='일하는 중'){now++;today++}else if(ofDay(j.end||j.t)===tk)today++})});
 return{now:now,today:today}}
function ofDone(){var d=S.d,tk=ofDay(d.now),a=0,b=0;d.sessions.forEach(function(s){s.team.forEach(function(m){if(!m.run&&m.t&&ofDay(m.t)===tk)a++})});
 (d.vendors||[]).forEach(function(v){(v.jobs||[]).forEach(function(j){if(j.state==='완료'&&ofDay(j.end||j.t)===tk)b++})});var n=a+b;return{a:a,b:b,n:n,st:n===0?'씨앗':(n<10?'새싹':(n<30?'자라는 중':'수확'))}}
/* 스마트 화분(탁상형): 잎은 오늘 끝낸 일 5건마다 한 장씩, 최대 다섯 장 자라요 */
function ofPot(cx,by,s,night){var dn=ofDone(),n=Math.min(5,Math.ceil(dn.n/5)),K=ofK(.45),LED=night?'#C9B8FF':'#FF9FD8',G=['#8FD18A','#6DBA6A','#A8DE96','#7CC777','#9AD38B'],LV=[[-1.8,-4.6],[1.6,-4.8],[0,-6.2],[-2.6,-3.4],[2.6,-3.4]],h='';
 h+=ofR(-4.4,-2.2,8.8,2.2,CRM,K+' rx=".6"')+ofC(-3,-1.1,.55,'#9FDCC9')+ofR(-3.2,-3.2,6.4,1.2,'#9A6A48',' rx=".4"');
 for(var i=0;i<n;i++)h+=ofC(LV[i][0],LV[i][1],1.7,G[i],ofK(.3));if(!n)h+=ofC(0,-3.6,.7,'#6DBA6A');
 h+=ofR(-3.8,-8.6,7.6,6.8,'#E8F4FF',' opacity=".45" stroke="'+OL+'" stroke-width=".3" rx="3.2"')+ofR(-2.6,-7.6,.6,2.4,'#FFFFFF',' opacity=".8"');
 h+=ofR(3.9,-11.4,.7,9.4,'#D8D2CC')+ofR(-4.6,-12.2,9.2,1.7,'#FFFDF8',K+' rx=".7"')+ofR(-4,-10.6,8,.8,LED)+ofR(-4,-9.8,8,1.6,LED,' opacity=".25"');
 return '<g transform="translate('+cx+','+by+') scale('+s+')">'+h+'</g>'}
/* 일반 큰 화분(테라코타): 벽·창 아래·구석에만 둬요 */
function ofLeaf(cx,by,s){var K=ofK(.4),h=ofR(-4,-7,8,7,'#E0805A',K+' rx="1"')+ofR(-4.6,-8,9.2,2,'#E89A75',K+' rx=".8"');
 [[-5,-17,'#7BC47F',-24],[3,-18,'#5FA35A',22],[-1,-21,'#9AD38B',-4],[-6,-12,'#6DB36A',-40],[5,-12,'#7BC47F',38]].forEach(function(l){h+='<g transform="translate('+l[0]+','+l[1]+') rotate('+l[3]+')">'+ofR(-1.6,-4.5,3.2,10,l[2],K+' rx="1.6"')+ofR(-.2,-3.5,.4,8,'#5A9A55')+'</g>'});
 return '<g transform="translate('+cx+','+by+') scale('+s+')" shape-rendering="geometricPrecision">'+h+'</g>'}
function ofSky(night){var h='',s1=night?'#2E3566':'#BFE4FF',s2=night?'#454C85':'#E3F3FF',bx=0,bi=0;
 h+=ofR(0,10,OFW,56,s2)+ofR(0,10,OFW,24,s1);
 if(night){h+=ofC(602,22,4.2,'#FFE9A8')+ofC(604.4,20.6,3.6,s1);[[120,16],[330,22],[470,14],[700,20],[60,28],[260,14]].forEach(function(p){h+=ofR(p[0],p[1],1,1,'#FFF6E6')})}
 else{h+=ofC(602,20,5,'#FFF3C4');[[140,18],[420,26],[660,16]].forEach(function(p){h+=ofR(p[0],p[1],20,4.6,'#FFFFFF',' opacity=".85" rx="2.3"')+ofR(p[0]+5,p[1]-3,10,5,'#FFFFFF',' opacity=".85" rx="2.5"')})}
 var BC=night?['#3B4275','#4A4F8C','#363C6E','#525894']:['#CFE3F7','#D9D1F2','#BFD8F0','#E6DDF7'];
 while(bx<OFW){var bw=16+((bi*37)%22),bh=16+((bi*53)%30),by=66-bh,c=BC[bi%4];h+=ofR(bx,by,bw,bh+2,c,ofK(.4)+' rx="1"');if(bi%4===1)h+=ofR(bx+bw/2-.5,by-5,1,5,c,ofK(.3));
  for(var r=by+3;r<62;r+=5)for(var cc=bx+2.4;cc<bx+bw-3;cc+=4)if((bi*7+r*3+Math.round(cc))%(night?5:4)===0)h+=ofR(cc,r,1.8,1.8,night?'#FFE394':'#FFFFFF',night?'':' opacity=".75"');bx+=bw+3;bi++}
 return h}
/* TV 채널: 목록은 OF_CFG.srvTv · OF_CFG.cafeTv 에서 읽고, 채널마다 tvSec 초씩 돌고 사이에 지지직 0.4초가 나와요 */
function ofTvCh(id,list,x,y,w,hh){var sec=ofCfg().tvSec||8,P2=sec+.4,N=list.length,T=(N*P2).toFixed(2),pct=(sec/(N*P2)*100).toFixed(2),out='<style>@keyframes ofCh'+id+'{0%{opacity:1}'+pct+'%,100%{opacity:0}}</style>';
 list.forEach(function(s,i){out+='<g class="of-ch'+(i?'':' of-ch0')+'" data-i="'+i+'" style="animation:ofCh'+id+' '+T+'s steps(1) infinite;animation-delay:'+(i?(-(N-i)*P2).toFixed(2):0)+'s">'+s+'</g>'});
 return out+'<g class="of-static" style="animation-duration:'+P2+'s">'+ofR(x,y,w,hh,'url(#of-noise)')+'</g>'}
function ofTvFrame(x,y,w,hh){return ofR(x+w*.2,y-3,.8,3,OL)+ofR(x+w*.8-.8,y-3,.8,3,OL)+ofR(x,y,w,hh,'#4E4A5A',ofK(.7)+' rx="1.4"')+ofR(x+1.6,y+1.6,w-3.2,hh-3.2,'#6A6578',' rx=".8"')+ofR(x+w-5,y+.6,3,1.4,'#FF8A80')}
function ofTvCap(x,y,w,hh,s,bg){var fs=ofFit(s,3,w-6);return ofR(x,y+hh-6.4,w,6.4,bg||'#4A4458',' opacity=".92"')+ofT(x+w/2,y+hh-2.2,s,fs,CRM)}
function ofTvTag(x,y,s){var w=ofTW(s,2.8)+4.6;return ofR(x+2,y+2,w,5,CRM,ofK(.4)+' rx="2.5"')+ofT(x+2+w/2,y+5.7,s,2.8,OL)}
function ofTvScene(c,x,y,w,hh){var K=ofK(.5),cx=x+w/2,h='',k=c.k;
 if(k==='turing'){h+=ofR(x,y,w,hh,'#FFF6E6')+ofR(cx-34,y+7,32,17,'#6CBFA4',ofK(.7))+ofR(cx-34,y+24,32,1.4,WOOD)+ofT(cx-18,y+21,'?',13,CRM)+ofR(cx+18.4,y+4,.8,3,OL)+ofC(cx+18.8,y+3.6,.9,'#FF8A80')+ofR(cx+14,y+7,10,6.4,'#BFE4FF',K)+ofR(cx+16,y+9,2,2,OL)+ofR(cx+20,y+9,2,2,OL)+ofR(cx+15,y+14,8,6.4,'#BFE4FF',K)+ofR(cx+16.6,y+16,4.8,1.2,OL)}
 else if(k==='chess'){h+=ofR(x,y,w,hh,'#D9D1F2');var bx=cx-34,by=y+6;h+=ofR(bx-.6,by-.6,21.2,19.4,CRM,ofK(.7));for(var i=0;i<5;i++)for(var j=0;j<4;j++)if((i+j)%2)h+=ofR(bx+i*4.1,by+j*4.6,4.1,4.6,'#C9A15A');h+=ofR(bx+8,by-3.4,4,2.6,OL)+ofR(bx+7,by-1.4,6,1,OL);
  h+=ofR(cx+4,y+7,26,14,'#BFE4FF',ofK(.8))+ofR(cx+15.6,y+21,3,2.4,'#5A5F78')+ofR(cx+12,y+23,10,1.4,'#5A5F78')+ofR(cx+5,y+4.4,24,1.4,'#FFE394');for(var q=0;q<4;q++)h+=ofR(cx+6+q*6.6,y+2,2,2.6,'#FFE394')}
 else if(k==='quiz'){h+=ofR(x,y,w,hh,'#BFE4FF')+ofR(x,y+19,w,hh-19,WOOD)+ofR(x,y+19,w,.6,OL)+ofR(cx-34,y+12.6,22,6.4,'#D8CCC0',K)+ofC(cx-23,y+11.6,5,'#FF8A80',K)+ofT(cx-23,y+13.6,'Q',4.4,CRM)+ofR(cx+10,y+3,16,8,'#FFE394',K+' rx="1.6"')+ofR(cx+7.6,y+4,2.4,4.4,'#5A4646')+ofR(cx+26,y+4,2.4,4.4,'#5A4646')+ofR(cx+16.4,y+11,3.2,4,'#FFE394',K)+ofR(cx+12.6,y+15,11,4,'#9A6A48',K)+ofR(cx+12,y+4.4,1,2,'#FFFFFF')}
 else if(k==='go'){h+=ofR(x,y,w,hh,'#9FDCC9');var gx=cx-37,gy=y+5.4,G=4;h+=ofR(gx,gy,20,20,'#E2B36A',ofK(.7));for(var g=0;g<5;g++)h+=ofR(gx+2+g*G,gy+2,.4,16,'#A8754F')+ofR(gx+2,gy+2+g*G,16,.4,'#A8754F');
  [[0,1,1],[2,0,1],[1,2,0],[3,2,1],[2,3,0],[4,1,0],[0,3,1],[3,4,1],[1,4,0]].forEach(function(s){h+=ofC(gx+2+s[0]*G,gy+2+s[1]*G,1.6,s[2]?'#3A3434':'#FFFDF8',ofK(.35))});
  h+=ofC(gx+2+4*G,gy+2+3*G,1.9,'#3A3434',ofK(.35))+'<g class="of-spark">'+ofR(gx+17.6,gy+11.4,.9,3.6,'#FFE394')+ofR(gx+16.2,gy+12.8,3.6,.9,'#FFE394')+'</g>'+ofT(gx+22,gy-.8,'제2국 37수',2.2,OL);
  h+=ofR(cx-4,y+3,24,10,'#FFFFFF',K)+ofPoly((cx+1)+','+(y+12.8)+' '+(cx+5)+','+(y+12.8)+' '+(cx+2)+','+(y+15.6),'#FFFFFF',K)+ofR(cx+7.1,y+4.6,1.8,4.6,'#FF8A80')+ofR(cx+7.1,y+10,1.8,1.6,'#FF8A80');
  h+=ofC(cx+6,y+20.4,3.4,'#3A3434',ofK(.4))+ofT(cx+6,y+21.4,'AI',2.4,CRM)+ofC(cx+18,y+20.4,3.4,'#FFFDF8',ofK(.4))+ofT(cx+18,y+21.2,'사람',1.9,OL)}
 else if(k==='fold'){h+=ofR(x,y,w,hh,'#FFF6E6');var pts=[[cx-34,y+14],[cx-25,y+5],[cx-14,y+21],[cx-3,y+5],[cx+8,y+21],[cx+19,y+5],[cx+30,y+15]];
  for(var p=0;p<pts.length-1;p++)h+='<line x1="'+pts[p][0]+'" y1="'+pts[p][1]+'" x2="'+pts[p+1][0]+'" y2="'+pts[p+1][1]+'" stroke="'+OL+'" stroke-width="3.6" stroke-linecap="round" shape-rendering="auto"/><line x1="'+pts[p][0]+'" y1="'+pts[p][1]+'" x2="'+pts[p+1][0]+'" y2="'+pts[p+1][1]+'" stroke="'+(p%2?'#FFD0DC':'#B9AEE6')+'" stroke-width="2.4" stroke-linecap="round" shape-rendering="auto"/>';
  h+=ofC(pts[0][0],pts[0][1],1.8,'#FFE394',K)+ofC(pts[6][0],pts[6][1],1.8,'#FFE394',K)}
 else{h+=ofR(x,y,w,hh,'#9FDCC9')+ofR(cx-14,y+2,28,hh-9,'#FFFFFF',ofK(.6)+' rx="1"')+ofR(cx-11.6,y+4.6,13,3.8,'#BFE4FF',K)+ofR(cx-2,y+10,13,3.8,'#FFD0DC',K)+ofR(cx-11.6,y+15.4,10,3.6,'#BFE4FF',K);for(var dd=0;dd<3;dd++)h+=ofR(cx-9.4+dd*2.6,y+16.6,1.4,1.4,OL)}
 return h+ofTvTag(x,y,c.y||c.t)+ofTvCap(x,y,w,hh,c.s,k==='go'?'#3E5A4C':'')}
function ofTvCafe(x,y,w,hh){var O=S.d.office,cf=ofCfg(),cols=O.board.cols.slice(0,4),done=0,list=[];O.board.cols.forEach(function(c){if(c[0]==='완료')done=c[1]});
 function company(t){var h=ofR(x,y,w,hh,'#D9D1F2')+ofR(x+5,y+5,w-10,hh-12,CRM,ofK(.6)),mx=1;cols.forEach(function(c){mx=Math.max(mx,+c[1]||0)});var BC=['#BFE4FF','#FFD0DC','#8FD18A','#FFE394'],bw=(w-16)/cols.length;
  h+=ofR(x+7,y+hh-11,w-14,.8,OL);cols.forEach(function(c,i){var bh=Math.max(1,(+c[1]||0)/mx*12),bx=x+8+i*bw+bw*.18;h+=ofR(bx,y+hh-11-bh,bw*.64,bh,BC[i%4],ofK(.45))+ofT(bx+bw*.32,y+hh-12.4-bh,''+c[1],2.6,OL)+ofT(bx+bw*.32,y+hh-8.4,c[0],1.9,OL)});
  return h+ofTvTag(x,y,t.t)+ofTvCap(x,y,w,hh,'대표 지시 '+done+'건을 끝냈어요')}
 function ad(n,t){var fb=ofR(x,y,w,hh,'#D9D1F2')+ofLogo(x+w/2-18,y+6,10)+ofT(x+w/2+5,y+13.4,cf.co,ofFit(cf.co,4.4,30),OL)+ofT(x+w/2,y+22,cf.slogan,ofFit(cf.slogan,3,w-8),OL);
  return (n?fb+'<image href="'+esc(/^(data:|https?:|\/)/.test(n)?n:'/tvimg/'+n)+'" x="'+x+'" y="'+y+'" width="'+w+'" height="'+hh+'" preserveAspectRatio="xMidYMid slice"/>':fb)+ofTvTag(x,y,t.t)}
 function cat(t){return ofR(x,y,w,hh,'#BFE4FF')+ofR(x,y+19,w,hh-19,WOOD)+ofR(x+w/2-16,y+13,32,7,'#FFD0DC',ofK(.6)+' rx="2"')+'<g shape-rendering="geometricPrecision">'+ofC(x+w/2-3,y+12.6,6,'#F6B26B',ofK(.6))+ofC(x+w/2+5.4,y+13,4.2,'#F6B26B',ofK(.6))+ofPoly((x+w/2+2.6)+','+(y+9.6)+' '+(x+w/2+3.6)+','+(y+7.4)+' '+(x+w/2+5)+','+(y+9.2),'#F6B26B',ofK(.4))+ofPoly((x+w/2+6.4)+','+(y+9.2)+' '+(x+w/2+7.6)+','+(y+7.4)+' '+(x+w/2+8.4)+','+(y+9.8),'#F6B26B',ofK(.4))+'</g>'+ofR(x+w/2+3.6,y+13,1.6,.5,OL)+ofR(x+w/2+6.4,y+13,1.6,.5,OL)+'<g class="of-zz">'+ofT(x+w/2+14,y+9,'z',3.4,'#8E7CC3')+ofT(x+w/2+18,y+6,'Z',4.2,'#8E7CC3')+'</g>'+ofTvTag(x,y,t.t)+ofTvCap(x,y,w,hh,t.s||t.t)}
 cf.cafeTv.forEach(function(t){if(t.k==='company')list.push(company(t));else if(t.k==='ad'){var im=(O.tv||[]).slice(0,4),M=im.length,P2=(cf.tvSec||8)+.4;if(M<2)list.push(ad(im[0]||'',t));else list.push('<style>@keyframes ofAd'+M+'{0%{opacity:1}'+(100/M).toFixed(2)+'%,100%{opacity:0}}</style>'+im.map(function(n,j){return '<g class="of-ad" data-j="'+j+'" style="animation:ofAd'+M+' '+P2+'s steps(1) infinite;animation-delay:'+(j?(-(M-j)*P2/M).toFixed(2):0)+'s">'+ad(n,t)+'</g>'}).join(''))}else if(t.k==='cat')list.push(cat(t));else if(t.k==='video')list.push(ofR(x,y,w,hh,'#1F1A24')+'<foreignObject x="'+x+'" y="'+y+'" width="'+w+'" height="'+hh+'"><video xmlns="http://www.w3.org/1999/xhtml" src="'+esc(t.u)+'" muted="" loop="" autoplay="" playsinline="" style="width:100%;height:100%;object-fit:cover;display:block"></video></foreignObject>'+ofTvTag(x,y,t.t))});
 return ofTvCh('c',list,x,y,w,hh)}
function ofTvSrv(x,y,w,hh){return ofTvCh('s',ofCfg().srvTv.map(function(c){return ofTvScene(c,x,y,w,hh)}),x,y,w,hh)}
/* 조직도: 나무 액자 안 작은 나무 그림. 이름은 마우스를 올리면 알 수 있어요 */
function ofOrgTree(x,y,w,h){var o=S.d.org,s=ofR(x,y,w,h,WOOD,ofK(.6)+' rx="1"')+ofR(x+1.8,y+1.8,w-3.6,h-3.6,CRM,ofK(.35));if(!o)return s;
 var lanes=o.root.kids,cx=x+w/2,ly=y+h*.55,n=lanes.length,gap=(w-10)/Math.max(1,n);s+=ofC(cx,y+5.4,2.2,'#FFE394',ofK(.4))+ofR(cx-.25,y+7.6,.5,ly-y-9.6,OL);
 if(n>1)s+=ofR(x+5+gap/2,ly-2,gap*(n-1),.5,OL);
 lanes.forEach(function(l,i){var lx=x+5+gap*(i+.5),m=Math.min(4,ofFlat(l).length),ss=sessOf(l.key),on=ss&&isBusy(ss);s+=ofR(lx-.25,ly-2,.5,2,OL)+ofC(lx,ly+1.4,2,ofCol(l.key),ofK(.4)+(on?'':''));
  for(var j=0;j<m;j++)s+=ofC(lx-(m-1)*1.1+j*2.2,ly+5.6,.8,ofShade(ofCol(l.key),.35),ofK(.25))});
 return s}
function ofHunLines(){var O=S.d.office,out=[];if(O)O.hunhwa.forEach(function(c){c.lines.forEach(function(l){out.push({t:l,no:c.no})})});return out}
var OF_HY=[83.4,86.6];
function ofTopic(t){var w=String(ofMask(t||'')).replace(/[^\uAC00-\uD7A3A-Za-z0-9 ]/g,' ').trim().split(/\s+/).filter(function(x){return /[\uAC00-\uD7A3]/.test(x)&&!/회의|회의록/.test(x)});var t=w.length?w[w.length-1]:'';return t.length<=6?t:''}
function ofCat(x,y){var K=ofK(.5);return '<g shape-rendering="geometricPrecision">'+ofR(x+2,y-2.6,5,1.6,'#F6B26B',ofK(.4)+' rx=".8"')+ofR(x-3.6,y-6.4,7.2,6.4,'#F6B26B',K+' rx="3"')+ofC(x,y-8.8,2.9,'#F6B26B',K)+ofPoly((x-2.6)+','+(y-10)+' '+(x-2.2)+','+(y-12.6)+' '+(x-.6)+','+(y-11.2),'#F6B26B',ofK(.4))+ofPoly((x+.6)+','+(y-11.2)+' '+(x+2.2)+','+(y-12.6)+' '+(x+2.6)+','+(y-10),'#F6B26B',ofK(.4))+ofR(x-1.4,y-9.2,.7,.9,OL)+ofR(x+.7,y-9.2,.7,.9,OL)+'</g>'}
function ofWord(q){var w=String(ofMask(String(q||'').replace(/["“”]/g,''))).split(/\s+/).map(function(x){return x.replace(/[^\uAC00-\uD7A3A-Za-z0-9·]/g,'')}).filter(function(x){return /[\uAC00-\uD7A3]/.test(x)}),out='';for(var i=0;i<w.length;i++){var nx=out?out+' '+w[i]:w[i];if(nx.length>6)break;out=nx}return out||(w[0]||'').slice(0,5)}
function officeHtml(){var d=S.d,O=d.office;if(!O)return empty('사무실을 그릴 자료를 읽지 못했어요.');
 OFA={};var cf=ofCfg(),RM=cf.rooms,L=ofLayout(),plan=ofPlan(),night=ofNight(),now=d.now,nd=new Date(now),h='',hit='',hit0='',i,j,KK=ofK(.6),K5=ofK(.5),LT=[],dn=ofDone(),tk=ofDay(now),nBub=0;
 function lamp(x,y,r){LT.push([x,y,r])}
 var svgh='<svg class="of-svg" viewBox="0 0 '+OFW+' '+OFH+'" shape-rendering="crispEdges" data-act="ofbg" aria-label="사무실">';
 function planks(x,y,w,hh,c,l){var s=ofR(x,y,w,hh,c);for(var q=0;q*8<hh;q++){s+=ofR(x,y+q*8,w,.6,l);for(var e=((q%2)*24);e<w;e+=48)s+=ofR(x+e,y+q*8,.6,8,l)}return s}
 /* 천장 · 창 · 벽 */
 h+=ofR(0,0,OFW,10,CRM)+ofR(0,9.4,OFW,.6,OL)+ofSky(night);
 for(var mx=0;mx<=OFW;mx+=64)h+=ofR(mx-1.4,10,2.8,56,WOOD,ofK(.4));
 h+=ofR(0,10,OFW,1.4,WOOD)+ofR(0,64.6,OFW,4.6,'#E9C9A0',K5)+ofR(0,69.2,OFW,30.8,'#FBE9D3')+ofR(0,69.2,OFW,.6,OL)+ofR(0,97.6,OFW,2.4,'#E9C9A0',ofK(.4));
 [[124,'#E0805A'],[298,'#E0805A'],[466,'#E0805A'],[598,'#E0805A']].forEach(function(p){h+=ofLeaf(p[0],65,.42)});
 /* 지금 몇 명 일하는지 알려 주는 간판 */
 var restN=0,mateRun=0,SC=staffCount();d.sessions.forEach(function(s){var p2=ofState(s).pl;if(p2==='lounge'||p2==='nap')restN++;s.team.forEach(function(a){if(a.run)mateRun++})});
 var bt=cf.title+' · 지금 '+SC.now+'명 일하는 중 · '+restN+'명 쉬는 중',bw=ofTW(bt,4.4)+12,bx0=380-bw/2;
 h+=ofR(bx0+10,9.4,.6,4,OL)+ofR(bx0+bw-10.6,9.4,.6,4,OL)+ofR(bx0,13,bw,8.6,CRM,KK+' rx="4.3"')+ofT(380,19.3,bt,4.4,OL);
 hit0+=ofHit('go:sessions',bt+' · 오늘 일한 직원 '+SC.today+'명',bx0,13,bw,8.6);
 /* 왼쪽 복도 벽: 조직도 액자 */
 h+=ofOrgTree(6,72,40,24);hit0+=ofHit('org',cf.wall.org,4,70,44,28);
 /* 대표 방 벽: 훈화 액자 · 벽걸이 달력 · 둥근 시계 */
 var hl=ofHunLines(),cur=hl.length?hl[S.of.hi%hl.length]:null,wl=cur?ofWrap(cur.t,18,2):[];
 h+=ofR(60,71.4,90,26,WOOD,KK+' rx="1"')+ofR(62,73.4,86,22,CRM,ofK(.35))+ofT(105,78.6,cf.wall.hun,3.1,WOODD,' class="of-serif" letter-spacing=".8"');
 h+=ofT(105,wl.length>1?OF_HY[0]:OF_HY[1],wl[0]||(hl.length?'':'아직 적힌 원칙이 없어요'),3.9,OL,' id="of-hun1" class="of-serif"')+ofT(105,OF_HY[0]+4.6,wl[1]||'',3.9,OL,' id="of-hun2" class="of-serif"')+ofT(105,93.8,cur?'대표 지시사항 '+cur.no+'번':'',2.3,'#8B7B7B',' id="of-hunn"');
 hit0+=ofHit('hun',cf.wall.hun,58,69,94,30);
 h+=ofR(156,73,26,24,CRM,KK+' rx="1"')+ofR(156,73,26,6.4,'#FFD0DC',KK+' rx="1"')+ofT(169,78,(nd.getMonth()+1)+'월',3.4,OL)+ofT(169,89.6,''+nd.getDate(),9,nd.getDay()===0?'#E0675F':OL)+ofT(169,94.8,'일월화수목금토'.charAt(nd.getDay())+'요일',2.4,'#8B7B7B');
 for(i=0;i<4;i++)h+=ofR(159.6+i*6,71,1.2,3.6,'#B9AEA6',ofK(.3)+' rx=".6"');
 hit0+=ofHit('cal','달력',154,69,30,30);
 var ck=new Date();h+=ofC(204,84,10.4,WOOD,KK)+ofC(204,84,8.8,CRM,ofK(.35));for(i=0;i<12;i++){var ang=i*Math.PI/6;h+=ofC((204+Math.sin(ang)*7.2).toFixed(2),(84-Math.cos(ang)*7.2).toFixed(2),i%3?.35:.6,OL)}
 h+='<g shape-rendering="auto"><line id="of-clh" x1="204" y1="84" x2="204" y2="79.4" stroke="'+OL+'" stroke-width="1" stroke-linecap="round" transform="rotate('+((ck.getHours()%12)*30+ck.getMinutes()*.5)+' 204 84)"/><line id="of-clm" x1="204" y1="84" x2="204" y2="77.2" stroke="'+OL+'" stroke-width=".7" stroke-linecap="round" transform="rotate('+(ck.getMinutes()*6)+' 204 84)"/></g>'+ofC(204,84,.8,'#E0675F');
 /* 회의실 벽 그림 · 휴게실 전구 줄 · 수면실 안내 */
 h+=ofR(268,74,30,20,WOOD,KK+' rx="1"')+ofR(270,76,26,16,'#E3F3FF')+ofPoly('270,92 279,82 287,88 291,85 296,92','#9FDCC9',ofK(.35))+ofC(290,80.4,2,'#FFE394');
 for(i=0;i<15;i++){var gx=346+i*12.4;h+=ofR(gx,74+(i%2)*1.4,12.4,.4,OL)+ofC(gx+6.2,77.4+(i%2)*1.4,1.5,['#FFD0DC','#FFE394','#9FDCC9','#BFE4FF'][i%4],ofK(.3));if(night)lamp(gx+6.2,77.4,3.4)}
 h+=ofTag(588,80,'조용히 쉬는 곳',3,'#D9D1F2');
 /* 로비 벽: 나무 벽판 · 로고 간판 · 우수사원 액자 · 비상구 · 유리문 */
 h+=ofR(640,10,76,90,'#DDB083',K5);for(i=0;i<9;i++)h+=ofR(643.4+i*8.4,10,.6,90,'#C9935F');
 h+=ofR(650,16,56,20,CRM,KK+' rx="2"')+ofLogo(654,20.6,10.6)+ofT(685.5,28.8,cf.sign,ofFit(cf.sign,5.4,38),OL);
 var best=ofBest();
 h+=ofR(648,42,62,55,WOOD,KK+' rx="1.4"')+ofR(650,44,58,51,'#FFF3DC',ofK(.35))+ofR(660,39.6,38,7,'#FFE394',KK+' rx="1"')+ofPoly('660,39.6 655.6,43.1 660,46.6','#F2C75C',ofK(.45))+ofPoly('698,39.6 702.4,43.1 698,46.6','#F2C75C',ofK(.45))+ofT(679,44.8,cf.wall.best,3.1,OL);
 [[0,679,20,24,52,'#FFE394'],[1,661,15,19,57,'#E6E4F0'],[2,697,15,19,57,'#F6C9A0']].forEach(function(f){var b=best[f[0]],cx=f[1],w=f[2],fh=f[3],fy=f[4];
  h+=ofR(cx-w/2,fy,w,fh,'#E9C9A0',K5+' rx=".8"')+ofR(cx-w/2+1.6,fy+1.6,w-3.2,fh-3.2,b?ofShade(ofCol(b.k),.72):'#F4EFE8');
  if(b){var sc=(fh-4)/24;h+='<g transform="translate('+(cx-6.5*sc).toFixed(2)+','+(fy+3.4).toFixed(2)+') scale('+sc.toFixed(3)+')">'+ofR(2,14.6,9,7.6,ofHood(b.k),ofK(.6)+' rx="2"')+ofR(5,15.6,.6,2.4,CRM)+ofR(7.4,15.6,.6,2.4,CRM)+'<g transform="translate(-1.95,-3.3) scale(1.3)">'+ofHead(b.k,0,0)+'</g></g>';
   h+=ofC(cx,fy+fh+2.8,2.7,f[5],ofK(.45))+ofT(cx,fy+fh+3.8,(f[0]+1)+'위',2,OL)+ofT(cx,fy+fh+9.8,ofDiv(ofRole(b.k)),ofFit(ofDiv(ofRole(b.k)),2.9,f[2]+2),OL)}
  else h+=ofT(cx,fy+fh/2+1,cfgv('office.award.empty','비어 있어요'),2,'#8B7B7B')});
 hit0+=ofHit('go:sessions',cf.wall.best+' (부서 현황)',648,38,62,60);
 h+=ofR(724,15,22,7,'#8FD18A',KK+' rx="1.6"')+ofBmp(['..#..','.###.','..#..','.#.#.'],727,16.4,CRM)+ofBmp(['...#.','#####','...#.'],736,17.4,CRM);
 h+=ofR(716,26,42,74,WOOD,KK+' rx="1"')+ofR(719,29,17,71,'#CFE9F7',ofK(.4))+ofR(738,29,17,71,'#CFE9F7',ofK(.4))+ofR(722,34,1.2,16,'#FFFFFF',' opacity=".85"')+ofR(724.6,32,1,9,'#FFFFFF',' opacity=".85"')+ofR(741,40,1.2,16,'#FFFFFF',' opacity=".85"')+ofR(743.6,38,1,9,'#FFFFFF',' opacity=".85"')+ofR(732.4,56,1.8,15,WOODD,ofK(.35)+' rx=".9"')+ofR(739.8,56,1.8,15,WOODD,ofK(.35)+' rx=".9"');
 /* 바닥 */
 h+=ofR(0,100,640,122,'#F3E6D3');
 h+=planks(56,100,170,68,'#E9CDA4','#DDBD92')+ofR(230,100,106,68,'#E6F0E8')+planks(340,100,196,68,'#ECC9A0','#DDB68A')+ofR(540,100,96,68,'#E8E1F5');
 h+=ofR(640,100,120,122,'#F5EDE0');for(i=0;i<46;i++)h+=ofR(642+(i*29)%116,102+(i*47)%118,1.2,1.2,['#FFD0DC','#BFE4FF','#9FDCC9','#FFE394'][i%4]);
 h+=ofR(0,213.4,640,.5,'#E6D3BA')+ofR(0,222,610,146,'#EFE7DC')+ofR(610,222,18,146,'#F3E6D3')+planks(628,222,132,146,'#DFC9A6','#D0B892')+ofR(0,368,OFW,14,'#F3E6D3')+ofR(0,374.6,OFW,.5,'#E6D3BA');
 h+=ofR(0,222,610,4.6,'#FBE9D3',K5)+ofR(0,222,610,1.4,'#E9C9A0');
 h+=planks(0,424,320,76,'#ECC9A0','#DDB68A')+ofR(324,424,256,76,'#D7DCE3');for(i=0;i<6;i++)h+=ofR(324,436+i*12.4,256,.6,'#BFDDF2');for(i=1;i<13;i++)h+=ofR(324+i*20,424,.6,76,'#BFDDF2');h+=ofR(584,424,176,76,'#E6F0E8');
 h+=ofR(720,100,34,3.6,'#9FDCC9',ofK(.4)+' rx="1"')+ofR(723,101.2,28,.5,'#7CC7B0');
 /* 로비: 게이트(문 바로 앞) · 안내 데스크 · 큰 화분 */
 h+=ofLeaf(645.6,134,.95)+ofLeaf(750,216,.95);
 h+=ofChair(674,90,'#FFD0DC')+ofR(666.6,96.4,10,7.6,CRM,K5+' rx=".9"')+ofR(667.4,97.2,8.4,5.8,night?'#FFE9A8':'#BFE4FF',' rx=".4"')+ofR(671,104,1.4,2.4,'#D8D2CC');lamp(671.6,100,8);
 h+=ofR(650,106,62,4,'#F2D7B0',KK+' rx=".8"')+ofR(652,110,58,22,WOOD,KK);for(i=1;i<10;i++)h+=ofR(652+i*5.8,110.6,.6,20.8,'#A8754F');h+=ofTag(681,116.6,RM.desk,3.2);
 h+=ofR(697.2,104.6,5.6,1.4,'#D8D2CC',ofK(.3)+' rx=".6"')+'<g shape-rendering="geometricPrecision">'+'<path d="M697.6 104.6a2.4 2.4 0 0 1 4.8 0z" fill="#FFE394" stroke="'+OL+'" stroke-width=".4"/>'+'</g>'+ofC(700,101.8,.6,OL);
 h+=ofR(655,101,3.4,5,'#BFE4FF',ofK(.35)+' rx=".8"')+ofC(656.7,100,1.6,'#FFD0DC',ofK(.3))+ofC(658.4,101.6,1.1,'#FFE394',ofK(.25));
 [716,735,754].forEach(function(px,gi){h+=ofR(px-2,104,4,20,'#ECE6DF',KK+' rx="1.4"')+ofC(px,107,1,'#7CE0B8',ofK(.3)+' class="of-blink'+(gi%2?' b':'')+'"');if(gi<2)h+=ofR(px+2.4,110.4,6.6,8.6,'#CFE9F7',' opacity=".85"'+ofK(.35)+' rx="1.2"')+ofR(px+10.6,110.4,6.6,8.6,'#CFE9F7',' opacity=".85"'+ofK(.35)+' rx="1.2"')});
 hit0+=ofHit('go:'+(GW.attend?'attend':'sessions'),'출입 게이트 (출근부)',646,96,114,40);
 /* 대표 방: 가죽 의자(대표 자리는 비워 둬요) · 책상 · 화이트보드 · 손님 소파 · 화분 */
 var LC='#9A5F3E',LCd='#7A4A30';
 h+=ofR(86,101.6,18,6,LC,KK+' rx="2.6"')+ofR(83,106,24,21,LC,KK+' rx="4"')+ofR(86,108.4,18,1,ofShade(LC,.3))+ofR(88,111,.6,12,LCd)+ofR(95,111,.6,12,LCd)+ofR(102,111,.6,12,LCd)+ofR(79.6,116,5,10,LCd,KK+' rx="2"')+ofR(105.4,116,5,10,LCd,KK+' rx="2"');
 h+=ofR(62,126.6,64,3.4,'#F2D7B0',KK+' rx=".8"')+ofR(64,130,60,19,WOOD,KK);for(i=1;i<6;i++)h+=ofR(64,130+i*3.2,60,.5,'#A8754F');
 h+=ofR(80,134,28,11.4,CRM,KK+' rx="1.4"')+ofPoly('84,142 84,137 87.4,139.4 90,136 92.6,139.4 96,137 96,142','#FFE394',ofK(.45))+ofT(101.4,141.6,cfgv('ceo.label','대표'),ofFit(cfgv('ceo.label','대표'),3.4,12),OL);
 h+=ofR(88,122.8,12,3.8,CRM,ofK(.4)+' rx=".6"')+ofT(94,125.8,cfgv('ceo.label','대표'),ofFit(cfgv('ceo.label','대표'),2.6,10),OL);
 h+=ofR(105,113.4,15,10,CRM,K5+' rx="1"')+ofR(106.2,114.6,12.6,7.6,night?'#FFE9A8':'#BFE4FF',' rx=".5"')+ofR(111.6,123.4,1.8,3.2,'#D8D2CC');if(night)lamp(112.5,118,14);
 h+=ofR(119.4,123,3,3.6,'#FFD0DC',ofK(.35)+' rx=".5"');
 var todayC=O.cal[tk]?O.cal[tk].c:0;for(i=0;i<Math.min(4,Math.ceil(todayC/40));i++)h+=ofR(100.6+(i%2)*.6,125.4-i*1.1,8,1.1,['#9FDCC9','#FFE394','#FFD0DC','#BFE4FF'][i],ofK(.3));
 h+=ofPot(72,126.6,1.15,night);hit0+=ofHit('p:0','스마트 화분 · 오늘 '+dn.n+'건 끝냈어요',64,110,16,17);
 hit0+=ofHit('ceo','대표 말씀',80,100,48,50);
 var cn={};O.board.cols.forEach(function(c){cn[c[0]]=c[1]});
 h+=ofR(143,136,1.6,12,'#B9AEA6')+ofR(204.4,136,1.6,12,'#B9AEA6')+ofR(139,147,10,1.6,'#B9AEA6',' rx=".8"')+ofR(200,147,10,1.6,'#B9AEA6',' rx=".8"')+ofC(140,150,1.4,OL)+ofC(148,150,1.4,OL)+ofC(201,150,1.4,OL)+ofC(209,150,1.4,OL);
 h+=ofR(138,102,74,34,'#FFFFFF',ofK(.7)+' rx="1.6"')+ofR(140,104,1.4,26,'#EEF6FB')+ofT(175,110.4,cf.wall.board,4.2,OL)+ofR(160,112.4,30,.6,'#FF8A80');
 [['하는 중','#5B8FD6'],['확인 대기','#E0675F'],['완료','#3FB3A3'],['받음','#8B7B7B']].forEach(function(q,qi){var ex=157+(qi%2)*36,ey=120+Math.floor(qi/2)*8.4;h+=ofC(ex-12,ey-1.3,1.1,q[1])+ofT(ex+1,ey,q[0]+' '+(cn[q[0]]||0),3.6,OL)});
 h+=ofR(150,136,50,2.4,'#E9E4DE',ofK(.4)+' rx=".6"')+ofR(156,134.4,6,1.6,'#FF8A80',' rx=".6"')+ofR(164,134.4,6,1.6,'#5B8FD6',' rx=".6"')+ofR(172,134.4,6,1.6,'#3FB3A3',' rx=".6"');
 hit0+=ofHit('go:ceo',cf.wall.board+' (대표 말씀)',136,100,78,52);
 h+=ofR(152,147,44,10,'#FFD0DC',KK+' rx="3.4"')+ofR(149,152,6,12,'#F2A7B9',KK+' rx="2.4"')+ofR(193,152,6,12,'#F2A7B9',KK+' rx="2.4"')+ofR(154,156,40,7,'#FFE0E8',KK+' rx="2"')+ofR(173.7,157,.6,5,'#F2A7B9')+ofR(156,163,2,3,WOODD)+ofR(190,163,2,3,WOODD)+ofR(157,149,9,5,'#FFF6E6',ofK(.4)+' rx="2"');
 h+=ofLeaf(217,166,.8);
 /* 회의실: 펜던트 조명 · 나무 테이블 · 의자에 앉아 회의해요 */
 var m0=plan.meets[0],MF=[240,262,284,306],MN=[241,264,287,310];
 [262,304].forEach(function(x){h+=ofR(x-.3,70,.6,30,OL)+ofPoly((x-5.4)+',104.6 '+(x-2.4)+',99.6 '+(x+2.4)+',99.6 '+(x+5.4)+',104.6','#FFE394',ofK(.45))+ofR(x-1.4,104.6,2.8,1,'#FFF3C4');lamp(x,112,16)});
 hit0+=ofHit('go:meet',RM.meet+(m0?' · '+m0.t:''),232,100,102,66);
 /* 휴게실: 맥주 카운터 · 안마의자 · 소파 · 오락기 · 러그 */
 h+=ofR(340,100,196,11,'#FBE9D3')+ofR(340,110,196,1.2,'#E3C9A8');
 h+=ofC(392,105,4,'#FFFDF8',ofK(.6))+ofR(391.7,102.2,.6,3,OL)+ofR(391.7,104.7,2.4,.6,OL);
 h+=ofR(343,126,26,2.4,'#B9AEA6',ofK(.4));for(i=0;i<6;i++)h+=ofR(345+i*4,126.4,.5,1.6,'#8F857E');
 h+=ofR(352,121,10,5,'#D8D2CC',KK)+ofR(342,116,30,5,'#E8E2DC',KK+' rx="1.5"');
 [[346,'#FF9F8A'],[356,'#FFE394'],[366,'#9FDCC9']].forEach(function(t){h+=ofR(t[0],121,2,3.4,'#B9AEA6',ofK(.4))+ofR(t[0]-.6,103,3.2,13.4,t[1],KK+' rx="1.4"')+ofR(t[0]-.1,104,1,5,'#FFFDF8',' opacity=".7"')});
 h+=ofR(371.4,118.6,6,8,'#FFC94D',KK+' rx=".8"')+ofR(372.4,120,1,5.4,'#FFE9A8')+ofR(370.6,116.4,7.6,3.4,'#FFFDF8',KK+' rx="1.6"')+ofR(373.6,119.4,1,2,'#FFFDF8');
 h+=ofR(338,127,42,4,'#F2D7B0',KK+' rx=".8"')+ofR(342,131,34,27,WOOD,KK);for(i=1;i<6;i++)h+=ofR(342,131+i*4.5,34,.6,'#A8754F');
 h+=ofR(342,158,34,1.4,WOODD,' opacity=".5"');
 [350,368].forEach(function(cx){h+=ofR(cx-.9,154,1.8,9.4,'#B9AEA6',ofK(.35))+ofR(cx-3.6,163,7.2,1.6,'#B9AEA6',ofK(.4)+' rx=".8"')+ofR(cx-4.6,151,9.2,3.4,'#FF9F8A',KK+' rx="1.7"')+ofR(cx-2.4,157.6,4.8,.8,'#B9AEA6')});
 h+=ofR(456,109,60,17,'#9FDCC9',KK+' rx="3"')+ofR(458,111,58,1,'#C2EADF')+ofR(457.6,113,8,7,'#FFE394',KK+' rx="2"')+ofR(506.4,113,8,7,'#FFD0DC',KK+' rx="2"');
 h+=ofR(456,152,60,14,'#FFD0DC',KK+' rx="7"')+ofR(460,154.4,52,9.2,'none',' stroke="#F2A7B9" stroke-width=".6" rx="4.6"');
 var catRare=Math.floor(Date.now()/60000)%12===0;
 if(!catRare)h+='<g transform="translate(10,0)">'+ofR(447,161,10,4,'#F6B26B',ofK(.5)+' rx="2"')+ofR(454.6,158.4,5.4,4.4,'#F6B26B',ofK(.5)+' rx="1.6"')+ofR(455,157.4,1.2,1.6,'#F6B26B',ofK(.4))+ofR(458.4,157.4,1.2,1.6,'#F6B26B',ofK(.4))+ofR(456,160.4,1,.6,OL)+ofR(458,160.4,1,.6,OL)+ofR(443.6,162.6,4,1.4,'#F6B26B',ofK(.4)+' rx=".7"')+'</g>';
 h+=ofR(470,160,15,5,'#B9AEE6',KK+' rx="2.4"');
 h+='<g transform="translate(1.2,0)">'+ofR(519,104,18,8,'#FFE394',KK+' rx="1.2"')+ofT(528,110,'GAME',4,'#E0675F',' class="of-blink"')+ofR(520,112,16,53,'#8E7CC3',KK)+ofR(520,112,2,53,'#A796D6');
 h+=ofPoly('520.6,114 535.4,114 533.4,127 522.6,127','#3D3340',KK)+ofR(523.8,115.4,8.4,10,'#BFE4FF')+ofBmp(['.#.#.','#####','#.#.#'],525.6,116.4,'#8E7CC3')+ofPoly('528,121.6 526.4,124.4 529.6,124.4','#FF8A80')+ofR(526.6,124.6,2.8,.6,'#FFE394');
 h+=ofR(518.4,128,19.2,6,'#D9D1F2',KK+' rx="1.2"')+ofR(522.4,125,.9,4,OL)+ofC(522.85,124.6,1.8,'#FF6B6B',ofK(.45))+ofC(528,131,1.2,'#FFE394',ofK(.4))+ofC(531.4,131,1.2,'#9FDCC9',ofK(.4))+ofC(529.7,129,1.2,'#FFD0DC',ofK(.4));
 h+=ofR(525,146,6,8,'#B3A6E0',ofK(.5))+ofR(527.4,148,1.2,3.4,OL)+'</g>';
 lamp(528,120,12);
 hit0+=ofHit('go:'+(GW.lounge?'lounge':'sessions'),RM.lounge,340,100,196,66);
 /* 수면실: 둥근 입구 캡슐 · 베개 · 이불 */
 var CAP=[];for(i=0;i<12;i++)CAP.push({x:542+(i%4)*24,y:101+Math.floor(i/4)*22});
 /* 칸막이(나무 난간 · 유리 · 크림 벽) · 문 */
 [[56,170],[230,106],[340,196],[540,96]].forEach(function(w){var x0=w[0],ww=w[1];h+=ofR(x0,172,ww,16,'#DCEEF8',' opacity=".75"')+ofR(x0+4,174,1,8,'#FFFFFF')+ofR(x0+6.4,174,.8,5,'#FFFFFF')+ofR(x0,188,ww,16,'#FBE9D3')+ofR(x0,168,ww,4,WOOD,ofK(.5))+ofR(x0,187.6,ww,.6,'#E3C9A8')+ofR(x0,204,ww,2,'#E9C9A0',ofK(.4));for(var px2=x0+34;px2<x0+ww-4;px2+=34)h+=ofR(px2,172,1,16,'#E3C9A8')});
 [52,226,336,536,636].forEach(function(x){h+=ofWallV(x,70,136)});
 h+=ofDoor(206,206,RM.ceo)+ofDoor(316,206,RM.meet)+ofDoor(344,206,RM.lounge)+ofDoor(618,206,RM.nap);
 if(m0)h+=ofTag(276,178,'회의 중',3.4,'#FF8A80');
 /* 입구 쪽 복도 화분 */
 h+=ofLeaf(14,108,.6);
 /* 업무 공간: 카펫 · 부서 사이 낮은 화단 · 천장에 단 부서 간판 */
 var CARPET=['#E8E6EE','#E5ECE7','#EEE7E0','#E8E4EE','#E3EBEC'],cEnd=0;
 L.carpets.forEach(function(c,ci){var cc=CARPET[c.ci%CARPET.length];h+=ofR(c.x,c.y,c.w,c.h,cc,' stroke="'+ofShade(cc,-.1)+'" stroke-width=".5" rx="1.4"');for(var gx2=c.x+11;gx2<c.x+c.w-2;gx2+=11)h+=ofR(gx2,c.y,.4,c.h,ofShade(cc,-.05));for(var gy2=c.y+11;gy2<c.y+c.h-2;gy2+=11)h+=ofR(c.x,gy2,c.w,.4,ofShade(cc,-.05));
  cEnd=Math.max(cEnd,c.x+c.w);var nx=L.carpets[ci+1];if(nx){var px3=(c.x+c.w+nx.x)/2;h+=ofR(px3-1.8,c.y+8,3.6,c.h-12,'#E9C9A0',ofK(.4)+' rx="1"');for(var ly=c.y+10;ly<c.y+c.h-6;ly+=6)h+=ofC(px3,ly,1.6,ly%12<6?'#8FD18A':'#6DBA6A',ofK(.3))}});
 L.signs.forEach(function(s){var fs=ofFit(s.t,4,s.w-6),w=Math.min(s.w-2,ofTW(s.t,fs)+8);h+=ofR(s.x-w/2+3,222,.5,3,OL)+ofR(s.x+w/2-3.5,222,.5,3,OL)+ofR(s.x-w/2,224.6,w,fs+2.6,CRM,ofK(.5)+' rx="1.2"')+ofT(s.x,224.6+fs+.5,s.t,fs,'#5A3E36')});
 if(cEnd&&cEnd<598)h+=ofLeaf(604,366,.7);
 h+=ofLeaf(54,366,.6);
 /* 책장(벽에 붙여요): 색 바인더만 두고, 숫자는 마우스를 올리면 보여요 */
 var nd0=0;O.drawers.forEach(function(x){nd0+=x.docs.length});var lib=d.lib;
 h+=ofR(4,228,46,90,WOOD,KK+' rx="1"')+ofR(6,230,42,86,'#F3E2CC');
 var shelves=[['회의록',O.meets.length,'go:meet'],['업무문서',nd0,'go:'+(GW.wiki?'wiki':'docs')],['스킬·플러그인',lib?lib.skills.length+lib.plugins.length:0,'go:lib']],BN=['#FFD0DC','#BFE4FF','#9FDCC9','#FFE394','#D9D1F2','#F6C9A0','#B9E5D8'];
 shelves.forEach(function(sh,si){var sy=230+si*28.6;h+=ofR(6,sy+25,42,3.4,WOODD,ofK(.4));var n=Math.max(2,Math.min(8,Math.ceil(sh[1]/(si===1?20:3))));
  for(j=0;j<n;j++){var bh=17+((j*7+si*3)%5),bc=BN[(j+si*2)%BN.length];if(j===n-1&&n<8)h+='<g transform="rotate(14 '+(9+j*4.8)+' '+(sy+25)+')">'+ofR(9+j*4.8,sy+25-bh,4,bh,bc,ofK(.4)+' rx=".5"')+'</g>';else h+=ofR(9+j*4.8,sy+25-bh,4,bh,bc,ofK(.4)+' rx=".5"')+ofR(9.8+j*4.8,sy+27-bh,2.4,2.4,CRM,' rx="1.2"')}
  hit0+=ofHit(sh[2],sh[0]+' '+sh[1]+(si===1?'건':'개'),4,sy-1,46,29)});
 h+=ofR(6,346,22,4,'#E9E4DE',KK+' rx="1"')+ofR(5,350,24,9,CRM,KK+' rx="1.4"')+ofR(8,352,10,1.4,'#B9AEA6')+ofC(24.4,353,1,'#7CE0B8',' class="of-blink"')+ofR(9,343.4,16,3,'#FFFFFF',ofK(.35))+ofR(7,359,20,7,'#E9C9A0',KK)+ofR(9,366,1.4,1,WOODD)+ofR(24,366,1.4,1,WOODD);
 h+=ofR(38.4,326,1.6,40,WOODD,ofK(.35))+ofR(33.6,365,11.2,1.6,WOODD,ofK(.35)+' rx=".8"')+ofR(33,328,12.8,1.2,WOODD,' rx=".6"')+ofR(33.6,329,4.4,12,'#BFE4FF',ofK(.4)+' rx="1.6"')+ofR(40.6,329,4.4,10,'#FFD0DC',ofK(.4)+' rx="1.6"')+ofC(39.2,324.6,1.6,'#F6C9A0',ofK(.4));
 /* 파견근무실 벽 */
 h+=ofR(628,222,132,3,WOOD,ofK(.5))+ofWallV(628,222,68)+ofWallV(628,308,60)+ofR(628,365.4,132,2.6,'#E9C9A0',ofK(.4))+ofTag(700,227,RM.vendor,3.8,'#F2A33A');
 /* 아래쪽 방 벽: 카페(크림 · 나무 징두리) · 서버실 · 소회의실 */
 h+=ofR(0,382,320,42,'#FBE9D3')+ofR(0,409,320,15,'#E9C9A0')+ofR(0,408,320,1.4,WOODD);for(i=6;i<320;i+=10)h+=ofR(i,409.6,.6,14.4,'#D9B48A');
 h+=ofR(324,382,256,42,'#D5DCEB');for(i=0;i<3;i++)h+=ofR(324,391+i*11,256,.5,'#C6CEE0');
 h+=ofR(584,382,176,42,CRM)+ofR(584,409,176,15,'#CFEDE2')+ofR(584,408,176,1.4,'#9FDCC9');
 h+=ofR(0,382,OFW,.7,OL)+ofR(0,423.4,OFW,.7,OL)+ofWallV(320,382,118)+ofWallV(580,382,118);
 h+=ofTvFrame(98,384.6,80,37.4)+ofTvCafe(100.6,387.2,74.8,32.2);lamp(138,403,22);
 hit0+=ofHit('go:'+(GW.attend?'attend':'sessions'),'카페 TV ('+cf.cafeTv.map(function(t){return t.t}).join(' · ')+')',97,383,82,40);
 var cb=cf.cafeBoard||[];h+=ofR(188,386,94,22,WOOD,KK+' rx="1.4"')+ofR(190.4,388.4,89.2,17.2,'#3F5E50')+ofT(232,395.4,cb[0]||'',3.4,'#FFE394')+ofT(232,403.4,cb[1]||'',5.6,CRM)+ofR(264,394,6,4.6,'#FFFDF8',' rx=".8"')+ofR(270,395,1.2,2.4,'none',' stroke="#FFFDF8" stroke-width=".4"')+ofR(265.6,391.2,.6,2,'#FFFDF8')+ofR(267.6,390.6,.6,2.4,'#FFFDF8')+ofR(194,401,12,.6,'#FFD0DC');
 h+=ofDoor(290,424,RM.cafe);
 h+=ofTvFrame(372,384.4,96,37.2)+ofTvSrv(374,386,92,33);lamp(420,402,26);
 hit0+=ofHit('go:sessions','서버실 TV (AI 명장면)',370,383,100,40);
 h+=ofR(324,424,256,3,'#B9C3D8',ofK(.4));
 h+=ofDoor(548,424,RM.server);
 var CA=(d.board&&d.board.cards||[]).filter(function(c){return c.col==='하는 중'}).sort(function(a,b){return(+b.no||0)-(+a.no||0)}).slice(0,3),PC=['#FFE394','#FFD0DC','#B9E5D8'];
 h+=ofR(612,386,82,22,WOOD,KK+' rx="1.2"')+ofR(614,388,78,18,'#E2B36A');for(i=0;i<14;i++)h+=ofR(615+(i*23)%76,389+(i*13)%16,.8,.8,'#C9935F');
 CA.forEach(function(c,ci){var px=618+ci*25,rot=[-5,4,-3][ci];h+='<g transform="rotate('+rot+' '+(px+10)+' 397)">'+ofR(px,389.6,20,15,PC[ci],ofK(.4))+ofC(px+10,390.6,1,'#FF6B6B',ofK(.3))+ofT(px+10,396.6,c.no+'번',3,OL)+ofT(px+10,402,ofWord(c.quote),ofFit(ofWord(c.quote),2.8,17),OL)+'</g>'});
 if(!CA.length)h+=ofT(653,399,'붙은 메모가 없어요',3,'#8B7B7B');
 hit0+=ofHit('go:board','스프린트 보드 (하는 중)',610,384,86,26);
 var m1=plan.meets[1];h+=ofR(700,387,54,25.6,'#4E4A5A',KK+' rx="1.2"')+ofR(702,389,50,21.6,m1?'#BFE4FF':'#3A3644');
 if(m1)h+=ofT(727,397.4,'회의 중',3.6,OL)+ofT(727,404.6,ofTopic(m1.t)||'회의',3.2,OL);else h+=ofPoly('706,389 716,389 704,404 702,404','#FFFFFF',' opacity=".12"')+ofPoly('720,389 724,389 708,410 704,410','#FFFFFF',' opacity=".08"');
 h+=ofR(726,412.6,2,6,'#B9AEA6')+ofR(720,418,14,1.4,'#B9AEA6',' rx=".7"');if(m1)lamp(727,400,18);
 h+=ofDoor(588,424,RM.small);
 /* 카페: 에스프레소 머신 · 그라인더 · 카운터 · 냉장고 */
 var mt=0;(S.msgs||[]).forEach(function(m){if(m.id.charAt(0)!=='r'&&ofDay(m.t)===tk)mt++});var cups=Math.min(5,Math.ceil(mt/40));
 h+=ofR(12,416.6,4.4,3.4,'#FFFDF8',KK+' rx=".6"')+ofR(17.6,416.6,4.4,3.4,'#FFD0DC',KK+' rx=".6"')+ofR(9,420,24,2.2,'#D8D2CC',KK)+ofR(9,422,24,15,'#FF9F8A',KK+' rx="1"')+ofR(10,422.8,22,1,'#FFC2B4');
 h+=ofC(21,425.6,1.8,'#FFFDF8',ofK(.4))+ofR(20.8,424.4,.5,1.4,OL);
 [[15,-1],[27,1]].forEach(function(g){var gx=g[0];h+=ofR(gx-2.4,428,4.8,2.2,'#D8D2CC',ofK(.5))+ofR(gx-2,430.2,4,1.8,'#B9AEA6',ofK(.4))+'<g transform="rotate('+(g[1]<0?18:-18)+' '+(gx+g[1]*2)+' 431)">'+ofR(g[1]<0?gx-12:gx+2,430.2,10,2,'#2B2424',' rx="1"')+'</g>'+ofR(gx-1.6,433,3.2,3,'#FFFDF8',ofK(.4))});
 h+=ofR(10,436,22,1.4,'#B9AEA6');for(i=0;i<11;i++)h+=ofR(10.6+i*2,436,.5,1.4,'#8F857E');h+=ofR(9,437.4,24,2.6,'#E57F6B',KK);
 h+=ofPoly('36,416.4 45.4,416.4 42.6,424.4 38.8,424.4','#E8F4FF',KK)+ofPoly('37.4,419 44,419 42.2,424 39.2,424','#7A4A2E')+ofC(39.6,420.4,.5,'#A0673F')+ofC(42,421.6,.5,'#A0673F')+ofR(39.4,424.4,2.6,3.8,'#B9AEA6',ofK(.35))+ofR(37.8,428.2,6,8.8,'#5A4646',KK+' rx=".6"')+ofR(39.8,432,2,2,'#FFE394')+ofR(37,437,7.4,3,'#3D3340');
 h+=ofR(4,440,70,3.6,'#F2D7B0',KK)+ofR(4,443.6,70,18,WOOD,KK);for(i=0;i<6;i++)h+=ofR(10+i*11,444,.6,17.4,'#A8754F');
 for(i=0;i<cups;i++)h+=ofR(47+i*4.2,435.6,3.4,4.4,['#FFFDF8','#FFD0DC','#9FDCC9','#FFE394','#BFE4FF'][i%5],ofK(.4)+' rx=".5"')+ofR(50.4+i*4.2,436.6,.9,1.8,'none',ofK(.35));
 h+=ofR(69.4,431,3.4,9,'#F2A7B9',KK+' rx=".8"')+ofR(70.2,429,1.8,2.2,'#5A4646')+ofR(69.8,434,2.6,2.6,'#FFFDF8');
 h+=ofR(79,419.6,10,10.4,'#BFE4FF',KK+' rx="3.6"')+ofR(80.6,421,1.2,6,'#E8F4FF')+ofR(82,429.6,4,2,'#9CCBEF',ofK(.4))+ofR(77,431.4,14,30.6,'#FFFDF8',KK+' rx="1.6"')+ofR(79,437,10,8.6,'#E8DED3',' rx="1"')+ofR(80.4,437.6,2.6,2.6,'#FF6B6B',ofK(.4)+' rx=".6"')+ofR(85,437.6,2.6,2.6,'#5AA9F0',ofK(.4)+' rx=".6"')+ofR(79.6,444,8.8,1.4,'#B9AEA6');
 hit0+=ofHit('go:chat','사내 카페 (메신저)',4,424,88,40);
 var TB=[120,185,250];TB.forEach(function(cx){h+=ofR(cx-.3,424,.6,13,OL)+ofPoly((cx-5)+',441 '+(cx-2.4)+',437 '+(cx+2.4)+',437 '+(cx+5)+',441','#FFE394',ofK(.45))+ofR(cx-6,441,12,2.4,'#FFE394',' opacity=".3"');lamp(cx,446,14);
  [cx-19,cx+8].forEach(function(c0){h+=ofR(c0,444,1.6,27,WOOD,ofK(.4))+ofR(c0+9.4,444,1.6,27,WOOD,ofK(.4))+ofR(c0-.4,443.4,11.8,2.6,WOOD,ofK(.45)+' rx="1"')+ofR(c0+1.6,449.4,7.8,1.4,'#D9A273',ofK(.3))+ofR(c0+1.6,454,7.8,1.4,'#D9A273',ofK(.3))+ofR(c0+2.6,462,1.2,6.6,'#A8754F')+ofR(c0+7.2,462,1.2,6.6,'#A8754F')+ofR(c0-.8,459.6,12.6,3,'#F2D7B0',ofK(.5)+' rx="1.2"')})});
 h+=ofLeaf(282,471,.85);
 h+=ofR(297,426,17,44,'#FFFDF8',KK+' rx="1.6"')+ofR(297,438.6,17,.8,OL)+ofR(299.2,429.6,1.3,6,'#B9AEA6')+ofR(299.2,441.6,1.3,10,'#B9AEA6')+ofR(305,444,5.4,6.4,'#FFE394',ofK(.3))+ofR(307,443.4,1.4,1.4,'#FF9F8A')+ofR(309,430,3,3,'#9FDCC9',' rx="1.5"');
 /* 서버실: 랙 불빛 = 지금 일하는 팀원 수 · 에어컨 · 터미널 책상 */
 var runN=mateRun;
 for(i=0;i<6;i++){var rx=330+i*18;h+=ofR(rx,431,16,47,'#3E4152',ofK(.7)+' rx="1"')+ofR(rx+3,427,1.4,4.4,'#FFD0DC')+ofR(rx+6,427,1.4,4.4,'#BFE4FF')+ofR(rx+9.4,427,1.4,4.4,'#FFE394');
  for(j=0;j<8;j++){var on=i*8+j<runN;h+=ofR(rx+2,433.4+j*5.5,12,4,'#4A4E62',ofK(.3)+' rx=".5"')+ofR(rx+3,435+j*5.5,5,.8,'#5A5F78')+ofC(rx+11.6,435.4+j*5.5,.9,on?((i+j)%3?'#7CE0B8':'#FFE394'):'#5A5F78',on?' class="of-blink'+((i+j)%2?' b':'')+'"':'')}}
 if(runN)lamp(383,455,40);
 h+=ofR(446,432,30,44,CRM,KK+' rx="2"');for(i=0;i<5;i++)h+=ofR(448,470+i*.01,26,.5,'#D8D2CC');
 [443,460].forEach(function(cy,fi){h+=ofC(461,cy,7.4,'#E9E4DE',ofK(.5))+'<g class="of-fan'+(fi?' b':'')+'" style="transform-origin:461px '+cy+'px">'+ofPoly('461,'+cy+' 459,'+(cy-6)+' 463,'+(cy-6),'#B9AEA6',ofK(.3))+ofPoly('461,'+cy+' '+(466.2)+','+(cy+1.4)+' '+(464.2)+','+(cy+4.8),'#B9AEA6',ofK(.3))+ofPoly('461,'+cy+' '+(457.8)+','+(cy+4.8)+' '+(455.8)+','+(cy+1.4),'#B9AEA6',ofK(.3))+'</g>'+ofC(461,cy,1.3,'#9FDCC9',ofK(.3))});
 h+=ofR(450,470,22,3.4,'#E9E4DE',ofK(.35)+' rx=".6"')+ofR(448,476,2.4,2,'#B9AEA6')+ofR(471.6,476,2.4,2,'#B9AEA6');
 h+=ofChair(506,436)+ofDesk(506,436,{on:1,term:1});lamp(500,452,10);
 hit0+=ofHit('go:sessions',RM.server+' (일하는 팀원 '+runN+'명)',328,426,212,68);
 /* 소회의실: 둘러앉는 테이블 · 펜던트 */
 var SF=[630,654,678,702],SN=[642,666,690,714];
 SF.forEach(function(x){h+=ofChair(x,424,'#BFE4FF')});
 [648.5,696.5].forEach(function(x){h+=ofR(x-.3,424,.6,12,OL)+ofPoly((x-4.6)+',440 '+(x-2)+',436 '+(x+2)+',436 '+(x+4.6)+',440','#FFE394',ofK(.45));lamp(x,446,14)});
 hit0+=ofHit('go:meet',RM.small+(m1?' · '+m1.t:''),586,424,172,72);
 /* 직원 */
 var A=[],B=[],front='',chairs='',mini='',say='',lp=[],sp=[],ov={lounge:0,bed:0},bubbled={};
 var LP=[{x:380,y:136,pose:'beer'},{x:404,y:120,pose:'sit',mc:1},{x:432,y:120,pose:'sit',mc:1},{x:462,y:103,pose:'game',sofa:1},{x:480,y:103,pose:'coffee',sofa:1},{x:498,y:103,pose:'idle',sofa:1},{x:471,y:137,pose:'sit'}];
 [400,428].forEach(function(x0){chairs+='<g transform="rotate(-15 '+(x0+11)+' 147)">'+ofR(x0+1,113,20,35,'#D9D1F2',KK+' rx="5"')+ofR(x0+4,117,14,28,'#E9E4F8',' rx="3.4"')+ofR(x0+4.4,108.4,13.2,7.4,'#FFFDF8',KK+' rx="3.2"')+'</g>';
  front+=ofR(x0-1,145,24,7,'#C9BCEB',KK+' rx="2.6"')+ofR(x0+1,149,20,1,'#B3A6E0')+ofR(x0-3,135,5.6,15,'#B3A6E0',KK+' rx="2.4"')+ofR(x0+20.4,135,5.6,15,'#B3A6E0',KK+' rx="2.4"')+ofR(x0+21.6,137,2.4,1.6,'#FFE394',' class="of-blink"');
  front+='<g transform="rotate(26 '+(x0+20)+' 150)">'+ofR(x0+17,147.6,15,5.6,'#D9D1F2',KK+' rx="2.2"')+ofR(x0+21,148.4,.6,4,'#B3A6E0')+ofR(x0+26,148.4,.6,4,'#B3A6E0')+'</g>'+ofR(x0+3,152,16,3.6,'#B3A6E0',KK+' rx="1.4"')+ofR(x0+6,155.6,10,4,'#9C8FCE',KK+' rx="1"');
  front+=ofR(x0+26.6,140,2.4,4.2,'#FFFDF8',ofK(.4)+' rx=".8"')+ofR(x0+27.2,141,1.2,.8,'#FF8A80')+ofR(x0+25.6,138.4,1.4,.5,OL)});
 front+=ofR(455,123.6,61,8,'#B5E6D7',KK+' rx="2"')+ofR(455,130.6,61,4.4,'#6FBFA8',KK+' rx="1"')+ofR(449.6,115,7.4,19,'#6FBFA8',KK+' rx="2.6"')+ofR(514.4,115,6.6,19,'#6FBFA8',KK+' rx="2.6"')+ofR(457,135,2,3,'#9A6A48')+ofR(513,135,2,3,'#9A6A48');
 front+=ofR(489,152,24,2.6,'#F2D7B0',KK+' rx="1"')+ofR(491,154.6,1.6,7,WOODD)+ofR(509.4,154.6,1.6,7,WOODD)+ofPot(501,152,1.15,night);hit0+=ofHit('p:2','스마트 화분 · 오늘 '+dn.n+'건 끝냈어요',493,136,16,17);
 MF.forEach(function(x){chairs+=ofChair(x,107,'#BFE4FF')});
 front+=ofR(232,131,102,3.6,'#F2D7B0',KK+' rx="1.8"')+ofR(234,134.6,98,2.4,WOOD,ofK(.45)+' rx="1"')+ofR(255,137,2.6,12,WOODD,ofK(.35))+ofR(309,137,2.6,12,WOODD,ofK(.35))+ofR(250,148.4,12.6,1.6,WOODD,' rx=".8"')+ofR(304,148.4,12.6,1.6,WOODD,' rx=".8"');
 MF.forEach(function(x,qi){front+=ofR(x+1.4,127.6,10,3.4,'#E9E4DE',ofK(.4)+' rx=".6"')+ofR(x+2.4,128.4,8,1.6,'#BFE4FF')+ofR(x+.4,130.6,12,.8,'#D8D2CC');if(qi%2===0)front+=ofR(x+14,125.6,2.6,5.4,'#CFEFFF',ofK(.35)+' rx=".8"')+ofR(x+14.4,124.6,1.8,1.2,'#5B8FD6')});
 var nearM='';MN.forEach(function(x){nearM+=ofR(x-1.5,141,16,14,'#BFE4FF',KK+' rx="3"')+ofR(x,142.6,13,1,'#E3F3FF',' rx=".5"')+ofR(x+5.6,155,1.8,6,'#B9AEA6',ofK(.35))+ofR(x+1.6,160.6,10,1.4,'#B9AEA6',ofK(.35)+' rx=".7"')});
 front+=ofR(622,449.6,126,3.6,'#F2D7B0',KK+' rx="1.8"')+ofR(624,453.2,122,2.4,WOOD,ofK(.45)+' rx="1"')+ofR(652,455.6,2.6,13,WOODD,ofK(.35))+ofR(716,455.6,2.6,13,WOODD,ofK(.35));
 SF.forEach(function(x,qi){front+=ofR(x+1.4,446.2,10,3.4,'#E9E4DE',ofK(.4)+' rx=".6"')+ofR(x+2.4,447,8,1.6,'#BFE4FF');if(qi%2)front+=ofR(x+14,444.2,2.6,5.4,'#CFEFFF',ofK(.35)+' rx=".8"')+ofR(x+14.4,443.2,1.8,1.2,'#5B8FD6')});
 var nearS='';SN.forEach(function(x){nearS+=ofR(x-1.5,462,16,14,'#BFE4FF',KK+' rx="3"')+ofR(x+5.6,476,1.8,5,'#B9AEA6',ofK(.35))+ofR(x+1.6,480.6,10,1.4,'#B9AEA6',ofK(.35)+' rx=".7"')});
 TB.forEach(function(cx){front+=ofR(cx-1,457,2,11,'#9A6A48')+ofR(cx-5,467.4,10,2,'#9A6A48',' rx="1"')+ofR(cx-11,452,22,6,'#FFFDF8',KK+' rx="2.6"')+ofR(cx-9,453,18,1,'#FFF6E6')+ofR(cx-7,449.4,3.2,3.4,'#FFFDF8',ofK(.4)+' rx=".5"')+ofR(cx+3.6,449.4,3.2,3.4,'#FFD0DC',ofK(.4)+' rx=".5"')});
 function place(k,name,x,y,pl,layer,o,hx){var g={k:k,x:x,y:y,pl:pl,cls:o.cls||'',h:o.h||ofSprite(k,{pose:o.pose||'idle',alert:o.al})};(layer==='A'?A:B).push(g);hit+=ofHit('s:'+k,name,hx?hx[0]:x-4,hx?hx[1]:y-3,hx?hx[2]:22,hx?hx[3]:34,'staff')}
 function bubble(room,cx,y,s,id,nm){if(!s||bubbled[room])return;bubbled[room]=1;nBub++;var b=ofSay(cx,y,s);say+=b.h;if(id)hit+=ofHit(id,nm,b.x,y,b.w,7)}
 var qi={};plan.queue.forEach(function(q,ix){qi[q.k]=ix});
 var QN=Math.max(3,plan.queue.length),QX=function(i){return 188-i*17};
 for(i=0;i<QN;i++){var qx0=QX(i);h+=ofR(qx0-.6,196,14.2,12,'#FFE394',KK+' rx="2.6"')+ofR(qx0-1.4,207,15.8,3,'#F2C75C',KK+' rx="1.2"')+ofR(qx0+.6,210,1.4,8,WOODD)+ofR(qx0+11,210,1.4,8,WOODD)}
 var qLab=cf.wall.queue+(plan.qn>0?' · '+plan.qn+'명 더':''),qcx=(QX(0)+QX(QN-1))/2+6.5;
 var qtw=ofTW(qLab,3.2)+7;h+=ofTag(QX(QN-1)-qtw/2-3,196,qLab,3.2,'#F2A33A');hit0+=ofHit('go:'+(GW.approval?'approval':'board'),qLab+' ('+(GW.approval?'전자결재':'보드')+')',QX(QN-1)-2,174,QN*17+2,46);
 var freeDesk=[],potN=0;
 L.seats.forEach(function(seat){var k=seat.key,s=sessOf(k),info=ofStaffInfo(k),sx=seat.x,sy=seat.y,name=seat.name,dot=ofCol(k);
  if(!s){chairs+=ofChair(sx,sy,'#E6E1DA');front+=ofDesk(sx,sy,{on:false,todo:0})+ofTag(sx+6.5,sy+36.8,name,3.4,dot,1);
   if(seat.plan)chairs+='<g opacity=".5"><g transform="translate('+(sx-.2)+','+(sy-2)+') scale(1.05)">'+ofHead(k,0,0,{plan:1})+'</g>'+ofT(sx+6.5,sy-4,'입사 예정',2.6,'#8B7B7B')+'</g>';freeDesk.push([sx,sy]);return}
  var st=ofState(s),al=S.of.alert[k]&&(Date.now()-S.of.alert[k]<60000),mi=plan.meet[k],ca=plan.cafe[k],where=mi?'meet':(ca?'cafe':(st.pl==='desk'?'desk':(qi[k]!=null?'queue':(plan.msg[k]?'msg':(st.pl==='none'?'none':(night?'bed':'lounge')))))),lit=where==='desk'||where==='msg',pot=seat.head&&/본부장$/.test(name);
  chairs+=ofChair(sx,sy);front+=ofDesk(sx,sy,{on:lit,todo:info.todo,pot:pot})+ofTag(sx+6.5,sy+36.8,name,3.8,dot);if(lit)lamp(sx-6,sy+15.6,10);
  if(pot){hit0+=ofHit('p:h'+potN,'스마트 화분 · 오늘 '+dn.n+'건 끝냈어요',sx+11.6,sy+13,8,10);potN++}
  if(lit){place(k,name,sx,sy+1,'desk','A',{cls:'of-typing',pose:'type',al:al},[sx-9,sy-1,33,45]);if(where==='msg')mini+='<g class="of-zz">'+ofR(sx-11,sy+3,7.4,5.2,'#FFFDF8',ofK(.5)+' rx=".6"')+'<path d="M'+(sx-11)+' '+(sy+3)+'l3.7 2.8l3.7-2.8" fill="none" stroke="'+OL+'" stroke-width=".5"/>'+ofC(sx-3.8,sy+3,1.2,'#FF8A80')+'</g>'}
  else{freeDesk.push([sx,sy]);
   if(where==='none')hit+=ofHit('s:'+k,name,sx-9,sy+8,33,36,'staff');
   else if(where==='meet'){var far=mi.i<4,mx0=mi.room?SF[Math.min(3,mi.i)]:(far?MF[mi.i]:MN[mi.i-4]),my0=mi.room?425:(far?108:132);place(k,name,mx0,my0,'meet',far||mi.room?'A':'B',{pose:'sit',al:al});
    var mm=plan.meets[mi.room],tp=mm&&!mm.talk?ofTopic(mm.t):'';bubble('m'+mi.room,mx0+6.5,my0-12,mm&&mm.talk?'함께 이야기하는 중이에요':(tp?tp+' 회의 중이에요':'회의 중이에요'))}
   else if(where==='cafe'){var cx0=TB[ca.tb]+(ca.side?7:-20);place(k,name,cx0,437,'cafe','A',{pose:'sit',al:al});bubble('cafe',cx0+6.5+(ca.side?5:-5),423,'이야기 나누는 중이에요')}
   else if(where==='queue'){var qx=QX(qi[k]);place(k,name,qx,186,'queue','B',{pose:'sit',al:al});bubble('queue',qx+6.5,168,'보고하러 왔어요','go:'+(GW.approval?'approval':'board'),'보고하러 왔어요 ('+(GW.approval?'전자결재':'보드')+')')}
   else if(where==='lounge'){var spot=LP[lp.length];if(!spot){ov.lounge++;hit+=ofHit('s:'+k,name+' (휴게실)',sx-9,sy+8,33,36,'staff')}else{lp.push(k);place(k,name,spot.x,spot.y,'lounge',spot.mc||spot.sofa?'A':'B',{h:ofSprite(k,{pose:spot.pose,alert:al})})}}
   else{var c=CAP[sp.length];if(!c){ov.bed++;hit+=ofHit('s:'+k,name+' (수면실)',sx-9,sy+8,33,36,'staff')}else{sp.push(k);c.k=k;
    place(k,name,c.x+4,c.y+3,'bed','B',{h:ofR(1,6,5.4,3,'#FFFDF8',ofK(.35)+' rx="1.2"')+'<g transform="translate(.6,1.2) scale(.72)">'+ofHead(k,0,0)+'</g>'+ofR(-.4,9.2,14.8,5.2,ofShade(ofCol(k),.5),ofK(.4)+' rx="2.2"')+ofR(-.4,9.2,14.8,1.2,ofShade(ofCol(k),.25),' rx=".6"')+'<g class="of-zz">'+ofT(14,1,'z',3.4,'#8E7CC3')+ofT(16.4,-2,'Z',4.2,'#B3A6E0')+'</g>'},[c.x,c.y,22,21])}}}
  var mates=info.mates,K=L.mc*2;if(mates.length){var run=[];mates.forEach(function(a,ix){if(a.run)run.push(ix)});
   for(var q=0;q<K;q++){var ix=run[q],a=ix!=null?mates[ix]:null,mx2=sx+27+(q%L.mc)*12,my=sy+2+Math.floor(q/L.mc)*20;mini+='<g'+(a?' class="of-typing"':'')+'>'+ofMini(mx2,my,dot,!!a)+'</g>';if(a){hit+=ofHit('m:'+k+':'+ix,name+'의 팀원',mx2-3,my-2,13,21,'mate');if(night)lamp(mx2+2,my+6,5)}}
   var bx=sx+25+(L.mc*12)/2+.5;if(run.length>K)mini+=ofTag(bx,K>L.mc?sy+15.4:sy-1,'일하는 중 '+run.length+'명',2.6,dot);
   hit0+=ofHit('mx:'+k,'오늘 함께한 팀원 '+mates.length+'명',sx+23,sy,Math.max(12,L.mc*12+2),42,'mate')}
 });
 if(ov.lounge)say+=ofTag(487,146,'+'+ov.lounge+'명 쉬는 중',3.2,'#FFD0DC');
 if(ov.bed)say+=ofTag(588,207,'+'+ov.bed+'명 더 자는 중',3.2,'#B3A6E0');
 CAP.forEach(function(c){var on=!!c.k;h+=ofR(c.x,c.y,22,21,CRM,ofK(.55)+' rx="3.4"')+ofR(c.x+1,c.y+18.4,20,1.6,'#D9D1F2',' rx=".8"')+ofC(c.x+11,c.y+10.4,7.2,night?'#6E64A6':'#D9D1F2',ofK(.5))+ofC(c.x+11,c.y+10.4,5.8,night?(on?'#8C82C4':'#5A5290'):'#E9E4F8')+ofC(c.x+18.6,c.y+3,1,on||!night?'#FFE394':'#B9AEA6',ofK(.3));
  if(on)lamp(c.x+11,c.y+10,9);else h+=ofR(c.x+4.6,c.y+13.4,12.8,2.4,'#B3A6E0',ofK(.35)+' rx=".8"')+ofR(c.x+5.6,c.y+11,5.4,2.6,'#FFFDF8',ofK(.35)+' rx="1.2"')});
 /* 파견근무실: 외주와 지금 도는 하위 작업 */
 O.vendors.forEach(function(v,vi){var vx=646,vy=240+vi*66,live=ofLive(v.key),vc=ofHood(v.key);
  chairs+=ofChair(vx,vy);A.push({k:v.key,x:vx,y:vy+1,pl:'desk',cls:live.length?'of-typing':'',h:ofSprite(v.key,{pose:live.length?'type':'sit'})});if(live.length)lamp(vx-6,vy+15.6,10);
  front+=ofDesk(vx,vy,{on:live.length>0,todo:Math.min(10,live.length*2)})+ofTag(vx+6.5,vy+36.8,v.name,3.8,ofCol(v.key));hit+=ofHit('v:'+v.key,v.name+' (외주)',vx-9,vy-1,33,45,'vendor');
  for(var q=0;q<6;q++){var jb=live[q],qx=vx+30+(q%3)*14,qy=vy+2+Math.floor(q/3)*20;mini+='<g'+(jb?' class="of-typing"':'')+'>'+ofMini(qx,qy,vc,!!jb)+'</g>';
   if(jb)hit+=ofHit('vm:'+v.key+':'+q,ofCut(jb.d||'이름 없는 하위 작업',30),qx-3,qy-2,13,21,'mate')}
  if(live.length>6)mini+=ofTag(vx+44,vy+43,'하위 작업 '+live.length+'건',3,ofCol(v.key))});
 /* 가끔 고양이가 빈 책상에 올라와요(장식) */
 if(catRare&&freeDesk.length){var fd=freeDesk[Math.floor(Date.now()/60000)%freeDesk.length];front+=ofCat(fd[0]+6,fd[1]+23)}
 function grp(list){list.sort(function(a,b){return a.y-b.y});return list.map(function(s){return '<g class="of-st '+s.cls+'" data-k="'+esc(s.k)+'" data-x="'+s.x+'" data-y="'+s.y+'" data-pl="'+s.pl+'" style="transform:translate('+s.x+'px,'+s.y+'px)"><g class="of-bd">'+s.h+'</g></g>'}).join('')}
 var noise='<pattern id="of-noise" width="8" height="6" patternUnits="userSpaceOnUse">'+ofR(0,0,8,6,'#8F8A9C');for(i=0;i<14;i++)noise+=ofR((i*5)%8,(i*7)%6,1+(i%3)*.6,.8,i%2?'#EDEAF2':'#4E4A5A');noise+='</pattern>';
 var nm='';if(night){nm='<radialGradient id="of-lg"><stop offset="0" stop-color="#000"/><stop offset=".55" stop-color="#000" stop-opacity=".7"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient><mask id="of-nm" maskUnits="userSpaceOnUse" x="0" y="0" width="'+OFW+'" height="'+OFH+'">'+ofR(0,0,OFW,OFH,'#fff');LT.forEach(function(l){nm+='<circle cx="'+l[0]+'" cy="'+l[1]+'" r="'+l[2]+'" fill="url(#of-lg)"/>'});nm+='</mask>'}
 var dark=night?'<g class="of-night" pointer-events="none">'+ofR(0,0,OFW,10,'#1E1A3A',' opacity=".32"')+ofR(0,66,OFW,OFH-66,'#1E1A3A',' opacity=".32" mask="url(#of-nm)"')+'</g>':'';
 return '<div class="of-wrap"><div class="of-stage" id="of-stage">'+svgh+'<defs>'+noise+nm+'</defs><g>'+h+'</g><g>'+chairs+'</g><g id="of-staff">'+grp(A)+'</g><g>'+front+mini+'</g><g id="of-low">'+grp(B)+'</g><g>'+nearM+nearS+'</g>'+dark+'<g id="of-say">'+say+'</g><g id="of-hits">'+hit0+hit+'</g></svg><div class="of-tip" id="of-tip" hidden></div>'+ofOverlay()+'<div class="of-help">방향키로 고르고 Enter로 열어요 · 직원을 고르고 T를 누르면 말을 걸 수 있어요 · Esc로 닫아요</div></div></div>'}
var OFI=null,OFI_of=null;
function ofIdx(){var O=S.d.office;if(OFI_of!==O){OFI={};O.drawers.forEach(function(g){g.docs.forEach(function(x){OFI[x.p]={t:x.t,mt:x.mt,dr:g.name,meet:false}})});O.meets.forEach(function(x){OFI[x.p]={t:x.t,mt:x.mt,meet:true}});OFI_of=O}return OFI}
function ofDay(ms){var t=new Date(ms);return t.getFullYear()+'-'+pad2(t.getMonth()+1)+'-'+pad2(t.getDate())}
function ofPos(id){var a=OFA[id];if(!a)return 'left:50%;top:22%';var left=Math.max(18,Math.min(82,a.cx/OFW*100)).toFixed(1);if(a.y0>OFH*0.45)return 'left:'+left+'%;bottom:'+((1-a.y0/OFH)*100+1.5).toFixed(1)+'%';return 'left:'+left+'%;top:'+(a.y1/OFH*100+1.5).toFixed(1)+'%'}
function ofIsBubble(o){return !!o&&/^(s|v|m|vm|p):/.test(o)}
function ofPaper(p,hint){var d=p?ofIdx()[p]:null;if(!d)return '<div class="of-ph">'+esc(hint)+'</div>';
 var b=S.pbodies[p],h='<h1>'+esc(d.t)+'</h1><div class="of-pm">마지막으로 고친 때 '+dt(d.mt)+'</div>';
 if(!b)return h+'<div class="of-ph">'+(S.snap?'이 저장본에는 이 글의 본문이 들어 있지 않아요.':'글을 읽는 중이에요.')+'</div>';
 if(b.err)return h+'<div class="of-ph">'+esc(b.err)+'</div>';
 var first=true,body=b.body.split('\n').filter(function(l,i){if(first&&/^#\s+/.test(l)&&i<40){first=false;return false}return true}).join('\n');
 return h+'<div class="mdb">'+mdRender(body,p).replace(/<a href="#" data-act="doc" data-p="([^"]*)">/g,function(_,q){return ofIdx()[q.replace(/&amp;/g,'&').replace(/&#39;/g,"'")]?'<a href="#" data-act="ofdoc" data-p="'+q+'">':'<a href="#" class="of-na" data-act="ofnop">'})+'</div>'}
function ofBubble(o){var kind=o.charAt(0),O=S.d.office,h='',k,run;
 if(kind==='p'){var dn=ofDone();h='<div class="of-bh"><span class="of-md" style="background:#22C55E"></span><div class="of-bn"><b>스마트 화분</b><span class="chip run">물 OK · '+esc(dn.st)+'</span></div></div><div class="of-bl">오늘 '+dn.n+'건 끝냈어요.</div><div class="of-br"><span>끝낸 팀원 작업</span><b>'+dn.a+'건</b></div><div class="of-br"><span>끝낸 외주 작업</span><b>'+dn.b+'건</b></div><div class="of-bk">잎은 끝낸 일 5건마다 한 장씩 자라요.</div>'}
 else if(o.slice(0,3)==='vm:'){var pv=o.slice(3).split(':'),jb=ofLive(pv[0])[+pv[1]],vc=ofCol(pv[0]);if(!jb)return'';
  h='<div class="of-bh"><span class="of-md" style="background:'+esc(vc)+'"></span><div class="of-bn"><b>'+esc(ofRole(pv[0]))+'의 하위 작업</b><span class="chip run">일하는 중</span></div></div><div class="of-bk">맡은 일</div><div class="of-bl">'+esc(ofCut(jb.d||'이름 없는 하위 작업',60))+'</div>'+(jb.t?'<div class="of-br"><span>시작한 때</span><b>'+dt(jb.t)+'</b></div>':'')}
 else if(kind==='s'){k=o.slice(2);var s=sessOf(k),st=ofState(s),info=ofStaffInfo(k);run=info.mates.filter(function(a){return a.run}).length;
  h='<div class="of-bh">'+av(k,36)+'<div class="of-bn"><b>'+esc(info.role)+'</b><span class="chip '+st.c+'">'+st.t+'</span></div></div>';
  h+='<div class="of-bk">지금 하는 일</div>'+(info.say.length?info.say.map(function(x){return '<div class="of-bl">'+esc(x.x)+'<small>'+dt(x.t)+' · '+esc(x.to)+'에게 한 말</small></div>'}).join(''):'<div class="of-bl none">최근에 한 말이 없어요.</div>');
  h+='<div class="of-br"><span>팀원</span><b>'+(info.mates.length?'지금 '+run+'명 일하는 중 · 오늘 '+info.mates.length+'명':'오늘은 없어요')+'</b></div>';
  h+='<div class="of-br"><span>대표 지시사항</span><b>하는 중 '+info.todo+'건 · 확인 대기 '+info.wait+'건</b></div>';
  if(s&&s.last)h+='<div class="of-br"><span>마지막 활동</span><b>'+ago(s.last)+'</b></div>';
  h+='<div class="of-ba"><button class="of-btn" data-act="oftalk" data-id="'+esc(k)+'">말 걸기<kbd>T</kbd></button><button class="of-btn ghost" data-act="room" data-id="dm:'+esc(k)+'">메신저 대화로 가기</button></div>'}
 else if(kind==='m'){var c=o.lastIndexOf(':');k=o.slice(2,c);var a=ofStaffInfo(k).mates[+o.slice(c+1)];if(!a)return'';
  h='<div class="of-bh"><span class="of-md" style="background:'+esc(ofCol(k))+'"></span><div class="of-bn"><b>'+esc(ofRole(k))+'의 팀원</b><span class="chip '+(a.run?'run':'rest')+'">'+(a.run?'일하는 중':'완료')+'</span></div></div>'+(a.d?'<div class="of-bk">맡은 일</div><div class="of-bl">'+esc(a.d)+'</div>':'')+(a.t?'<div class="of-br"><span>시작한 때</span><b>'+dt(a.t)+'</b></div>':'')}
 else{k=o.slice(2);var v=null;O.vendors.forEach(function(x){if(x.key===k)v=x});if(!v)return'';run=v.jobs.filter(function(j){return j.state==='일하는 중'});
  h='<div class="of-bh">'+av(k,36)+'<div class="of-bn"><b>'+esc(v.name)+'</b><span class="chip '+(run.length?'run':'rest')+'">'+(run.length?'지금 '+run.length+'건 하는 중':'지금 하는 일 없음')+'</span></div></div><div class="of-br"><span>소속</span><b>외주 협력사</b></div><div class="of-br"><span>오늘 맡은 일</span><b>'+v.jobs.length+'건</b></div>';
  if(run.length)h+='<div class="of-bk">지금 하는 일</div>'+run.slice(0,3).map(function(j){return '<div class="of-bl">'+(j.d?esc(j.d):'')+'<small>'+(j.hirer?'맡긴 곳 '+esc(j.hirer)+' · ':'')+dt(j.t)+' 시작</small></div>'}).join('')}
 return '<div class="of-bub" data-act="ofnop" style="'+ofPos(o)+'"><button class="of-x" data-act="ofx" aria-label="닫기">×</button>'+h+'</div>'}
var OF_CATS=[['skills','스킬','#4F46E5'],['cmds','슬래시 명령','#0284C7'],['agents','전문 에이전트','#059669'],['plugins','플러그인','#D97706'],['conns','외부 연결','#7C3AED']],OF_SP=['#B91C1C','#1D4ED8','#047857','#B45309','#7C3AED','#0E7490','#BE185D'];
function ofPanel(o){var d=S.d,O=d.office,b='',cls='',ttl='',i;
 if(o==='rules'){var r=d.rules;ttl='사내 규정';cls='p-frame';
  if(!r)b='<div class="of-scrl">'+empty('규칙 파일을 읽지 못했어요.')+'</div>';else{var c=r.counts;
   b='<div class="of-scrl" data-keep="ofp"><h1 class="of-h">사내 규정</h1><p class="of-sub">규칙 파일 '+c.rules+'개 · 내부통제 '+c.hooks+'개 · 업무절차 '+c.teams+'부서 · 업무 노트 '+c.memory+'개</p>';
   b+='<h3>회사 전체 규칙</h3>'+r.global.secs.map(function(s){return '<h4>'+esc(s.t)+'</h4><ul>'+s.items.map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ul>'}).join('');
   b+='<h3>내부통제</h3><ul>'+r.hooks.map(function(k){return '<li><b>'+esc(k.name)+'</b> <span class="chip">'+esc(k.mode)+'</span><br>'+esc(k.d)+'</li>'}).join('')+'</ul>';
   b+='<h3>업무 노트</h3><ul>'+r.memory.list.slice(0,10).map(function(x){return '<li><b>'+esc(x.t)+'</b> '+esc(x.d)+'</li>'}).join('')+'</ul>';
   b+='<div class="of-ba"><button class="of-btn ghost" data-act="view" data-id="rules">사내 규정 탭에서 모두 보기</button></div></div>'}}
 else if(o==='hun'){ttl='대표 훈화';cls='p-scroll';
  b='<div class="of-rod"></div><div class="of-silk of-scrl" data-keep="ofp"><h1 class="of-h of-serif">대표 훈화</h1>'+(O.hunhwa.length?O.hunhwa.map(function(c){return '<blockquote class="of-serif">'+esc(c.q)+'</blockquote><cite>대표 지시사항 '+esc(c.no)+'번'+(c.said?' · 대표가 실제로 한 말 '+c.said+'건과 이어져요':'')+'</cite>'}).join(''):'<p>아직 원칙으로 적힌 말씀이 없어요.</p>')+'</div><div class="of-rod"></div>'}
 else if(o==='cal'){ttl='달력';cls='p-cal';var nd=new Date(d.now),cm=S.of.calM==null?nd.getFullYear()*12+nd.getMonth():S.of.calM,y=Math.floor(cm/12),m=cm%12,first=new Date(y,m,1).getDay(),days=new Date(y,m+1,0).getDate(),tk=ofDay(d.now),sel=S.of.calD||tk,cells='';
  for(i=0;i<first;i++)cells+='<span class="of-cd none"></span>';
  for(i=1;i<=days;i++){var k=y+'-'+pad2(m+1)+'-'+pad2(i),e=O.cal[k],mk='';if(e){if(e.c)mk+='<i class="c1">말씀 '+e.c+'</i>';if(e.ledn)mk+='<i class="c2">지시 '+e.ledn+'</i>';if(e.meet.length)mk+='<i class="c3">회의 '+e.meet.length+'</i>';if(e.docs)mk+='<i class="c4">문서 '+e.docs+'</i>'}
   cells+='<button class="of-cd'+(k===sel?' on':'')+(k===tk?' today':'')+'" data-act="ofcal" data-d="'+k+'"><b>'+i+'</b>'+mk+'</button>'}
  var se=O.cal[sel],sp=sel.split('-'),dh='<h3>'+(+sp[1])+'월 '+(+sp[2])+'일'+(sel===tk?' · 오늘':'')+'</h3>';
  if(!se)dh+='<p class="of-sub">이 날에 남은 기록이 없어요.</p>';else{
   if(se.c)dh+='<p><b>대표 말씀</b> '+se.c+'건</p>';
   if(se.ledn)dh+='<p><b>대표 지시사항에 적힌 지시</b> '+se.ledn+'건</p><ul>'+se.led.map(function(x){return '<li>'+esc(x.no)+'번 · '+esc(x.q)+'</li>'}).join('')+'</ul>'+(se.ledn>se.led.length?'<p class="of-sub">나머지 '+(se.ledn-se.led.length)+'건은 보드에서 볼 수 있어요.</p>':'');
   if(se.meet.length)dh+='<p><b>회의록</b> '+se.meet.length+'건</p><ul>'+se.meet.map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ul>';
   if(se.docs)dh+='<p><b>고친 문서</b> '+se.docs+'건</p><ul>'+se.doct.map(function(x){return '<li>'+esc(x)+'</li>'}).join('')+'</ul>'+(se.docs>se.doct.length?'<p class="of-sub">나머지 '+(se.docs-se.doct.length)+'건은 서랍장에서 볼 수 있어요.</p>':'')}
  b='<div class="of-calh"><button data-act="ofcal" data-m="'+(cm-1)+'" aria-label="이전 달">‹</button><b>'+y+'년 '+(m+1)+'월</b><button data-act="ofcal" data-m="'+(cm+1)+'" aria-label="다음 달">›</button></div><div class="of-calg">'+'일월화수목금토'.split('').map(function(w){return '<span class="wd">'+w+'</span>'}).join('')+cells+'</div><div class="of-cald of-scrl" data-keep="ofp">'+dh+'</div>'}
 else if(o==='cab'){ttl='업무 문서 서랍장';cls='p-cab';var drs=O.drawers,cur=S.of.drawer||(drs[0]?drs[0].name:''),g=null;drs.forEach(function(x){if(x.name===cur)g=x});
  b='<div class="of-cab"><div class="of-drs of-scrl" data-keep="ofd">'+drs.map(function(x){return '<button class="of-dr'+(x.name===cur?' on':'')+'" data-act="ofdr" data-id="'+esc(x.name)+'"><span>'+esc(x.name)+'</span><em>'+x.docs.length+'</em><i></i></button>'}).join('')+'</div><div class="of-files of-scrl" data-keep="ofl">'+(g?g.docs.map(function(x){return '<button class="of-file'+(S.of.doc===x.p?' on':'')+'" data-act="ofdoc" data-p="'+esc(x.p)+'" title="'+esc(x.t)+'"><span>'+esc(x.t)+'</span><small>'+mdd(x.mt)+'</small></button>'}).join(''):'<div class="of-ph">서랍이 비어 있어요.</div>')+'</div><div class="of-sheet of-scrl" id="of-paper" data-keep="ofp">'+ofPaper(S.of.doc,'서랍에서 파일을 꺼내면 여기에 펼쳐져요.')+'</div></div>'}
 else if(o==='shelf'){ttl='회의록 책장';cls='p-cab p-shelf';
  b='<div class="of-cab"><div class="of-spines of-scrl" data-keep="ofl">'+(O.meets.length?O.meets.map(function(x,j){return '<button class="of-spine'+(S.of.meet===x.p?' on':'')+'" style="--c:'+OF_SP[j%OF_SP.length]+'" data-act="ofdoc" data-p="'+esc(x.p)+'"><span>'+esc(x.t)+'</span><small>'+mdd(x.mt)+(x.concl?' · '+esc(cut(x.concl,56)):'')+'</small></button>'}).join(''):'<div class="of-ph">아직 회의록이 없어요.</div>')+'</div><div class="of-sheet of-scrl" id="of-paper" data-keep="ofp">'+ofPaper(S.of.meet,'책을 뽑으면 여기에 펼쳐져요.')+'</div></div>'}
 else if(o==='books'){ttl='스킬·사내 라이브러리';cls='p-book';var lib=d.lib;if(!lib)b='<div class="of-scrl">'+empty('라이브러리를 읽지 못했어요.')+'</div>';else{var cat=OF_CATS[0];OF_CATS.forEach(function(x){if(x[0]===S.of.bk)cat=x});var items=lib[cat[0]]||[];
  b='<div class="of-book"><div class="of-pg left"><h1 class="of-h">스킬·사내 라이브러리</h1><p class="of-sub">AI 직원들이 꺼내 쓰는 업무 도구예요.</p>'+OF_CATS.map(function(x){return '<button class="of-bkc'+(x===cat?' on':'')+'" style="--c:'+x[2]+'" data-act="ofbk" data-id="'+x[0]+'"><span>'+x[1]+'</span><em>'+(lib[x[0]]||[]).length+'</em></button>'}).join('')+'<div class="of-ba"><button class="of-btn ghost" data-act="view" data-id="lib">라이브러리 탭에서 모두 보기</button></div></div><div class="of-pg right of-scrl" data-keep="ofp"><h3>'+cat[1]+' '+items.length+'개</h3>'+(items.length?items.map(function(x){return '<div class="of-li"><b>'+esc(x.name)+'</b>'+(x.d?'<p>'+esc(x.d)+'</p>':'')+'</div>'}).join(''):'<div class="of-ph">아직 없어요.</div>')+'</div></div>'}}
 else if(o==='wb'){ttl='대표 지시사항';cls='p-wb';var B=O.board;
  b='<div class="of-scrl" data-keep="ofp"><h1 class="of-h">대표 지시사항<small>'+B.cards+'건</small></h1><div class="of-mag">'+B.cols.filter(function(c){return c[1]}).map(function(c){return '<div><b>'+c[1]+'</b><span>'+esc(c[0])+'</span></div>'}).join('')+'</div>';
  if(B.wait.length)b+='<h3>대표 답을 기다리는 것 '+B.wait.length+'건</h3><ul>'+B.wait.map(function(w){return '<li>'+esc(w)+'</li>'}).join('')+'</ul>';
  b+='<h3>우선순위 목록 '+B.bl+'건</h3><div class="of-mag sm">'+['P0','P1','P2','P3'].filter(function(p){return B.prio[p]}).map(function(p){return '<div><b>'+B.prio[p]+'</b><span>'+p+'</span></div>'}).join('')+'</div>'+B.backlog.filter(function(x){return x.prio==='P0'}).slice(0,8).map(function(x){return '<div class="of-wl">'+prioChip(x.prio)+'<span>'+esc(x.t)+'</span><small>'+esc(x.owners.join(' · '))+'</small></div>'}).join('');
  b+='<div class="of-ba"><button class="of-btn ghost" data-act="view" data-id="board">보드 탭에서 모두 보기</button></div></div>'}
 else if(o==='org'){ttl='조직도';cls='p-org';var og=d.org;if(!og)b='<div class="of-scrl">'+empty('조직도 문서를 읽지 못했어요.')+'</div>';else{var lanes=og.root.kids,ext=og.extras.filter(function(x){return x.kind!=='note'});
  b='<div class="of-scrl" data-keep="ofp"><h1 class="of-h">조직도</h1><div class="og"><div class="og-top">'+ogNode(og.root,true)+'</div><div class="og-stem"></div><div class="og-lanes" style="--n:'+Math.max(1,lanes.length)+'">'+lanes.map(function(l){return '<div class="og-lane">'+ogNode(l,true)+ogKids(l)+'</div>'}).join('')+'</div>'+(ext.length?'<div class="og-ext">'+ext.map(function(x){return '<div class="og-x"><div class="og-xl">'+esc(x.label)+(x.note?'<span>'+esc(x.note)+'</span>':'')+'</div><div class="og-xm">'+x.members.map(function(mm){return ogNode({key:mm.key,name:mm.name,note:'',plan:'',kids:[],duty_list:[]},false)}).join('')+'</div></div>'}).join('')+'</div>':'')+'</div><div class="of-ba"><button class="of-btn ghost" data-act="view" data-id="org">조직도 탭에서 모두 보기</button></div></div>'}}
 else if(o==='ceo'){ttl='대표 말씀';cls='p-memo';
  b='<div class="of-scrl" data-keep="ofp"><h1 class="of-h">대표 말씀</h1><p class="of-sub">대표가 최근에 한 말이에요. 자리에는 아무도 앉아 있지 않아요.</p>'+(O.ceo.length?O.ceo.map(function(x){return '<div class="of-note"><small>'+dt(x.t)+' · '+esc(x.to)+'에게</small>'+esc(x.x)+'</div>'}).join(''):'<div class="of-ph">아직 없어요.</div>')+'<div class="of-ba"><button class="of-btn ghost" data-act="view" data-id="ceo">대표 말씀 탭에서 모두 보기</button></div></div>'}
 else if(o.slice(0,3)==='mx:'){var mk2=o.slice(3),ms=ofStaffInfo(mk2).mates,rn=ms.filter(function(a){return a.run}).length;ttl=ofRole(mk2)+'의 팀원';cls='p-list';
  b='<div class="of-scrl" data-keep="ofp"><h1 class="of-h">'+esc(ofRole(mk2))+'의 팀원<small>지금 '+rn+'명 일하는 중 · 오늘 '+ms.length+'명</small></h1>'+ms.slice().sort(function(a,b2){return (b2.run?1:0)-(a.run?1:0)||b2.t-a.t}).map(function(a){return '<div class="of-wl"><span class="chip '+(a.run?'run':'rest')+'">'+(a.run?'일하는 중':'완료')+'</span><span>'+esc(a.d)+'</span><small>'+dt(a.t)+' 시작</small></div>'}).join('')+'</div>'}
 else return'';
 return '<div class="of-dim" data-act="ofx"><div class="of-pan '+cls+(S.of.popped===S.of.open?' again':'')+'" data-act="ofnop" role="dialog" aria-label="'+esc(ttl)+'"><button class="of-x" data-act="ofx" aria-label="닫기">×</button>'+b+'</div></div>'}
function ofOverlay(){var k,q;
 if(S.of.talk){k=S.of.talk;return '<div class="of-bub talk" data-act="ofnop" style="'+ofPos('s:'+k)+'"><div class="of-bk" style="margin-top:0">'+esc(ofRole(k))+'에게 말 걸기</div><div class="of-tr"><input id="of-talk-in" data-in="ofDraft" value="'+esc(S.ofDraft)+'" placeholder="할 말을 적고 Enter를 눌러요" maxlength="2000" autocomplete="off" aria-label="'+esc(ofRole(k))+'에게 할 말"><button class="of-btn" data-act="ofsay">복사</button></div><small>Enter를 누르면 글이 복사돼요. Esc로 닫아요.</small></div>'}
 if(S.of.said){q=S.of.said;return '<div class="of-bub said" data-act="ofnop" style="'+ofPos('s:'+q.key)+'"><button class="of-x" data-act="ofx" aria-label="닫기">×</button><div class="of-bk" style="margin-top:0">'+esc(ofRole(q.key))+'에게 건넬 말</div><div class="of-sq">'+esc(q.text)+'</div><div class="of-sn'+(q.ok?'':' bad')+'">'+(q.ok?'글을 복사했어요. 그 직원의 세션 창에 붙여 넣으면 전달돼요.':'글을 복사하지 못했어요. 위 글을 직접 골라 복사한 뒤 그 직원의 세션 창에 붙여 넣어 주세요.')+'</div><div class="of-ba"><button class="of-btn ghost" data-act="room" data-id="dm:'+esc(q.key)+'">메신저 대화로 가기</button></div></div>'}
 if(ofIsBubble(S.of.open))return ofBubble(S.of.open);
 var ph=S.of.open?ofPanel(S.of.open):'';S.of.popped=S.of.open||null;return ph}
function ofSig(){var d=S.d,tk=ofDay(d.now),mt=0;(S.msgs||[]).forEach(function(m){if(m.id.charAt(0)!=='r'&&ofDay(m.t)===tk)mt++});
 return JSON.stringify([d.office,d.org,d.sessions.map(function(s){var st=ofState(s);return[s.key,st.pl,st.pl==='desk'?0:Math.floor((d.now-s.last)/1800000),s.team.filter(function(a){return a.run}).length]}),d.rules?d.rules.counts:0,d.lib?d.lib.counts:0,tk,ofPlan(),ofNight(),(d.office?d.office.vendors:[]).map(function(v){return ofLive(v.key).length}),Math.ceil(mt/40),ofBest().map(function(b){return b.k+ofTok(b.tok)}),ofDone().n,((d.board&&d.board.cards)||[]).filter(function(c){return c.col==='하는 중'}).map(function(c){return c.no})])}

var api={S:S,officeHtml:officeHtml,ofPanel:ofPanel,ofBubble:ofBubble,ofOverlay:ofOverlay,ofSig:ofSig,apply:apply,viewHtml:viewHtml,orgHtml:orgHtml,rulesHtml:rulesHtml,libHtml:libHtml,railHtml:railHtml,statHtml:statHtml,cardModal:cardModal,localFind:localFind,mdRender:mdRender,docPage:docPage,streamHtml:streamHtml,inline:inline,resolveDoc:resolveDoc,buildRooms:buildRooms};
if(typeof document==='undefined'){if(typeof module!=='undefined')module.exports=api;return}

/* ── 여기부터는 브라우저에서만 ── */
function $(s){return document.querySelector(s)}
function keepScroll(fn){var keep={};Array.prototype.forEach.call(document.querySelectorAll('[data-keep]'),function(el){keep[el.getAttribute('data-keep')]={top:el.scrollTop,bottom:el.scrollHeight-el.scrollTop-el.clientHeight<60}});var vt=$('#view').scrollTop;fn();$('#view').scrollTop=vt;Array.prototype.forEach.call(document.querySelectorAll('[data-keep]'),function(el){var k=keep[el.getAttribute('data-keep')];if(!k)return;if(el.id==='stream'&&k.bottom)el.scrollTop=el.scrollHeight;else el.scrollTop=k.top})}
function frame(){$('#rail').innerHTML=railHtml();$('#ttl').textContent=TITLE[S.view]||'사내포털';$('#stat').innerHTML=S.d?statHtml():'';try{history.replaceState(null,'','#'+S.view)}catch(e){}}
function render(opts){opts=opts||{};frame();if(opts.keep)keepScroll(function(){$('#view').innerHTML=viewHtml()});else{$('#view').innerHTML=viewHtml();if(opts.bottom!==false)toBottom()}needDoc();ofAfter();needPub()}
function toBottom(){var el=$('#stream');if(el)el.scrollTop=el.scrollHeight}
var loading={},sigs={};
function changedFor(view,n){if(GW[view]){if(!GW[view].sig)return true;var gs=GW[view].sig(),gsame=sigs[view]===gs;sigs[view]=gs;return !gsame}if(view==='sessions'||view==='org')return true;if(view==='office'){var os=ofSig(),osame=sigs.office===os;sigs.office=os;return !osame}if(view==='chat'||view==='ceo')return n>0;var sig=JSON.stringify(view==='board'?S.d.board:view==='rules'?S.d.rules:view==='lib'?S.d.lib:S.d.docs);var same=sigs[view]===sig;sigs[view]=sig;return !same}
function needDoc(){var p=S.view==='docs'?S.doc:(S.view==='meet'?S.meet:(GW[S.view]&&GW[S.view].doc?GW[S.view].doc():null));if(!p||S.snap||!S.docIdx[p]||loading[p]||(S.bodies[p]&&!S.bodies[p].err))return;var mt=S.docIdx[p].mt;loading[p]=1;
 fetch('/api/doc?p='+encodeURIComponent(p)).then(function(r){return r.json()}).then(function(j){S.bodies[p]=j.body==null?{mt:mt,err:'이 문서를 읽지 못했어요.'}:{mt:mt,body:j.body}}).catch(function(){S.bodies[p]={mt:mt,err:'서버가 꺼져 있어서 글을 읽지 못했어요.'}}).then(function(){delete loading[p];var el=$('#docmain');if(el&&((S.view==='docs'&&S.doc===p)||(S.view==='meet'&&S.meet===p)))el.innerHTML=docPage(p);if(GW[S.view]&&GW[S.view].doc&&GW[S.view].doc()===p)render({keep:true})})}
function goView(v){S.view=v;S.pane='side';S.inq='';if(v==='ceo')S.unread['ceo-all']=0;if(v==='chat')S.unread[S.room]=0;render()}
function openRoom(id){S.view='chat';S.room=id;S.pane='main';S.inq='';S.unread[id]=0;render()}
function openDoc(p){var d=S.docIdx[p];if(!d)return;if(!isMeet(d)&&GW.archive&&ACT['ar-doc']){closeModal();S.view='archive';ACT['ar-doc']({getAttribute:function(){return p}});return}if(isMeet(d)){S.view='meet';S.meet=p}else{S.view='docs';S.doc=p}S.pane='main';closeModal();render({bottom:false});var el=$('#docmain');if(el)el.scrollTop=0}
function goMsg(id,room){var m=S.byId[id];if(!m)return;closeModal();if(room==='ceo-all'){S.view='ceo';S.ceoTo=''}else{S.view='chat';S.room=room;S.pane='main'}S.inq='';S.unread[room]=0;var list=roomList(room),i=list.indexOf(m);if(i>=0)S.win[room]=Math.max(S.win[room]||120,list.length-i+8);render({bottom:false});var el=document.getElementById('m-'+id);if(el){el.scrollIntoView({block:'center'});el.classList.add('flash')}}
function openCard(no){$('#modal').innerHTML=cardModal(no);$('#modal').hidden=false}
function closeModal(){$('#modal').hidden=true;$('#modal').innerHTML=''}
function doFind(q){S.q=q.trim();S.view='find';S.find=null;if(!S.q){render();return}
 if(S.snap){S.find={groups:localFind(S.q)};render();return}render();var asked=S.q;
 fetch('/api/find?q='+encodeURIComponent(asked)).then(function(r){return r.json()}).then(function(j){if(asked!==S.q)return;S.find={groups:j};if(S.view==='find')render()}).catch(function(){if(asked!==S.q)return;S.find={groups:localFind(asked)};if(S.view==='find')render()})}
var ACT={
 view:function(t){goView(t.getAttribute('data-id'))},
 room:function(t){openRoom(t.getAttribute('data-id'))},
 back:function(){S.pane='side';render({bottom:false})},
 older:function(){var id=S.view==='ceo'?'ceo-all':S.room;var el=$('#stream'),h=el.scrollHeight;S.win[id]=(S.win[id]||120)+200;el.innerHTML=streamHtml(id);el.scrollTop=el.scrollHeight-h},
 toggle:function(t){var id=t.getAttribute('data-id');S.open[id]=!S.open[id];var m=S.byId[id],el=document.getElementById('m-'+id);if(m&&el){var room=S.view==='ceo'?'ceo-all':S.room;el.outerHTML=msgHtml(m,room,[])}},
 card:function(t){openCard(t.getAttribute('data-no'))},
 close:closeModal,
 btab:function(t){S.btab=t.getAttribute('data-id');render()},
 doc:function(t){openDoc(t.getAttribute('data-p'))},
 docf:function(t){S.docf=t.getAttribute('data-id');render({keep:true})},
 gomsg:function(t){goMsg(t.getAttribute('data-id'),t.getAttribute('data-room'))},
 reload:function(){poll(true)},
 nav:function(t){var n={};try{n=JSON.parse(t.getAttribute('data-nav'))}catch(e){}if(n.msg)goMsg(n.msg,n.room);else if(n.card){S.view='board';S.btab='ledger';render();openCard(n.card)}else if(n.backlog!=null){S.view='board';S.btab='backlog';render()}else if(n.doc)openDoc(n.doc);else if(n.view)goView(n.view)}
};
document.addEventListener('click',function(e){if(e.target.id==='modal'){closeModal();return}var t=e.target.closest?e.target.closest('[data-act]'):null;if(!t)return;if(t.tagName==='A')e.preventDefault();var f=ACT[t.getAttribute('data-act')];if(f)f(t,e)});
document.addEventListener('input',function(e){var t=e.target,a=t.getAttribute&&t.getAttribute('data-in');if(!a)return;S[a]=t.value;
 if(a==='roomq'){$('#roomlist').innerHTML=roomListHtml()}else if(a==='inq'){$('#stream').innerHTML=streamHtml(S.view==='ceo'?'ceo-all':S.room);toBottom()}else if(a==='docq'){$('#tree').innerHTML=treeHtml()}});
document.addEventListener('change',function(e){var t=e.target,a=t.getAttribute&&t.getAttribute('data-ch');if(!a)return;S[a]=t.value;render({keep:a!=='ceoTo'})});
document.addEventListener('toggle',function(e){var t=e.target,k=t.getAttribute&&t.getAttribute('data-det');if(k)S.det[k]=t.open},true);
document.addEventListener('keydown',function(e){if(e.key==='Escape')closeModal();if(e.key==='Enter'&&e.target.id==='q'){e.preventDefault();doFind(e.target.value)}});
/* ── 사무실: 누르기·단축키·움직임 ── */
function ofEl(id){var out=null;if(!id)return null;Array.prototype.forEach.call(document.querySelectorAll('.of-o'),function(e){if(e.getAttribute('data-id')===id)out=e});return out}
function ofTip(el){var tip=document.getElementById('of-tip');if(!tip)return;if(!el||S.of.open||S.of.talk||S.of.said){tip.hidden=true;return}tip.innerHTML=esc(el.getAttribute('data-n'))+(el.getAttribute('data-k')==='staff'?'<kbd>T</kbd>':'');tip.style.left=(+el.getAttribute('data-cx')/OFW*100)+'%';tip.style.top=(+el.getAttribute('data-y0')/OFH*100)+'%';tip.hidden=false}
function ofClose(){S.of.open=null;S.of.said=null;S.of.talk=null;render({keep:true})}
function ofOpen(id){if(id&&id.slice(0,3)==='go:'){var pr=id.slice(3).split(':'),sec=pr[1]||'';S.of.sel=null;S.of.open=null;goView(pr[0]);if(sec)setTimeout(function(){Array.prototype.some.call(document.querySelectorAll('h2.lb-sec'),function(h){if(String(h.textContent).trim().indexOf(sec)===0){h.scrollIntoView({block:'start'});return true}return false})},80);return}
 var same=S.of.open===id&&ofIsBubble(id);S.of.sel=id;S.of.said=null;S.of.talk=null;S.of.open=same?null:id;render({keep:true})}
function ofTalkOpen(k){if(!sessOf(k))return;S.of.talk=k;S.of.said=null;S.of.open=null;S.of.sel='s:'+k;render({keep:true})}
function officeTalk(sessionKey,text){text=String(text||'').trim();if(!sessionKey||!text)return;
 function done(ok){S.of.talk=null;S.of.said={key:sessionKey,text:text,ok:!!ok};S.ofDraft='';render({keep:true})}
 function byHand(){var ok=false;try{var ta=document.createElement('textarea');ta.value=text;ta.setAttribute('readonly','');ta.style.cssText='position:fixed;left:-9999px;top:0;opacity:0';document.body.appendChild(ta);ta.select();ok=document.execCommand('copy');document.body.removeChild(ta)}catch(e){ok=false}done(ok)}
 if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(text).then(function(){done(true)},byHand)}else byHand()}
function needPub(){if(S.view!=='office'||S.snap)return;var p=S.of.open==='cab'?S.of.doc:(S.of.open==='shelf'?S.of.meet:null);if(!p||loading['pub:'+p])return;var x=ofIdx()[p],b=S.pbodies[p];if(!x||(b&&!b.err&&b.mt===x.mt))return;loading['pub:'+p]=1;
 fetch('/api/doc?pub=1&p='+encodeURIComponent(p)).then(function(r){return r.json()}).then(function(j){S.pbodies[p]=j.body==null?{mt:x.mt,err:'이 글을 읽지 못했어요.'}:{mt:x.mt,body:j.body}}).catch(function(){S.pbodies[p]={mt:x.mt,err:'서버가 꺼져 있어서 글을 읽지 못했어요.'}}).then(function(){delete loading['pub:'+p];var el=document.getElementById('of-paper');if(el&&S.view==='office'&&((S.of.open==='cab'&&S.of.doc===p)||(S.of.open==='shelf'&&S.of.meet===p)))el.innerHTML=ofPaper(p,'')})}
function ofAfter(){if(S.view!=='office'||!document.getElementById('of-stage'))return;var prev=S.of.pos,cur={};
 Array.prototype.forEach.call(document.querySelectorAll('.of-st'),function(g){var k=g.getAttribute('data-k'),x=+g.getAttribute('data-x'),y=+g.getAttribute('data-y'),pl=g.getAttribute('data-pl');cur[k]={x:x,y:y,pl:pl};var o=prev&&prev[k];
  if(o&&(o.x!==x||o.y!==y)){var du=Math.max(.8,Math.min(2.5,Math.sqrt((o.x-x)*(o.x-x)+(o.y-y)*(o.y-y))/60)),yay=o.pl==='desk'&&/^(lounge|bed|nap)$/.test(pl),wait=yay?950:0;
   g.style.transition='none';g.style.transform='translate('+o.x+'px,'+o.y+'px)';
   if(yay){g.classList.add('of-yay');var hp=document.createElementNS('http://www.w3.org/2000/svg','path');hp.setAttribute('d','M6.5 -4.4c-1.4-2.4-4.6-1-3.4 1.4l3.4 3.2l3.4-3.2c1.2-2.4-2-3.8-3.4-1.4z');hp.setAttribute('fill','#FF8A80');hp.setAttribute('stroke','#4A3434');hp.setAttribute('stroke-width','.5');hp.setAttribute('class','of-heart');g.appendChild(hp);setTimeout(function(){g.classList.remove('of-yay');if(hp.parentNode)hp.parentNode.removeChild(hp)},1700)}
   setTimeout(function(){g.classList.add('of-run');g.getBoundingClientRect();g.style.transition='transform '+du.toFixed(2)+'s linear';g.style.transform='translate('+x+'px,'+y+'px)';setTimeout(function(){g.classList.remove('of-run');g.style.transition=''},du*1000+100)},wait)}});
 S.of.pos=cur;var ae=document.activeElement,ti=document.getElementById('of-talk-in');
 if(ti){if(ae!==ti){ti.focus();try{ti.setSelectionRange(ti.value.length,ti.value.length)}catch(e){}}return}
 if(S.of.sel&&(!S.of.open||ofIsBubble(S.of.open))&&(!ae||ae===document.body||(ae.classList&&ae.classList.contains('of-o')))){var el=ofEl(S.of.sel);if(el)el.focus({preventScroll:true})}}
var ofTicks=0;
function ofTick(){if(S.view!=='office'||!S.d)return;var ch=document.getElementById('of-clh'),cm=document.getElementById('of-clm');if(ch&&cm){var t=new Date();ch.setAttribute('transform','rotate('+((t.getHours()%12)*30+t.getMinutes()*.5)+' 204 84)');cm.setAttribute('transform','rotate('+(t.getMinutes()*6)+' 204 84)')}
 ofTicks++;if(ofTicks%2)return;var hl=ofHunLines(),e1=document.getElementById('of-hun1'),e2=document.getElementById('of-hun2'),en=document.getElementById('of-hunn');if(hl.length<2||!e1||!e2||!en)return;
 S.of.hi=(S.of.hi+1)%hl.length;var c=hl[S.of.hi],w=ofWrap(c.t,18,2);e1.textContent=w[0]||'';e1.setAttribute('y',w.length>1?OF_HY[0]:OF_HY[1]);e2.textContent=w[1]||'';en.textContent='대표 지시사항 '+c.no+'번'}
function ofMove(dx,dy){var els=Array.prototype.slice.call(document.querySelectorAll('.of-o')),cur=ofEl(S.of.sel),best=null,bs=1e9;if(!els.length)return;
 if(!cur)best=els.filter(function(e){return e.getAttribute('data-k')==='staff'})[0]||els[0];
 else{var cx=+cur.getAttribute('data-cx'),cy=+cur.getAttribute('data-cy');els.forEach(function(e){if(e===cur)return;var ex=+e.getAttribute('data-cx')-cx,ey=+e.getAttribute('data-cy')-cy,along=ex*dx+ey*dy,side=Math.abs(ex*dy)+Math.abs(ey*dx);if(along<=1)return;var sc=along+side*2.2;if(sc<bs){bs=sc;best=e}})}
 if(!best)return;if(S.of.open||S.of.said){S.of.open=null;S.of.said=null;S.of.sel=best.getAttribute('data-id');render({keep:true})}else best.focus({preventScroll:true})}
function ofKey(e){if(S.view!=='office'||!S.d)return;var t=e.target||{},tag=t.tagName;
 if(t.id==='of-talk-in'){if(e.key==='Enter'&&!e.isComposing&&e.keyCode!==229){e.preventDefault();officeTalk(S.of.talk,t.value)}else if(e.key==='Escape'){e.preventDefault();ofClose()}return}
 if(tag==='INPUT'||tag==='SELECT'||tag==='TEXTAREA'||e.metaKey||e.ctrlKey||e.altKey)return;
 if(e.key==='Escape'){if(S.of.open||S.of.said||S.of.talk)ofClose();else if(S.of.sel){S.of.sel=null;var ae=document.activeElement;if(ae&&ae.blur)ae.blur();render({keep:true})}return}
 var big=S.of.open&&!ofIsBubble(S.of.open),dir={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
 if(big)return;
 if(dir){e.preventDefault();ofMove(dir[0],dir[1]);return}
 if(e.key==='Enter'||e.key===' '){if(t.classList&&t.classList.contains('of-o')){e.preventDefault();ofOpen(t.getAttribute('data-id'))}return}
 if((e.code==='KeyT'||e.key==='t'||e.key==='T')&&S.of.sel&&S.of.sel.slice(0,2)==='s:'){e.preventDefault();ofTalkOpen(S.of.sel.slice(2))}}
ACT.of=function(t){ofOpen(t.getAttribute('data-id'))};
ACT.ofbg=function(){if(S.of.open||S.of.said||S.of.talk)ofClose()};
ACT.ofx=ofClose;
ACT.ofnop=function(){};
ACT.ofcal=function(t){var m=t.getAttribute('data-m'),d=t.getAttribute('data-d');if(m!=null)S.of.calM=+m;if(d)S.of.calD=d;render({keep:true})};
ACT.ofdr=function(t){S.of.drawer=t.getAttribute('data-id');render({keep:true})};
ACT.ofdoc=function(t){var p=t.getAttribute('data-p'),x=ofIdx()[p];if(!x)return;if(x.meet){S.of.meet=p;S.of.open='shelf'}else{S.of.doc=p;S.of.drawer=x.dr;S.of.open='cab'}render({keep:true});var el=document.getElementById('of-paper');if(el)el.scrollTop=0};
ACT.ofbk=function(t){S.of.bk=t.getAttribute('data-id');render({keep:true})};
ACT.oftalk=function(t){ofTalkOpen(t.getAttribute('data-id'))};
ACT.ofsay=function(){var el=document.getElementById('of-talk-in');if(el&&S.of.talk)officeTalk(S.of.talk,el.value)};
document.addEventListener('mouseover',function(e){var t=e.target;if(t&&t.classList&&t.classList.contains('of-o'))ofTip(t)});
document.addEventListener('mouseout',function(e){var t=e.target;if(t&&t.classList&&t.classList.contains('of-o')){var ae=document.activeElement;ofTip(ae&&ae.classList&&ae.classList.contains('of-o')?ae:null)}});
document.addEventListener('focusin',function(e){var t=e.target;if(!t||!t.classList||!t.classList.contains('of-o'))return;var old=document.querySelector('.of-o.sel');if(old&&old!==t)old.classList.remove('sel');S.of.sel=t.getAttribute('data-id');t.classList.add('sel');ofTip(t)});
document.addEventListener('keydown',ofKey);
setInterval(ofTick,4000);
var busy=false;
function poll(force){if(S.snap||busy)return;busy=true;
 fetch('/api/data?boot='+encodeURIComponent(S.boot)+'&since='+(S.gen||0)).then(function(r){return r.json()}).then(function(d){S.err=false;S.readAt=Date.now();var first=!S.d;var n=apply(d);if(d.stale)setTimeout(poll,6000);
  var ae=document.activeElement,typing=ae&&ae!==document.body&&$('#view').contains(ae)&&(ae.tagName==='INPUT'||ae.tagName==='SELECT');
  if(first)render();else if(typing||S.view==='find'||!changedFor(S.view,n))frame();else render({keep:true})}).catch(function(){S.err=true;if(S.d)frame();else $('#view').innerHTML=empty('서버에서 내용을 읽지 못했어요. 서버가 켜져 있는지 봐 주세요.')}).then(function(){busy=false})}
function boot(){var h=(location.hash||'').slice(1);gwMenu();if(TITLE[h]&&h!=='find')S.view=h;var raw=document.getElementById('snap').textContent;
 if(raw&&raw.trim()){try{var d=JSON.parse(raw);S.readAt=d.now;apply(d);render();return}catch(e){$('#view').innerHTML=empty('저장본을 읽지 못했어요.');return}}
 poll();setInterval(poll,POLL_MS);document.addEventListener('visibilitychange',function(){if(!document.hidden)poll()})}
/*GWJS*/
boot();
})();
</script>
</body>
</html>
'''


def main():
    ap = argparse.ArgumentParser(description="사내포털 (읽기 전용, AI 호출 없음)")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="127.0.0.1 에서 화면을 열어요")
    s.add_argument("--port", type=int, default=int(cfg("server.port", 8765)))
    b = sub.add_parser("build", help="파일 하나짜리 저장본을 만들어요")
    b.add_argument("--out", default=os.path.join(HERE, "저장본.html"))
    f = sub.add_parser("find", help="대표 말·메신저·장부·문서·회의·일감에서 찾아요")
    f.add_argument("query")
    f.add_argument("--who")
    f.add_argument("--where")
    f.add_argument("--limit", type=int, default=8)
    sub.add_parser("stats", help="읽은 숫자를 보여 줘요(점검용)")
    a = ap.parse_args()
    if a.cmd == "serve":
        cmd_serve(a.port)
    elif a.cmd == "build":
        cmd_build(a.out)
    elif a.cmd == "find":
        cmd_find(a)
    elif a.cmd == "stats":
        cmd_stats()
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
