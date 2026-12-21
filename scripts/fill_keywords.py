"""영화 노트에 키워드(장르)와 비어 있는 형식(film_type)을 자동으로 채운다. 기준은 vault의 `키워드 변환표.md`.

- TMDB(장르·키워드)와 KOBIS(장르)에서 받은 값을 `data/keyword_cache.json`에 저장해 두고,
  한 번 받은 영화는 다시 묻지 않는다. 표를 고쳐도 API를 다시 부르지 않고 바로 반영된다.
- 키워드가 하나도 없는 노트에만 붙인다(`자동/`으로 시작하는 태그는 키워드로 치지 않음).
- 장르 줄에서 최대 2개, 주제 줄에서 최대 3개.

사용법: python scripts/fill_keywords.py <vault 경로>
환경변수: TMDB_API_KEY, KOBIS_API_KEY (없으면 그 출처는 건너뜀)
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

TMDB_MOVIE = "https://api.themoviedb.org/3/movie/"
KOBIS_INFO = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieInfo.json"
FRONT = re.compile(r"\A---\n(.*?)\n---", re.S)
MAX_GENRE, MAX_THEME = 2, 3


def get_json(url, params):
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=20) as r:
        return json.load(r)


def split_cells(cell):
    return [x.strip().lower() for x in cell.split(",") if x.strip()]


def load_map(path):
    """표 두 개(## 장르, ## 주제)를 읽어 [{kw, section, tmdb_g, tmdb_k, kobis, year}] 로."""
    rows, section = [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = "genre" if "장르" in line else "theme"
            continue
        if not line.startswith("|") or set(line.replace("|", "").strip()) <= set("- :"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or cells[0] in ("키워드", ""):
            continue
        rows.append({"kw": cells[0], "section": section, "tmdb_g": split_cells(cells[1]),
                     "tmdb_k": split_cells(cells[2]), "kobis": split_cells(cells[3]), "year": cells[4]})
    return rows


def year_ok(rule, year):
    if not rule or not year:
        return False
    m = re.fullmatch(r"(\d{4})?\s*~\s*(\d{4})?", rule)
    if not m:
        return False
    lo, hi = m.group(1), m.group(2)
    return (not lo or year >= int(lo)) and (not hi or year <= int(hi))


def choose(rows, src):
    """src = {tmdb_genres, tmdb_keywords, kobis_genres, year} → 고른 키워드 목록"""
    tg = [g.lower() for g in src.get("tmdb_genres", [])]
    tk = {k.lower() for k in src.get("tmdb_keywords", [])}
    kg = [g.lower() for g in src.get("kobis_genres", [])]
    genre, theme = [], []
    for i, r in enumerate(rows):
        ranks = [tg.index(g) for g in r["tmdb_g"] if g in tg] + [100 + kg.index(g) for g in r["kobis"] if g in kg]
        hit = ranks or (tk & set(r["tmdb_k"])) or year_ok(r["year"], src.get("year"))
        if not hit:
            continue
        (genre if r["section"] == "genre" else theme).append((min(ranks) if ranks else 200 + i, i, r["kw"]))
    pick = [kw for *_, kw in sorted(genre)[:MAX_GENRE]] + [kw for *_, kw in sorted(theme, key=lambda x: x[1])[:MAX_THEME]]
    return list(dict.fromkeys(pick))


def fetch_source(data, tmdb_key, kobis_key, fetch=get_json):
    src = {"tmdb_genres": [], "tmdb_keywords": [], "kobis_genres": [], "year": None}
    got = False
    if tmdb_key and data.get("tmdb_id"):
        try:
            d = fetch(TMDB_MOVIE + str(data["tmdb_id"]),
                      {"api_key": tmdb_key, "language": "en-US", "append_to_response": "keywords"})
            src["tmdb_genres"] = [g["name"] for g in d.get("genres", [])]
            src["tmdb_keywords"] = [k["name"] for k in (d.get("keywords") or {}).get("keywords", [])]
            if (d.get("release_date") or "")[:4].isdigit():
                src["year"] = int(d["release_date"][:4])
            got = True
        except Exception as e:  # 네트워크 오류는 다음 날 다시 시도
            print("  TMDB 실패:", data.get("tmdb_id"), e)
    if kobis_key and data.get("kobis_code"):
        try:
            d = fetch(KOBIS_INFO, {"key": kobis_key, "movieCd": data["kobis_code"]})
            info = d.get("movieInfoResult", {}).get("movieInfo", {})
            src["kobis_genres"] = [g["genreNm"] for g in info.get("genres", [])]
            py = str(info.get("prdtYear") or "")
            if not src["year"] and py.isdigit():
                src["year"] = int(py)
            got = True
        except Exception as e:
            print("  KOBIS 실패:", data.get("kobis_code"), e)
    return src if got else None


def film_type_of(src):
    """장르로 film_type을 정한다: 다큐멘터리 → Documentary, 애니메이션 → Animation, 그 밖 → Live Action"""
    g = {x.lower() for x in src.get("tmdb_genres", []) + src.get("kobis_genres", [])}
    if not g:
        return None
    if g & {"documentary", "다큐멘터리"}:
        return "Documentary"
    if g & {"animation", "애니메이션"}:
        return "Animation"
    return "Live Action"


def set_film_type(text, value):
    """비어 있는 film_type 줄만 채운다."""
    m = FRONT.match(text)
    front = m.group(1)
    new = f"film_type: {json.dumps(value, ensure_ascii=False)}"
    if re.search(r"^film_type:[ \t]*$", front, re.M):
        front = re.sub(r"^film_type:[ \t]*$", new, front, count=1, flags=re.M)
    elif not re.search(r"^film_type:", front, re.M):
        front += "\n" + new
    else:
        return text
    return text[:m.start(1)] + front + text[m.end(1):]


def add_tags(text, new):
    """frontmatter의 tags 목록 끝에 키워드를 더한다 (기존 줄은 그대로)."""
    m = FRONT.match(text)
    front = m.group(1)
    lines = front.split("\n")
    out, i, done = [], 0, False
    while i < len(lines):
        line = lines[i]
        if not done and re.match(r"^tags:\s*(\[\])?\s*$", line):
            out.append("tags:")
            i += 1
            while i < len(lines) and lines[i].startswith("  - "):
                out.append(lines[i])
                i += 1
            out += [f"  - {json.dumps(k, ensure_ascii=False)}" for k in new]
            done = True
            continue
        out.append(line)
        i += 1
    if not done:
        out += ["tags:"] + [f"  - {json.dumps(k, ensure_ascii=False)}" for k in new]
    return text[:m.start(1)] + "\n".join(out) + text[m.end(1):]


def main(vault, fetch=get_json):
    vault = Path(vault)
    rows = load_map(vault / "키워드 변환표.md")
    cache_path = vault / "data" / "keyword_cache.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    tmdb_key = os.environ.get("TMDB_API_KEY", "").strip().strip("\"'")
    kobis_key = os.environ.get("KOBIS_API_KEY", "").strip().strip("\"'")
    filled = fetched = typed = 0
    for path in sorted((vault / "films").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        m = FRONT.match(text)
        if not m:
            continue
        data = yaml.safe_load(m.group(1)) or {}
        tags = [str(t) for t in (data.get("tags") or [])]
        need_kw = not any(not t.startswith("자동/") for t in tags)  # 키워드가 아직 없음
        need_type = not data.get("film_type")
        if not (need_kw or need_type):
            continue
        key = f"tmdb:{data['tmdb_id']}" if data.get("tmdb_id") else (
            f"kobis:{data['kobis_code']}" if data.get("kobis_code") else None)
        if not key:
            continue
        if key not in cache:
            src = fetch_source(data, tmdb_key, kobis_key, fetch)
            if src is None:
                continue
            cache[key] = src
            fetched += 1
        src = dict(cache[key])
        if isinstance(data.get("year"), int):
            src["year"] = data["year"]
        new_text = text
        if need_type and film_type_of(src):
            new_text = set_film_type(new_text, film_type_of(src))
            typed += 1
        kws = choose(rows, src) if need_kw else []
        if kws:
            new_text = add_tags(new_text, kws)
            filled += 1
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"키워드 변환표 {len(rows)}줄 · 새로 받은 영화 {fetched}편 · 키워드 붙인 노트 {filled}편 · 형식(film_type) 채운 노트 {typed}편")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
