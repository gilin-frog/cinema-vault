"""상영시간표 수집기 (사용자 PC에서 하루 한 번 실행).

지원하는 예매처: 디트릭스, 무비이(moviee.co.kr), 타이니티켓(Playwright 설치 필요).
극장 기획전 페이지(programs_url): 아트하우스 모모 → data/showtimes/_programs.json
theaters/ 노트 중 booking_platform이 "디트릭스"(booking_url에 CinemaCd) 또는
"무비이"(booking_url에 thsynid)인 극장의
오늘부터 7일 뒤까지 상영시간표를 받아 data/showtimes/<극장이름>.json 으로 저장한다.
Obsidian Git이 이 파일을 GitHub로 올리면, 사이트 데이터 빌드가 이어서 돈다.

추가 설치 없이 Python 기본 기능만 쓴다. 남은 좌석 수는 매번 바뀌므로 저장하지 않는다.
"""
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

VAULT = Path(__file__).resolve().parent.parent
OUT = VAULT / "data" / "showtimes"
API = "https://www.dtryx.com/cinema/showseq_list.do"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "https://www.dtryx.com/"}
DAYS = 8
KST = dt.timezone(dt.timedelta(hours=9))


def front_value(text, key):
    m = re.search(rf"^{key}:[ \t]*(.*)$", text, re.M)
    if not m:
        return ""
    return m.group(1).strip().strip("\"'")


def dtryx_theaters():
    for path in sorted((VAULT / "theaters").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        if front_value(text, "booking_platform") != "디트릭스":
            continue
        url = front_value(text, "booking_url")
        q = {k.lower(): v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
        if not q.get("cinemacd"):
            continue
        yield {
            "name": front_value(text, "name") or path.stem,
            "cgid": q.get("cgid") or q.get("companyguid", ""),
            "brand": q.get("brandcd", ""),
            "cinema": q["cinemacd"],
        }


def moviee_theaters():
    for path in sorted((VAULT / "theaters").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        if front_value(text, "booking_platform") != "무비이":
            continue
        url = front_value(text, "booking_url")
        q = {k.lower(): v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
        if not q.get("thsynid"):
            continue
        yield {"name": front_value(text, "name") or path.stem, "thsynid": q["thsynid"], "url": url}


def tiny_theaters():
    for path in sorted((VAULT / "theaters").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        url = front_value(text, "booking_url")
        if front_value(text, "booking_platform") == "타이니티켓" and "tinyticket.net/event-manager/" in url:
            yield {"name": front_value(text, "name") or path.stem, "url": url}


# ---- 타이니티켓 ----
# 예매 페이지는 브라우저에서 내용을 그린다. 내부 API는 쓰지 않고, 화면 없는 브라우저(Playwright)로
# 공개 예매 페이지를 열어 사람이 보는 글자를 그대로 읽는다. robots.txt가 이 페이지를 허용한다.
def tiny_page_text(urls):
    from playwright.sync_api import sync_playwright
    out = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(user_agent=UA["User-Agent"], locale="ko-KR")
        for url in urls:
            try:
                page.goto(url, wait_until="networkidle", timeout=60000)
                page.wait_for_selector("text=/schedule \\d{2}:\\d{2}/", timeout=30000)
                out[url] = page.inner_text("body")
            except Exception as e:
                out[url] = e
            time.sleep(2)
        browser.close()
    return out


def parse_tiny(text, today, days):
    """날짜 줄(12/31 목요일) 아래로 [등급] / radio_button_checked제목 / schedule 시작-끝 / (잔여a/b) / 상영관."""
    lines = [ln.strip() for ln in text.splitlines()]
    rows, day = [], None
    for i, ln in enumerate(lines):
        m = re.fullmatch(r"(\d{2})/(\d{2}) .요일", ln)
        if m:
            mo, d = int(m.group(1)), int(m.group(2))
            year = today.year + (1 if mo < today.month else 0)
            try:
                day = dt.date(year, mo, d).isoformat()
            except ValueError:
                day = None
            continue
        if not day or not ln.startswith("radio_button_checked"):
            continue
        sched = re.fullmatch(r"schedule (\d{2}:\d{2})-(\d{2}:\d{2})", lines[i + 1] if i + 1 < len(lines) else "")
        if not sched or day not in days:
            continue
        raw = ln[len("radio_button_checked"):].strip()
        seats = re.fullmatch(r"\(잔여\d+/(\d+)\)", lines[i + 2] if i + 2 < len(lines) else "")
        screen = lines[i + 3] if seats and i + 3 < len(lines) else ""
        info = []
        pre = re.match(r"\[([^\]]+)\]\s*", raw)
        if pre:
            info.append(pre.group(1))
            raw = raw[pre.end():]
        if " + " in raw:
            raw, extra = raw.split(" + ", 1)
            info.append(extra.strip())
        fmt = re.search(r"\s*\((35mm|16mm|70mm|4K|디지털)\)\s*$", raw)
        if fmt:
            raw = raw[:fmt.start()]
        if screen.endswith("_조조"):
            screen = screen[:-3]
            info.append("조조")
        rows.append({"date": day, "start": sched.group(1), "end": sched.group(2), "title": raw.strip(),
                     "screen": screen, "info": ", ".join(info), "format": fmt.group(1) if fmt else "",
                     "seats": int(seats.group(1)) if seats else None})
    rows.sort(key=lambda x: (x["date"], x["start"]))
    return rows


MOVIEE = "https://moviee.co.kr"


def moviee_get(path, params, referer):
    req = urllib.request.Request(MOVIEE + path + "?" + urllib.parse.urlencode(params), headers={
        "User-Agent": UA["User-Agent"], "Referer": referer, "X-Requested-With": "XMLHttpRequest"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_moviee(t, days):
    """무비이: 극장 페이지에서 극장 번호를 읽고, 상영 날짜 목록 → 날짜별 회차를 받는다."""
    page_url = f"{MOVIEE}/Theater/Index?thsynid={t['thsynid']}"
    req = urllib.request.Request(page_url, headers={"User-Agent": UA["User-Agent"]})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8", "replace")
    tid = (re.search(r'var tid = "(\d+)"', html) or [None, t["thsynid"]])[1]
    pid = (re.search(r'"P_ID":"([^"]+)"', html) or [None, "Y24"])[1]
    dates = moviee_get("/api/TicketApi/GetPlayDateList",
                       {"tIdList": tid, "mId": "", "groupCd": -1, "mode": 0, "gId": "", "pId": pid}, page_url)
    want = [d.get("PLAY_DT") for d in (dates.get("ResData") or {}).get("Table") or [] if d.get("PLAY_DT") in days]
    rows, errors = [], []
    for day in want:
        try:
            data = moviee_get("/api/TicketApi/GetPlayTimeList",
                              {"tId": tid, "mId": "", "playDt": day, "ntId": "", "gId": ""}, page_url)
        except Exception as e:
            errors.append(f"{day}: {e}")
            continue
        for o in (data.get("ResData") or {}).get("Table") or []:
            st, en = o.get("PLAY_TIME") or "", o.get("END_TIME") or ""
            fmt = (o.get("SUBTITLE") or "").strip()
            rows.append({
                "date": day,
                "start": st[:2] + ":" + st[2:4] if len(st) >= 4 else st,
                "end": en[:2] + ":" + en[2:4] if len(en) >= 4 else en,
                "title": re.sub(r"\s*\((2D|3D|4K|디지털)\)\s*$", "", (o.get("M_NM") or "").strip()),
                "moviee_movie": o.get("M_ID", ""),
                "screen": o.get("TS_NM", ""),
                "info": {"01": "조조", "02": "심야"}.get(o.get("TIME_TYPE") or "", ""),
                "format": "" if fmt in ("2D", "") else fmt,
                "seats": int(o["SEAT_CNT"]) if str(o.get("SEAT_CNT", "")).isdigit() else None,
            })
        time.sleep(1)
    rows.sort(key=lambda x: (x["date"], x["start"]))
    return rows, errors


def fetch_day(t, day):
    params = {"cgid": t["cgid"], "ssid": "", "tokn": "", "BrandCd": t["brand"],
              "CinemaCd": t["cinema"], "PlaySDT": day, "_": int(time.time() * 1000)}
    req = urllib.request.Request(API + "?" + urllib.parse.urlencode(params), headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    rows = []
    for o in data.get("Showseqlist") or []:
        rows.append({
            "date": day,
            "start": o.get("StartTime", ""),
            "end": o.get("EndTime", ""),
            "title": (o.get("MovieNm") or "").strip(),
            "dtryx_movie": o.get("MovieCd", ""),
            "screen": o.get("ScreenNm", ""),
            "info": o.get("ScreeningInfo", ""),
            "format": o.get("DisplayTypeDetailNm", ""),
            "seats": o.get("TotalSeatCnt"),
        })
    return rows, ("Showseqlist" in data)


# ---- 극장 기획전 목록 페이지 (programs_url) ----
# 지금은 아트하우스 모모(그누보드 게시판)만. robots.txt가 이 페이지를 허용한다.
# 결과는 data/showtimes/_programs.json 에 남기고, 매일 새벽 작업이 기획전 초안으로 만든다.
def program_pages():
    for path in sorted((VAULT / "theaters").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        url = front_value(text, "programs_url")
        if url and "arthousemomo.co.kr/special-program" in url:
            yield {"name": front_value(text, "name") or path.stem, "url": url, "kind": "momo"}


def _ymd(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d))
    except ValueError:
        return None


def parse_momo_dates(title, excerpt):
    """제목 '2027년 1월 9일(토) ~ 1월 30일(토)' 또는 소개 '2026.12.2 - 2027.1.10' 에서 시작·끝 날짜."""
    m = re.search(r"(\d{4})\.(\d{1,2})\.(\d{1,2})\s*[-~]\s*(?:(\d{4})\.)?(\d{1,2})\.(\d{1,2})", excerpt)
    if m:
        y1, m1, d1, y2, m2, d2 = m.groups()
    else:
        m = re.search(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일[^~\-]*[~\-]\s*(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일", title)
        if not m:
            return None, None
        y1, m1, d1, y2, m2, d2 = m.groups()
    start = _ymd(y1, m1, d1)
    if not start:
        return None, None
    y2 = int(y2) if y2 else (start.year + 1 if int(m2) < start.month else start.year)
    return start, _ymd(y2, m2, d2)


def fetch_momo(page, today):
    import html as _html
    req = urllib.request.Request(page["url"], headers={"User-Agent": UA["User-Agent"]})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read().decode("utf-8", "replace")
    return parse_momo(body, page["name"], today)


def parse_momo(body, theater, today):
    import html as _html
    items = []
    blocks = re.findall(r'class="momo-board-list__title">\s*<a href="([^"]+)">\s*(.*?)\s*</a>.*?class="momo-board-list__excerpt"><a[^>]*>(.*?)</a>', body, re.S)
    for url, title, excerpt in blocks:
        title = _html.unescape(re.sub(r"\s+", " ", title)).strip()
        excerpt = _html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", excerpt)).replace("\u200b", "").strip()
        start, end = parse_momo_dates(title, excerpt)
        if not start or not end or end < today:
            continue
        name = re.match(r"\[(.+?)\]", title)
        items.append({"theater": theater, "title": name.group(1) if name else title, "start": start.isoformat(),
                      "end": end.isoformat(), "url": url, "excerpt": excerpt[:300]})
    return items


def main():
    today = dt.datetime.now(KST).date()
    days = [(today + dt.timedelta(days=i)).isoformat() for i in range(DAYS)]
    OUT.mkdir(parents=True, exist_ok=True)
    log = [f"실행: {dt.datetime.now(KST):%Y-%m-%d %H:%M} KST"]
    theaters = list(dtryx_theaters())
    if not theaters:
        log.append("디트릭스 예매 링크가 있는 극장이 없습니다.")
    for t in moviee_theaters():
        try:
            shows, errors = fetch_moviee(t, days)
        except Exception as e:
            log.append(f"FAIL {t['name']}: {e}")
            continue
        if errors and not shows:
            log.append(f"FAIL {t['name']}: {errors[0]}")
            continue
        doc = {"theater": t["name"], "source": "무비이", "from": days[0], "to": days[-1],
               "fetched_at": dt.datetime.now(KST).isoformat(timespec="minutes"), "shows": shows}
        (OUT / f"{t['name']}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        log.append(f"OK   {t['name']}: {len(shows)}회차" + (f" (오류 {len(errors)}일)" if errors else ""))
    tiny = list(tiny_theaters())
    if tiny:
        try:
            texts = tiny_page_text([t["url"] for t in tiny])
        except ImportError:
            texts = None
            for t in tiny:
                log.append(f"SKIP {t['name']}: 타이니티켓 수집에 Playwright 설치가 필요함")
        except Exception as e:
            texts = None
            for t in tiny:
                log.append(f"FAIL {t['name']}: 브라우저 실행 실패 {e}")
        for t in tiny if texts else []:
            got = texts.get(t["url"])
            if isinstance(got, Exception) or got is None:
                log.append(f"FAIL {t['name']}: {got}")
                continue
            shows = parse_tiny(got, today, days)
            doc = {"theater": t["name"], "source": "타이니티켓", "from": days[0], "to": days[-1],
                   "fetched_at": dt.datetime.now(KST).isoformat(timespec="minutes"), "shows": shows}
            (OUT / f"{t['name']}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
            log.append(f"OK   {t['name']}: {len(shows)}회차")
    for t in theaters:
        shows, errors, empty_shape = [], [], 0
        for day in days:
            try:
                rows, ok = fetch_day(t, day)
                shows += rows
                empty_shape += 0 if ok else 1
            except Exception as e:
                errors.append(f"{day}: {e}")
            time.sleep(1)
        if errors and not shows:
            log.append(f"FAIL {t['name']}: {errors[0]}")
            continue
        doc = {"theater": t["name"], "source": "디트릭스", "from": days[0], "to": days[-1],
               "fetched_at": dt.datetime.now(KST).isoformat(timespec="minutes"), "shows": shows}
        (OUT / f"{t['name']}.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        note = f" (응답 형식 다름 {empty_shape}일)" if empty_shape else ""
        note += f" (오류 {len(errors)}일)" if errors else ""
        log.append(f"OK   {t['name']}: {len(shows)}회차{note}")
    programs = []
    for page in program_pages():
        try:
            got = fetch_momo(page, today)
            programs += got
            log.append(f"OK   {page['name']} 기획전 페이지: 진행 중·예정 {len(got)}개")
        except Exception as e:
            log.append(f"FAIL {page['name']} 기획전 페이지: {e}")
    (OUT / "_programs.json").write_text(json.dumps({"fetched_at": dt.datetime.now(KST).isoformat(timespec="minutes"),
                                                    "items": programs}, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / "_last_run.txt").write_text("\n".join(log), encoding="utf-8")
    # Obsidian 「할 일」 노트에서 보이도록 같은 내용을 노트로도 남긴다
    (OUT / "수집 상태.md").write_text("\n".join(["# 상영시간표 수집 상태", "", "PC 수집기가 마지막으로 돈 결과입니다. 실행 날짜가 오늘이 아니면 작업 스케줄러를 확인하세요.", ""] +
                                              [("- " + line) for line in log]) + "\n", encoding="utf-8")
    print("\n".join(log))
    return 0


if __name__ == "__main__":
    sys.exit(main())
