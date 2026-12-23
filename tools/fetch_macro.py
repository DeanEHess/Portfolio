#!/usr/bin/env python3
"""지표 탭이 읽는 data/macro.json을 만든다. 표준 라이브러리만 쓰고 API 키는 필요 없다.

실행: python3 tools/fetch_macro.py        (.github/workflows/macro.yml이 하루 한 번 돌린다)

- 수치는 FRED(세인트루이스 연은), 발표 일정은 뉴욕 연은 달력에서 받는다.
- 이 저장소는 공개다. FRED 페이지에 "Pre-Approval Required"로 표시된 시리즈(ICE BofA 스프레드, 나스닥100 등)는
  재게시가 금지돼 있으므로 여기에 추가하지 않는다. 개인 보유 정보도 넣지 않는다.
- 어떤 시리즈를 받지 못하면 지난번 값을 그대로 둔다. 화면이 기준일을 보고 오래된 값이라고 표시한다.
"""
import concurrent.futures as cf
import csv
import datetime as dt
import html
import io
import json
import os
import re
import sys
import time
import urllib.request

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "macro.json")

# id: (FRED 시리즈, 변환, 남길 점 개수, 전월 대비를 구할 계절조정 시리즈)
# CPI의 전년 대비는 공식 발표와 같게 계절조정하지 않은 지수로 구한다.
SERIES = {
    "cpi": ("CPIAUCNS", "yoy", 13, "CPIAUCSL"),
    "core_cpi": ("CPILFENS", "yoy", 13, "CPILFESL"),
    "pce": ("PCEPI", "yoy", 13, "PCEPI"),
    "core_pce": ("PCEPILFE", "yoy", 13, "PCEPILFE"),
    "core_ppi": ("PPIFES", "yoy", 13, "PPIFES"),
    "bei10": ("T10YIE", "level", 250, None),
    "fed": ("DFEDTARU", "level", 365, None),
    "us2": ("DGS2", "level", 250, None),
    "us10": ("DGS10", "level", 250, None),
    "us30": ("DGS30", "level", 250, None),
    "curve": ("T10Y2Y", "level", 250, None),
    "real10": ("DFII10", "level", 250, None),
    "unemp": ("UNRATE", "level", 13, None),
    "payrolls": ("PAYEMS", "diff", 13, None),
    "claims": ("ICSA", "level", 52, None),
    "retail": ("RSAFS", "mom", 13, None),
    "sentiment": ("UMCSENT", "level", 13, None),
    "gdp": ("A191RL1Q225SBEA", "level", 8, None),
    "baa": ("BAA10Y", "level", 250, None),
    "nfci": ("NFCI", "level", 52, None),
    "vix": ("VIXCLS", "level", 250, None),
    "usdjpy": ("DEXJPUS", "level", 250, None),
    "brent": ("DCOILBRENTEU", "level", 250, None),
}
# 뉴욕 연은 달력에 적힌 발표 이름 → 그 발표로 바뀌는 지표
RELEASES = {
    "Consumer Price Index": ["cpi", "core_cpi"],
    "Personal Income and the PCE Deflator": ["pce", "core_pce"],
    "Producer Price Index (PPI)": ["core_ppi"],
    "Employment Situation": ["unemp", "payrolls"],
    "Initial Claims": ["claims"],
    "Advance Retail Sales": ["retail"],
    "Michigan Consumer Survey (Preliminary)": ["sentiment"],
    "Michigan Consumer Survey (Final)": ["sentiment"],
    "Gross Domestic Product": ["gdp"],
}
NYFED = "https://www.newyorkfed.org/research/calendars/"
# 금리를 결정하는 회의의 둘째 날. 연준이 자동 접속을 막아서 직접 적는다. 해마다 연말에 다음 해 날짜를 추가한다.
# 출처: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm (2026-12-23 확인, 10월 26~27일은 전략 회의라 뺐다)
FOMC = ["2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17"]


def get(url, tries=3):
    for i in range(tries):
        try:
            # User-Agent는 파이썬 기본값을 쓴다. FRED는 처음 보는 이름을 붙이면 연결을 끊는다(2026-12-23 확인).
            with urllib.request.urlopen(url, timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            err = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"{url}: {err}")


def fred(sid, start):
    rows = list(csv.reader(io.StringIO(get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start}"))))
    if not rows or rows[0][0] != "observation_date":
        raise RuntimeError(f"{sid}: CSV가 아니다")
    pts = [(d, float(v)) for d, v in rows[1:] if v not in ("", ".")]
    if not pts:
        raise RuntimeError(f"{sid}: 값이 없다")
    return pts


def month_before(day, n):
    y, m = int(day[:4]), int(day[5:7]) - n
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y}-{m:02d}-01"


def transform(pts, how):
    """빠진 달(예: 2025년 10월 CPI)이 있으면 그 달과 비교해야 하는 값은 만들지 않는다."""
    if how == "level":
        return pts
    by = dict(pts)
    back = 12 if how == "yoy" else 1
    out = []
    for d, v in pts:
        p = by.get(month_before(d, back))
        if p is not None:
            out.append((d, v - p if how == "diff" else (v / p - 1) * 100))
    return out


def build(key, today):
    sid, how, keep, mom = SERIES[key]
    start = (today - dt.timedelta(days=1000)).isoformat()
    pts = [(d, round(v, 3)) for d, v in transform(fred(sid, start), how)][-keep:]
    if not pts:
        raise RuntimeError(f"{sid}: 계산할 값이 없다")
    item = {"id": sid, "p": [list(p) for p in pts]}
    if mom:
        m = transform(fred(mom, start), "mom")
        if m:
            item["mom"] = [m[-1][0], round(m[-1][1], 2)]
    return item


def text_cells(page):
    page = re.sub(r"<(script|style).*?</\1>", "", page, flags=re.S)
    return [c.strip() for c in html.unescape(re.sub(r"<[^>]+>", "\n", page)).split("\n") if c.strip()]


def parse_nyfed(page):
    """[(날짜, 발표 이름)]. 달력은 'December 2026' 뒤에 날짜(두 자리)와 발표 이름이 차례로 나온다."""
    out, base, day = [], None, None
    for c in text_cells(page):
        m = re.fullmatch(r"(January|February|March|April|May|June|July|August|September|October|November|December) (\d{4})", c)
        if m and base is None:
            base = dt.datetime.strptime(c, "%B %Y").date()
        elif base and re.fullmatch(r"\d{2}", c):
            day = base.replace(day=int(c))
        elif base and day:
            if c.startswith("Key:"):
                break
            out.append((day.isoformat(), c))
    return out


def next_releases(today):
    months = [today, (today.replace(day=1) + dt.timedelta(days=32)).replace(day=1)]
    events = []
    for i, m in enumerate(months):
        try:
            events += parse_nyfed(get(NYFED + ("nationalecon_cal" if i == 0 else f"i-{m:%b%y}".lower())))
        except Exception as e:
            print("일정", e, file=sys.stderr)
    out = {}
    for day, name in sorted(events):
        for rel, keys in RELEASES.items():
            if day >= today.isoformat() and (name == rel or rel == "Gross Domestic Product" and name.startswith(rel)):
                for k in keys:
                    out.setdefault(k, day)
    fomc = next((d for d in FOMC if d >= today.isoformat()), None)
    if fomc:
        out["fed"] = fomc
    return out


def main():
    now = dt.datetime.now(dt.timezone.utc)
    today = (now - dt.timedelta(hours=5)).date()  # 발표일은 미국 동부 날짜다
    try:
        old = json.load(open(OUT, encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    items, failed = dict(old.get("items", {})), []
    with cf.ThreadPoolExecutor(4) as ex:
        jobs = {k: ex.submit(build, k, today) for k in SERIES}
    for k, j in jobs.items():
        try:
            items[k] = j.result()
        except Exception as e:
            failed.append(k)
            print("실패", k, e, file=sys.stderr)
    items = {k: items[k] for k in SERIES if k in items}
    keep = {k: d for k, d in old.get("next", {}).items() if d >= today.isoformat()}
    nxt = {**keep, **next_releases(today)}
    print(f"{len(SERIES) - len(failed)}/{len(SERIES)}개 지표, 일정 {len(nxt)}개")
    if (items, nxt) != (old.get("items"), old.get("next")):
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump({"updated": now.isoformat(timespec="minutes"), "next": nxt, "items": items}, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
    return 1 if len(failed) > len(SERIES) // 2 else 0


if __name__ == "__main__":
    sys.exit(main())
