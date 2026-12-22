"""Fill EMPTY fields in film notes from KOBIS and TMDB. Never overwrites a value.

Usage: python enrich_films.py <vault_dir>
Env: KOBIS_API_KEY, TMDB_API_KEY (either may be missing; that source is skipped)

속도·절약 규칙
- 빈 칸이 없는 영화는 KOBIS·TMDB에 묻지 않는다.
- 3일 연속 아무것도 못 채운 영화는 일주일에 한 번만 다시 찾는다.
  (노트를 고치면 바로 다시 찾는다.) 기록: data/enrich_state.json
- KOBIS 영화 정보는 data/kobis_cache.json에 7일 동안 저장해 두고 다시 묻지 않는다.
- 상영작 자동등록 노트가 최근(30일 전~앞으로) 개봉한 신작이면 개봉 일정에 넣는다.
"""
import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vaultlib import FRONT, split_note  # noqa: E402

import yaml  # noqa: E402

KOBIS_URL = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieInfo.json"
KOBIS_LIST_URL = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieList.json"
TMDB_SEARCH = "https://api.themoviedb.org/3/search/movie"
TMDB_MOVIE = "https://api.themoviedb.org/3/movie/"
POSTER_BASE = "https://image.tmdb.org/t/p/w185"
MAX_CAST = 4
KOBIS_FIELDS = ("title_ko", "title_en", "director", "director_en", "cast", "country", "runtime", "release_kr")
MISS_LIMIT = 3        # 이만큼 연속으로 못 채우면
REST_DAYS = 7         # 이 기간마다 한 번만 다시 찾는다
CACHE_DAYS = 7        # KOBIS 정보 저장 기간
NEW_BEFORE, NEW_AFTER = 30, 365   # 오늘 기준 개봉일이 이 범위면 신작으로 본다
NEW_TAG = "자동/신작판별"


def get_json(url, params):
    full = url + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(full, timeout=20) as resp:
        return json.load(resp)


def is_empty(value):
    return value is None or value == "" or value == []


def render(key, value):
    """One frontmatter entry in the same style the vault uses."""
    if isinstance(value, list):
        lines = [f"{key}:"] + [f"  - {json.dumps(v, ensure_ascii=False)}" for v in value]
        return "\n".join(lines)
    if isinstance(value, int):
        return f"{key}: {value}"
    if key in ("release_kr",):
        return f"{key}: {value}"
    return f"{key}: {json.dumps(value, ensure_ascii=False)}"


def set_empty_fields(text, updates):
    """Replace only empty `key:` / `key: []` lines; add keys that are missing."""
    m = FRONT.match(text)
    if not m or not updates:
        return text
    front = m.group(1)
    for key, value in updates.items():
        pattern = re.compile(rf"^{re.escape(key)}:[ \t]*(\[\])?[ \t]*$", re.M)
        new_line = render(key, value)
        if pattern.search(front):
            front = pattern.sub(lambda _: new_line, front, count=1)
        elif not re.search(rf"^{re.escape(key)}:", front, re.M):
            front = front.rstrip("\n") + "\n" + new_line
    return text[:m.start(1)] + front + text[m.end(1):]


def from_kobis(code, key):
    info = get_json(KOBIS_URL, {"key": key, "movieCd": code})
    if "faultInfo" in info:
        fault = info["faultInfo"]
        raise RuntimeError(f"KOBIS 오류 {fault.get('errorCode')}: {fault.get('message')}")
    movie = info.get("movieInfoResult", {}).get("movieInfo") or {}
    if not movie:
        return {}
    open_dt = movie.get("openDt") or ""
    show_tm = movie.get("showTm") or ""
    return {
        "title_ko": movie.get("movieNm") or None,
        "title_en": movie.get("movieNmEn") or None,
        "director": [d["peopleNm"] for d in movie.get("directors", []) if d.get("peopleNm")],
        "director_en": [d["peopleNmEn"] for d in movie.get("directors", []) if d.get("peopleNmEn")],
        "cast": [a["peopleNm"] for a in movie.get("actors", [])[:MAX_CAST] if a.get("peopleNm")],
        "country": [n["nationNm"] for n in movie.get("nations", []) if n.get("nationNm")],
        "runtime": int(show_tm) if show_tm.isdigit() else None,
        "release_kr": f"{open_dt[:4]}-{open_dt[4:6]}-{open_dt[6:8]}" if len(open_dt) == 8 else None,
    }


def norm(s):
    return re.sub(r"[\W_]+", "", (s or "").lower())


def find_kobis_code(data, key):
    """Look up a KOBIS code by Korean title. Returns '' unless the match is safe:
    exactly one same-title film, or one whose open date matches the note."""
    title = data.get("title_ko") or ""
    if not title:
        return ""
    res = get_json(KOBIS_LIST_URL, {"key": key, "movieNm": title, "itemPerPage": 50})
    if "faultInfo" in res:
        fault = res["faultInfo"]
        raise RuntimeError(f"KOBIS 오류 {fault.get('errorCode')}: {fault.get('message')}")
    hits = [m for m in res.get("movieListResult", {}).get("movieList", [])
            if norm(m.get("movieNm")) == norm(title)]
    year = str(data.get("year") or "").strip()
    if year:
        # 연도 힌트가 있으면 제작연도나 개봉연도가 같은 것 하나만 인정
        same = [m for m in hits if m.get("prdtYear") == year or (m.get("openDt") or "").startswith(year)]
        return same[0].get("movieCd", "") if len(same) == 1 else ""
    if len(hits) == 1:
        return hits[0].get("movieCd", "")
    date = str(data.get("release_kr") or "").replace("-", "")
    month = date[:6] or str(data.get("release_month") or "").replace("-", "")
    for prefix in [p for p in (date, month) if p]:
        same = [m for m in hits if (m.get("openDt") or "").startswith(prefix)]
        if len(same) == 1:
            return same[0].get("movieCd", "")
    return ""


def from_tmdb(data, key):
    """Search TMDB; accept only an exact title match to avoid wrong posters."""
    wanted = {norm(data.get("title_en")), norm(data.get("title_ko"))} - {""}
    year = str(data.get("year") or "").strip()
    for query in [data.get("title_en"), data.get("title_ko")]:
        if not query:
            continue
        params = {"api_key": key, "query": query, "language": "ko-KR"}
        if year:
            params["year"] = year
        res = get_json(TMDB_SEARCH, params)
        for hit in res.get("results", [])[:5]:
            titles = {norm(hit.get("title")), norm(hit.get("original_title"))}
            if year and not (hit.get("release_date") or "").startswith(year):
                continue
            if titles & wanted:
                out = {"tmdb_id": hit.get("id")}
                if hit.get("poster_path"):
                    out["poster"] = POSTER_BASE + hit["poster_path"]
                return out
    return {}


def from_tmdb_id(tmdb_id, key):
    """tmdb_id가 이미 적혀 있으면 그 번호의 포스터만 가져온다 (잘못된 포스터 고치기용)."""
    movie = get_json(TMDB_MOVIE + str(tmdb_id), {"api_key": key, "language": "ko-KR"})
    return {"poster": POSTER_BASE + movie["poster_path"]} if movie.get("poster_path") else {}


def enrich_note(path, kobis_key, tmdb_key, fetch_kobis=from_kobis, fetch_tmdb=from_tmdb,
                lookup_code=find_kobis_code):
    text = path.read_text(encoding="utf-8")
    front, _ = split_note(text)
    data = yaml.safe_load(front) or {}
    if data.get("type") != "film":
        return []
    found = {}
    code = str(data.get("kobis_code") or "").strip()
    if kobis_key and not code and any(is_empty(data.get(k)) for k in KOBIS_FIELDS + ("kobis_code",)):
        code = lookup_code(data, kobis_key)
        if code:
            found["kobis_code"] = code
    kobis_needed = any(is_empty(data.get(k)) for k in KOBIS_FIELDS)
    if kobis_key and code and kobis_needed:
        found.update({k: v for k, v in fetch_kobis(code, kobis_key).items() if not is_empty(v)})
    merged = dict(data)
    for k, v in found.items():
        if is_empty(merged.get(k)):
            merged[k] = v
    if tmdb_key and is_empty(data.get("poster")) and not is_empty(data.get("tmdb_id")):
        found.update(from_tmdb_id(data["tmdb_id"], tmdb_key))
    elif tmdb_key and (is_empty(data.get("poster")) or is_empty(data.get("tmdb_id"))):
        found.update({k: v for k, v in fetch_tmdb(merged, tmdb_key).items() if not is_empty(v)})
    updates = {k: v for k, v in found.items() if is_empty(data.get(k))}
    if updates:
        path.write_text(set_empty_fields(text, updates), encoding="utf-8")
    return sorted(updates)


def needs_lookup(data, kobis_key, tmdb_key):
    """KOBIS·TMDB로 채울 빈 칸이 하나라도 있는가."""
    if kobis_key and any(is_empty(data.get(k)) for k in KOBIS_FIELDS + ("kobis_code",)):
        return True
    return bool(tmdb_key) and (is_empty(data.get("poster")) or is_empty(data.get("tmdb_id")))


def signature(text):
    return hashlib.sha1(split_note(text)[0].encode("utf-8")).hexdigest()[:12]


def resting(entry, sig, today):
    """연속으로 못 채운 영화는 쉬는 중이면 True. 노트가 바뀌었으면 바로 다시 찾는다."""
    if not entry or entry.get("sig") != sig or entry.get("misses", 0) < MISS_LIMIT:
        return False
    tried = dt.date.fromisoformat(entry["tried"])
    return (today - tried).days < REST_DAYS


def cached_kobis(cache, today):
    def fetch(code, key):
        hit = cache.get(code)
        if hit and (today - dt.date.fromisoformat(hit["at"])).days < CACHE_DAYS:
            return hit["info"]
        info = from_kobis(code, key)
        cache[code] = {"at": today.isoformat(), "info": info}
        return info
    return fetch


def mark_new_release(path, today):
    """상영작 자동등록 노트가 최근 개봉 신작이면 in_releases: true. 한 번만 판별한다."""
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(split_note(text)[0]) or {}
    tags = data.get("tags") or []
    if data.get("in_releases") is not False or "자동/상영작" not in tags or NEW_TAG in tags:
        return False
    try:
        opened = dt.date.fromisoformat(str(data.get("release_kr") or ""))
    except ValueError:
        return False
    if not (-NEW_BEFORE <= (opened - today).days <= NEW_AFTER):
        return False
    text = re.sub(r"^in_releases:.*$", "in_releases: true", text, count=1, flags=re.M)
    if is_empty(data.get("release_status")):
        text = set_empty_fields(text, {"release_status": "신작"})
    text = re.sub(r'^(tags:[ \t]*\n)', lambda m: m.group(1) + f'  - "{NEW_TAG}"\n', text, count=1, flags=re.M)
    path.write_text(text, encoding="utf-8")
    return True


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def main(vault):
    vault = Path(vault)
    kobis_key = os.environ.get("KOBIS_API_KEY", "").strip().strip("\"'")
    tmdb_key = os.environ.get("TMDB_API_KEY", "").strip().strip("\"'")
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    state_path, cache_path = vault / "data" / "enrich_state.json", vault / "data" / "kobis_cache.json"
    state, cache = load_json(state_path), load_json(cache_path)
    fetch_kobis = cached_kobis(cache, today)
    changed = full = rest = tried = 0
    names = set()
    for path in sorted((vault / "films").glob("*.md")):
        names.add(path.stem)
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(split_note(text)[0]) or {}
        if data.get("type") != "film":
            continue
        if not needs_lookup(data, kobis_key, tmdb_key):
            full += 1
            state.pop(path.stem, None)
        elif resting(state.get(path.stem), signature(text), today):
            rest += 1
        else:
            tried += 1
            try:
                filled = enrich_note(path, kobis_key, tmdb_key, fetch_kobis=fetch_kobis)
            except Exception as err:  # one bad film should not stop the rest
                print(f"skip {path.stem}: {err}")
                continue
            entry = state.get(path.stem, {})
            entry["misses"] = 0 if filled else entry.get("misses", 0) + 1
            entry["tried"] = today.isoformat()
            entry["sig"] = signature(path.read_text(encoding="utf-8"))
            state[path.stem] = entry
            if filled:
                changed += 1
                print(f"{path.stem}: {', '.join(filled)}")
        if mark_new_release(path, today):
            print(f"{path.stem}: 신작으로 판별 → 개봉 일정에 추가")
    for gone in set(state) - names:
        state.pop(gone)
    save_json(state_path, state)
    save_json(cache_path, cache)
    print(f"updated {changed} films (찾아봄 {tried}, 다 채워짐 {full}, 쉬는 중 {rest})")


if __name__ == "__main__":
    main(sys.argv[1])
