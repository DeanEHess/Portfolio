#!/usr/bin/env python3
"""한국어 표기 검사: 맨 물결표(~), 엠대시(—), 가운데점(·) 나열을 찾는다.

원본은 Learning/productivity/ko-lint/ko_lint.py 하나다. 각 저장소의
.claude/hooks/ko_lint.py는 이 파일의 사본이므로 원본을 고친 뒤 sync.sh로 복사한다.

쓰는 법
  python3 ko_lint.py 파일.md ...          파일 전체를 검사한다(기존 위반 세기).
  python3 ko_lint.py --middot 파일.md     가운데점 나열도 검사한다.
  python3 ko_lint.py --hook [--middot]    Claude Code PostToolUse 훅으로 쓴다.
                                          표준입력의 도구 호출에서 새로 쓴 글만 검사하고,
                                          위반이 있으면 종료 코드 2로 Claude에게 알린다.
"""
import json
import re
import sys

# 코드 영역과 링크 주소는 검사하지 않는다.
INLINE_SKIP = re.compile(r"`[^`\n]*`|\]\([^)\n]*\)|<https?://[^>\n]*>|https?://\S+")
TILDE = re.compile(r"(?<![\\~])~(?![~/])")   # \~, ~~, ~/경로 는 통과
EMDASH = re.compile(r"—")
EMDASH_OK = re.compile(r"엠대시\(—\)|\(—\)")  # 규칙 문장이 기호 자체를 가리키는 경우
MIDDOT_REPOS = ("Private-Financial-Advisor",)   # 가운데점 나열도 검사하는 저장소
MIDDOT = re.compile(r"[가-힣A-Za-z0-9]+(?:\s*·\s*[가-힣A-Za-z0-9]+){1,}")


def lines_to_check(text):
    """frontmatter와 코드 블록을 뺀 (줄 번호, 줄) 목록을 돌려준다."""
    out, fence, front = [], None, False
    for i, line in enumerate(text.split("\n"), 1):
        s = line.strip()
        if i == 1 and s == "---":
            front = True
            continue
        if front:
            if s in ("---", "..."):
                front = False
            continue
        m = re.match(r"(`{3,}|~{3,})", s)
        if m:
            if fence is None:
                fence = m.group(1)[0] * 3
            elif s.startswith(fence):
                fence = None
            continue
        if fence is None and not line.startswith("    "):
            out.append((i, line))
    return out


def check(text, middot=False):
    problems = []
    for no, line in lines_to_check(text):
        body = INLINE_SKIP.sub(" ", line)
        if TILDE.search(body):
            problems.append((no, "맨 ~ 는 \\~ 로 쓴다", line))
        if EMDASH.search(EMDASH_OK.sub("", body)):
            problems.append((no, "엠대시(—) 대신 콜론이나 접속사를 쓴다", line))
        if middot and MIDDOT.search(body):
            problems.append((no, "가운데점(·) 나열 대신 쉼표나 '와/과'로 푼다(고유명사는 예외)", line))
    return problems


def report(name, problems):
    for no, msg, line in problems:
        snippet = line.strip()
        if len(snippet) > 80:
            snippet = snippet[:78] + "…"
        print(f"{name}:{no}: {msg}\n    {snippet}", file=sys.stderr)


def hook(middot):
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    if not path.endswith(".md"):
        return 0
    # 여러 저장소를 한 세션에 붙이면 위 폴더의 훅 하나가 모든 저장소를 맡으므로, 경로로 판단한다.
    if any(f"/{r}/" in path for r in MIDDOT_REPOS):
        middot = True
    if "content" in ti:                     # Write: 파일 전체
        parts = [ti["content"]]
    elif "edits" in ti:                     # MultiEdit
        parts = [e.get("new_string", "") for e in ti["edits"]]
    else:                                   # Edit: 바꾼 부분만
        parts = [ti.get("new_string", "")]
    problems = []
    for p in parts:
        problems += check(p, middot)
    if not problems:
        return 0
    print(f"한국어 표기 검사에서 {len(problems)}건이 걸렸다. 방금 쓴 부분을 고친다.", file=sys.stderr)
    report(path.rsplit("/", 1)[-1] + "(방금 쓴 부분)", problems)
    return 2


def main(argv):
    middot = "--middot" in argv
    if "--hook" in argv:
        return hook(middot)
    files = [a for a in argv if not a.startswith("--")]
    total = 0
    for f in files:
        try:
            text = open(f, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError):
            continue
        ps = check(text, middot)
        total += len(ps)
        report(f, ps)
    print(f"{len(files)}개 파일, {total}건", file=sys.stderr)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
