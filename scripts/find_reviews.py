"""리뷰 후보 찾기 (매일 새벽, enrich.yml).

두 곳에서 리뷰 글 링크를 찾아 영화 노트의 `review_candidates` 칸에 넣는다.
사이트에는 나가지 않는다. 주인이 확인하고 `reviews` 칸으로 옮긴 것만 나간다.

1. RSS: `설정/리뷰 사이트.md` 표의 사이트들이 새로 올린 글. 제목이 영화 제목과 맞으면 후보.
   표의 RSS 칸이 비어 있으면 사이트 첫 화면에서 RSS 주소를 찾아 본다.
3. 네이버 검색 API (NAVER API HUB, 웹문서·뉴스): 한국어 제목 + "리뷰"로 찾고, 표에 있는 사이트 주소만 남긴다.
   NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 이 없으면 건너뛴다. 영화마다 NAVER_RECHECK_DAYS 동안 다시 찾지 않는다.
2. 위키백과: TMDB 번호로 위키데이터에서 영화 문서를 찾고, 영어·한국어 위키백과 문서의
   바깥 링크 중 표에 있는 사이트 링크만 후보로 남긴다. (공식 API만 쓴다)

한 번 후보로 올린 주소는 data/review_state.json 에 기억해서, 지워도 다시 올리지 않는다.
"""
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vaultlib import FRONT  # noqa: E402

import yaml  # noqa: E402

UA = "cinema-vault-review-finder/1.0 (https://github.com/gilin-frog; personal film site)"
WIKI_PER_RUN = 60          # 하루에 위키백과로 확인할 영화 수
WIKI_RECHECK_DAYS = 60     # 한 영화를 다시 확인하기까지 쉬는 날
NAVER_PER_RUN = 60         # 하루에 네이버로 찾을 영화 수 (영화당 2번 조회, 하루 한도 25,000번)
NAVER_RECHECK_DAYS = 30
KST = dt.timezone(dt.timedelta(hours=9))
# 이 사이트들은 영화 소개 페이지도 많아서, 리뷰가 있는 경로만 후보로 삼는다
REVIEW_PATHS = {"letterboxd.com": "/journal/", "mubi.com": "/notebook/"}


def get(url, params=None, accept="*/*", timeout=20):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    # 쿠키를 받아야 넘어가는 사이트가 있어서(같은 주소로 계속 돌려보냄) 쿠키를 기억한다
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    with opener.open(req, timeout=timeout) as r:
        return r.read()


def get_json(url, params=None):
    return json.loads(get(url, params, accept="application/json"))


def host_of(url):
    return re.sub(r"^https?://", "", url).split("/")[0].lower().removeprefix("www.")


def norm(s):
    s = html.unescape(str(s or "")).lower()
    s = re.sub(r"[‘’'`\"“”]", "", s)
    return re.sub(r"[^0-9a-z가-힣]+", " ", s).strip()


# ---- 설정/리뷰 사이트.md ----
def read_sites(vault):
    """표 → [{name, domain, lang, rss}] (RSS 칸은 4번째, 없어도 된다)"""
    path = Path(vault) / "설정" / "리뷰 사이트.md"
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 3 and "." in cells[1] and not set(cells[1]) <= set("-: "):
            out.append({"name": cells[0], "domain": cells[1].lower().removeprefix("www."), "lang": cells[2],
                        "rss": cells[3] if len(cells) > 3 and cells[3].startswith("http") else ""})
    return out


def site_for(url, sites):
    h = host_of(url)
    return next((s for s in sites if h == s["domain"] or h.endswith("." + s["domain"])), None)


# ---- 영화 노트 ----
def read_films(vault):
    films = []
    for path in sorted((Path(vault) / "films").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        m = FRONT.match(text)
        if not m:
            continue
        try:
            data = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            continue
        if data.get("type") != "film" or data.get("approved") is not True:
            continue
        films.append({"path": path, "data": data})
    return films


def urls_in(raw):
    out = []
    for item in raw or []:
        m = re.search(r"https?://\S+", str(item))
        if m:
            out.append(m.group(0))
    return out


def add_candidates(path, lines):
    """review_candidates 칸에 줄을 더한다 (다른 칸은 건드리지 않는다)."""
    text = path.read_text(encoding="utf-8")
    m = FRONT.match(text)
    front = m.group(1)
    data = yaml.safe_load(front) or {}
    have = [str(x) for x in (data.get("review_candidates") or [])]
    new = have + [x for x in lines if x not in have]
    if new == have:
        return False
    block = "review_candidates:\n" + "\n".join("  - " + json.dumps(x, ensure_ascii=False) for x in new)
    pat = re.compile(r"^review_candidates:[^\n]*(?:\n[ \t]+-[^\n]*)*", re.M)
    front = pat.sub(lambda _: block, front, count=1) if pat.search(front) else front.rstrip("\n") + "\n" + block
    path.write_text(text[:m.start(1)] + front + text[m.end(1):], encoding="utf-8")
    return True


# ---- 1. RSS ----
def find_feed(site):
    if site["rss"]:
        return site["rss"]
    try:
        page = get("https://" + site["domain"] + "/", accept="text/html").decode("utf-8", "replace")
    except Exception as err:  # noqa: BLE001
        print(f"  {site['name']}: 첫 화면을 못 읽음 ({err})")
        return ""
    for tag in re.findall(r"<link[^>]+>", page, re.I):
        if re.search(r'type=["\']application/(rss|atom)\+xml', tag, re.I):
            m = re.search(r'href=["\']([^"\']+)', tag, re.I)
            if m:
                return urllib.parse.urljoin("https://" + site["domain"] + "/", html.unescape(m.group(1)))
    print(f"  {site['name']}: RSS 주소를 못 찾음 (표의 RSS 칸에 직접 적을 수 있음)")
    return ""


def feed_items(xml_bytes):
    root = ET.fromstring(xml_bytes)
    items = []
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        title, link = "", ""
        for ch in it:
            t = ch.tag.split("}")[-1]
            if t == "title":
                title = (ch.text or "").strip()
            elif t == "link":
                link = (ch.text or "").strip() or ch.get("href", "")
        if title and link:
            items.append((html.unescape(title), link))
    return items


def match_film(title, films, lang):
    """글 제목이 영화 제목으로 시작하거나 '제목 review' 꼴이면 그 영화."""
    t = norm(title)
    best = None
    for f in films:
        d = f["data"]
        names = [d.get("title_en"), d.get("title_original")] if lang != "KO" else [d.get("title_ko")]
        for n in names:
            n = norm(n)
            if len(n) < 4:
                continue
            if t == n or t.startswith(n + " ") or re.search(r"(^| )" + re.escape(n) + r" (review|리뷰|평)( |$)", t):
                if not best or len(n) > best[1]:
                    best = (f, len(n))
    return best[0] if best else None


def from_rss(sites, films, seen):
    found = {}
    for s in sites:
        url = find_feed(s)
        if not url:
            continue
        try:
            items = feed_items(get(url, accept="application/rss+xml, application/atom+xml, text/xml"))
        except Exception as err:  # noqa: BLE001
            print(f"  {s['name']}: RSS를 못 읽음 ({err})")
            continue
        n = 0
        for title, link in items:
            if link in seen:
                continue
            f = match_film(title, films, s["lang"])
            if f:
                found.setdefault(f["path"], []).append(f"{s['name']} · {title} | {link}")
                seen[link] = "rss"
                n += 1
        print(f"  {s['name']}: 글 {len(items)}개 중 후보 {n}개")
        time.sleep(1)
    return found


# ---- 2. 위키백과 ----
def wiki_pages(tmdb_id):
    """TMDB 번호 → {'en': 제목, 'ko': 제목} (위키데이터 P4947)"""
    r = get_json("https://www.wikidata.org/w/api.php", {
        "action": "query", "list": "search", "srsearch": f"haswbstatement:P4947={tmdb_id}", "format": "json"})
    hits = r.get("query", {}).get("search", [])
    if not hits:
        return {}
    q = hits[0]["title"]
    e = get_json("https://www.wikidata.org/w/api.php", {
        "action": "wbgetentities", "ids": q, "props": "sitelinks", "sitefilter": "enwiki|kowiki", "format": "json"})
    links = e.get("entities", {}).get(q, {}).get("sitelinks", {})
    return {k[:2]: v["title"] for k, v in links.items()}


def wiki_links(lang, title):
    r = get_json(f"https://{lang}.wikipedia.org/w/api.php", {
        "action": "parse", "page": title, "prop": "externallinks", "format": "json", "redirects": 1})
    return r.get("parse", {}).get("externallinks", [])


def from_wiki(films, sites, seen, state, today):
    found = {}
    checked = state.setdefault("wiki_checked", {})
    todo = []
    for f in films:
        tid = f["data"].get("tmdb_id")
        if not tid:
            continue
        last = checked.get(str(tid))
        if last and (today - dt.date.fromisoformat(last)).days < WIKI_RECHECK_DAYS:
            continue
        todo.append(f)
    # 개봉 일정·상영 중인 영화부터
    todo.sort(key=lambda f: (not f["data"].get("in_releases"), str(f["data"].get("release_kr") or "")), reverse=False)
    for f in todo[:WIKI_PER_RUN]:
        tid = str(f["data"]["tmdb_id"])
        try:
            pages = wiki_pages(tid)
            for lang, title in pages.items():
                for link in wiki_links(lang, title):
                    link = link if link.startswith("http") else "https:" + link
                    s = site_for(link, sites)
                    if not s or link in seen or urllib.parse.urlparse(link).path in ("", "/"):
                        continue
                    if REVIEW_PATHS.get(s["domain"]) and REVIEW_PATHS[s["domain"]] not in link:
                        continue
                    found.setdefault(f["path"], []).append(f"{s['name']} (위키백과에서 찾음) | {link}")
                    seen[link] = "wiki"
                time.sleep(0.5)
            checked[tid] = today.isoformat()
        except Exception as err:  # noqa: BLE001
            print(f"  위키백과 확인 실패 (TMDB {tid}): {err}")
        time.sleep(0.5)
    print(f"  위키백과: 영화 {min(len(todo), WIKI_PER_RUN)}편 확인, 후보 {sum(len(v) for v in found.values())}개")
    return found


# ---- 3. 네이버 검색 ----
def naver_search(kind, query, cid, secret):
    # 2026년 7월부터 새 검색 키는 네이버 클라우드의 NAVER API HUB에서만 발급된다
    url = f"https://naverapihub.apigw.ntruss.com/search/v1/{kind}?" + urllib.parse.urlencode(
        {"query": query, "display": 30})
    req = urllib.request.Request(url, headers={"X-NCP-APIGW-API-KEY-ID": cid, "X-NCP-APIGW-API-KEY": secret,
                                               "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read()).get("items", [])


def from_naver(films, sites, seen, state, today, search=None):
    import os
    cid = os.environ.get("NAVER_CLIENT_ID", "").strip()
    secret = os.environ.get("NAVER_CLIENT_SECRET", "").strip()
    if not (cid and secret) and not search:
        print("  네이버: 키 없음, 건너뜀")
        return {}
    search = search or (lambda kind, q: naver_search(kind, q, cid, secret))
    found = {}
    checked = state.setdefault("naver_checked", {})
    todo = []
    for f in films:
        name = str(f["data"].get("title_ko") or "").strip()
        last = checked.get(f["path"].stem)
        if len(norm(name)) < 2 or (last and (today - dt.date.fromisoformat(last)).days < NAVER_RECHECK_DAYS):
            continue
        todo.append(f)
    todo.sort(key=lambda f: (not f["data"].get("in_releases"), checked.get(f["path"].stem, "")))
    for f in todo[:NAVER_PER_RUN]:
        name = str(f["data"]["title_ko"]).strip()
        try:
            for kind in ("webkr", "news"):
                for it in search(kind, f"{name} 리뷰"):
                    link = it.get("originallink") or it.get("link") or ""
                    title = html.unescape(re.sub(r"<[^>]+>", "", it.get("title", ""))).strip()
                    s = site_for(link, sites)
                    if not s or link in seen or norm(name) not in norm(title):
                        continue
                    if REVIEW_PATHS.get(s["domain"]) and REVIEW_PATHS[s["domain"]] not in link:
                        continue
                    found.setdefault(f["path"], []).append(f"{s['name']} · {title} (네이버에서 찾음) | {link}")
                    seen[link] = "naver"
                time.sleep(0.2)
            checked[f["path"].stem] = today.isoformat()
        except Exception as err:  # noqa: BLE001
            print(f"  네이버 검색 실패 ({name}): {err}")
    print(f"  네이버: 영화 {min(len(todo), NAVER_PER_RUN)}편 확인, 후보 {sum(len(v) for v in found.values())}개")
    return found


def main(vault):
    vault = Path(vault)
    state_path = vault / "data" / "review_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    seen = state.setdefault("seen", {})
    sites = read_sites(vault)
    films = read_films(vault)
    # 이미 reviews·후보에 있는 주소는 다시 올리지 않는다
    for f in films:
        for u in urls_in(f["data"].get("reviews")) + urls_in(f["data"].get("review_candidates")):
            seen.setdefault(u, "note")
    today = dt.datetime.now(KST).date()
    print(f"리뷰 사이트 {len(sites)}곳, 영화 {len(films)}편")
    found = {}
    for part in (from_rss(sites, films, seen), from_wiki(films, sites, seen, state, today),
                 from_naver(films, sites, seen, state, today)):
        for p, lines in part.items():
            found.setdefault(p, []).extend(lines)
    changed = sum(1 for p, lines in found.items() if add_candidates(p, lines))
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"리뷰 후보를 넣은 영화 {changed}편")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
