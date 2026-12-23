#!/usr/bin/env python3
"""company.json 하나만 바꿔도 화면의 회사 이름이 모두 바뀌는지 검사해요.

  python3 검사_회사이름.py

이 폴더를 임시 폴더에 복사하고, 가짜 회사 설정(company.json)을 넣은 뒤
라운지(lounge/build.py)와 포털 저장본(office.py build)을 만들어요.
결과 화면에 기본 회사 이름과 기본 문구가 한 글자도 없고, 가짜 회사 이름이 보이면 통과예요.
포털은 외주 이름, 대표실 이름, 우수사원 제목, 대표 계정도 가짜 값으로 바꿔서 함께 봐요.
화면 구석 출처 표시 "이미지팩토리 빌딩"은 회사 이름을 바꿔도 남는 값이라 이 한 곳만 빼고 세요.
세션 기록은 빈 임시 폴더를 보게 해서 내 기록은 읽지 않아요. 원래 폴더는 고치지 않아요.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = {"name": "테스트상사", "portal_name": "테스트포털", "slogan": ["시험 문구 하나", "시험 문구 둘"], "lounge": "테스트라운지",
        "vendor": "시험 외주", "room": "시험사장방", "award": "시험 우수사원"}
SKIP = {".cache", "__pycache__", "snapshot.html", "저장본.html", ".git"}
CREDIT = "이미지팩토리 빌딩"


def copy_tree(dst):
    def ignore(_d, names):
        return [n for n in names if n in SKIP]
    shutil.copytree(HERE, dst, ignore=ignore)
    for p in (os.path.join(dst, "company.json"), os.path.join(dst, "lounge", "index.html")):
        if os.path.exists(p):
            os.remove(p)


def fake_config(base, empty_dir):
    cfg = json.load(open(os.path.join(base, "company.example.json"), encoding="utf-8"))
    old = cfg.get("company") or {}
    bad = [old.get("name") or ""] + list(old.get("slogan") or []) + [((cfg.get("office") or {}).get("sign_text") or "")]
    cfg["company"] = dict(old, name=FAKE["name"], portal_name=FAKE["portal_name"], slogan=FAKE["slogan"])
    cfg.setdefault("paths", {})["claude_project_dir"] = empty_dir
    cfg["paths"]["claude_home"] = empty_dir
    cfg.setdefault("office", {})["sign_text"] = ""
    cfg.setdefault("lounge", {})["name"] = FAKE["lounge"]
    office = cfg["office"]
    more = [v.get("name") or "" for v in cfg.get("vendors") or [] if not v.get("off")]
    more += [(office.get("rooms") or {}).get("ceo") or "", (office.get("award") or {}).get("title") or ""]
    on = [v for v in cfg.get("vendors") or [] if not v.get("off")]
    if on:
        on[0]["name"] = FAKE["vendor"]
        more += list(on[0].get("aliases") or [])
        on[0]["aliases"] = []
        cfg["vendors"] = on[:1]
    acc = (cfg.get("ceo") or {}).get("accounts") or {}
    more += [v for v in acc.values() if v]
    cfg.setdefault("ceo", {})["accounts"] = {k: "@test_" + k for k in acc}
    office.setdefault("rooms", {})["ceo"] = FAKE["room"]
    office.setdefault("award", {})["title"] = FAKE["award"]
    with open(os.path.join(base, "company.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    return [b for b in bad if b], [m for m in more if m]


def run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print("실행하지 못했어요:", " ".join(cmd))
        print((r.stdout + r.stderr)[-2000:])
        return False
    return True


def scan(label, path, bad, want):
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        print("[%s] 결과 파일이 없어요: %s" % (label, os.path.basename(path)))
        return 1
    problems = 0
    credits = text.count(CREDIT)
    if credits:
        print("[%s] 출처 표시 '%s' %d건은 빼고 세요." % (label, CREDIT, credits))
        text = text.replace(CREDIT, "")
    for word in bad:
        i, n = text.find(word), text.count(word)
        if n:
            problems += n
            print("[%s] '%s' %d건. 첫 자리: …%s…" % (label, word, n, text[max(0, i - 40):i + len(word) + 40].replace("\n", " ")))
    for word in want:
        if word not in text:
            problems += 1
            print("[%s] '%s'가 보이지 않아요." % (label, word))
    print("[%s] %s" % (label, "통과" if not problems else "문제 %d건" % problems))
    return problems


def main():
    tmp = tempfile.mkdtemp(prefix="portal-check-")
    try:
        base = os.path.join(tmp, "pkg")
        empty = os.path.join(tmp, "no-sessions")
        os.makedirs(empty)
        copy_tree(base)
        bad, more = fake_config(base, empty)
        print("가짜 회사: %s / 없어야 할 말: %s" % (FAKE["name"], ", ".join(bad + more)))
        total = 0

        if run([sys.executable, os.path.join("lounge", "build.py")], base):
            total += scan("라운지", os.path.join(base, "lounge", "index.html"), bad, [FAKE["name"], FAKE["lounge"]])
        else:
            total += 1

        if os.path.isfile(os.path.join(base, "office.py")):
            out = os.path.join(tmp, "snapshot.html")
            if run([sys.executable, "office.py", "build", "--out", out], base):
                total += scan("포털", out, bad + more,
                              [FAKE["name"], FAKE["portal_name"], FAKE["vendor"], FAKE["room"], FAKE["award"]])
            else:
                total += 1
        else:
            print("[포털] office.py가 아직 이 폴더에 없어서 건너뛰었어요.")

        print("결과: %s" % ("통과" if total == 0 else "문제 %d건" % total))
        return 0 if total == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
