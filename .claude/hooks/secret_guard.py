#!/usr/bin/env python3
"""비밀 값 검사: git commit 직전에 키, 토큰, 개인키, 계좌번호가 들어가는지 본다.

원본은 Learning/productivity/hooks/secret_guard.py다. 패턴은 PFA tools/commit_guard.py에서 가져왔다.
commit_guard.py는 이미 올라간 커밋을 사후에 검사하고, 이 훅은 Claude가 커밋하기 전에 막는다.

쓰는 법
  python3 secret_guard.py --hook   Claude Code PreToolUse(Bash) 훅. 명령에 git commit이 있으면
                                   작업 폴더 아래 저장소들의 바뀐 줄(스테이징 안 한 것과 새 파일 포함)을
                                   검사하고, 걸리면 종료 코드 2로 명령을 막는다.
  python3 secret_guard.py 폴더...  그 폴더의 저장소를 같은 방식으로 검사한다.
"""
import json
import os
import re
import subprocess
import sys

PATTERNS = [
    ("토스 API 키", re.compile(r"ts[sc]k_(?:live|test)_[A-Za-z0-9]{10,}")),
    ("깃허브 토큰", re.compile(r"(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")),
    ("Anthropic, OpenAI 키", re.compile(r"sk-(?:ant-)?[A-Za-z0-9_\-]{24,}")),
    ("구글 API 키", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("개인키", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Bearer 토큰", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{24,}")),
    ("키, 비밀값 대입", re.compile(r"(?i)(?:secret|access|api|client)[_\- ]?(?:key|secret|token|id)\W{0,6}[:=]\W{0,6}([A-Za-z0-9_\-]{20,})")),
    ("계좌번호", re.compile(r"(?<![\d-])(?:\d{3}-\d{2}-\d{6}|\d{8}-\d{2})(?![\d-])")),
]
SKIP_FILES = ("secret_guard.py", "commit_guard.py")  # 패턴 자체를 담은 파일


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, "-c", "core.quotepath=false", *args],
                       capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def added_lines(repo):
    """HEAD 대비 바뀐 줄과 추적 안 하는 새 파일의 줄을 (파일, 줄) 로 돌려준다."""
    out, cur = [], None
    for line in git(repo, "diff", "HEAD", "-U0", "--no-color").split("\n"):
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and cur:
            out.append((cur, line[1:]))
    for f in git(repo, "ls-files", "--others", "--exclude-standard").split("\n"):
        p = os.path.join(repo, f)
        if f and os.path.isfile(p) and os.path.getsize(p) < 2_000_000:
            try:
                out += [(f, l) for l in open(p, encoding="utf-8").read().split("\n")]
            except UnicodeDecodeError:
                pass
    return out


def repos_under(root):
    found = [root] if os.path.isdir(os.path.join(root, ".git")) else []
    try:
        for d in sorted(os.listdir(root)):
            p = os.path.join(root, d)
            if os.path.isdir(os.path.join(p, ".git")):
                found.append(p)
    except OSError:
        pass
    return found


def scan(roots):
    hits = []
    for root in roots:
        for repo in repos_under(root):
            for f, line in added_lines(repo):
                if f.endswith(SKIP_FILES):
                    continue
                for name, pat in PATTERNS:
                    m = pat.search(line)
                    if m:
                        v = m.group(m.lastindex or 0)
                        hits.append(f"{os.path.basename(repo)}/{f}: {name} {v[:4]}{'*' * 8}")
    return hits


def main(argv):
    if "--hook" in argv:
        try:
            data = json.load(sys.stdin)
        except ValueError:
            return 0
        cmd = (data.get("tool_input") or {}).get("command", "")
        if not re.search(r"\bgit\b[^|;&]*\bcommit\b", cmd):
            return 0
        roots = [data.get("cwd") or os.getcwd()]
        proj = os.environ.get("CLAUDE_PROJECT_DIR")
        if proj and proj not in roots:
            roots.append(proj)
    else:
        roots = [a for a in argv if not a.startswith("--")] or [os.getcwd()]
    hits = scan(roots)
    if not hits:
        return 0
    print("비밀 값으로 보이는 문자열이 있어서 커밋을 막았다. 값을 지우거나 .gitignore로 빼고 다시 커밋한다."
          " 오탐이면 사용자에게 확인을 받는다.", file=sys.stderr)
    for h in sorted(set(hits))[:20]:
        print("  " + h, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
