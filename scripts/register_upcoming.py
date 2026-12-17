"""KOBIS 개봉예정작으로 영화 노트 '초안'을 자동으로 만든다.

- 오늘부터 WEEKS주 안에 개봉하는 장편만. 성인물(에로)·단편은 뺀다.
- 만든 노트는 approved: false (초안) → 사이트에 나가지 않는다. 올릴 영화만 approved: true 로 바꾸면 된다.
- 이미 있는 노트(같은 KOBIS 코드나 같은 제목)는 건드리지 않는다.
- 감독·출연·포스터 등 나머지는 다음 단계(enrich_films.py)가 채운다.

Usage: python register_upcoming.py <vault_dir>     Env: KOBIS_API_KEY
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from register_showing_films import file_name, known_titles, norm  # noqa: E402
from vaultlib import split_note  # noqa: E402

import yaml  # noqa: E402

KOBIS_LIST_URL = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieList.json"
WEEKS = 8
SKIP_GENRE = re.compile(r"성인물")
KST = dt.timezone(dt.timedelta(hours=9))


def get_json(params):
    with urllib.request.urlopen(KOBIS_LIST_URL + "?" + urllib.parse.urlencode(params), timeout=30) as r:
        data = json.load(r)
    if "faultInfo" in data:
        f = data["faultInfo"]
        raise RuntimeError(f"KOBIS 오류 {f.get('errorCode')}: {f.get('message')}")
    return data.get("movieListResult", {})


def upcoming(key, today, fetch=get_json):
    """개봉예정 + 기간 안 + 장편 + 성인물 아님."""
    end = today + dt.timedelta(weeks=WEEKS)
    out, page = [], 1
    while page <= 30:
        res = fetch({"key": key, "openStartDt": today.year, "openEndDt": end.year,
                     "itemPerPage": 100, "curPage": page})
        rows = res.get("movieList", [])
        for m in rows:
            od = m.get("openDt") or ""
            if len(od) != 8 or m.get("prdtStatNm") != "개봉예정":
                continue
            day = dt.date(int(od[:4]), int(od[4:6]), int(od[6:8]))
            if not (today <= day <= end):
                continue
            if SKIP_GENRE.search(m.get("repGenreNm") or "") or SKIP_GENRE.search(m.get("genreAlt") or ""):
                continue
            if (m.get("typeNm") or "") not in ("장편", ""):
                continue
            out.append(m)
        total = int(res.get("totCnt") or 0)
        if page * 100 >= total or not rows:
            break
        page += 1
    return out


def known_codes(films_dir):
    codes = set()
    for path in films_dir.glob("*.md"):
        try:
            d = yaml.safe_load(split_note(path.read_text(encoding="utf-8"))[0]) or {}
        except Exception:
            continue
        if d.get("kobis_code"):
            codes.add(str(d["kobis_code"]).strip())
    return codes


NOTE = """---
type: film
title_ko: {title}
title_en: {title_en}
director: []
director_en: []
cast: []
runtime:
country: []
film_type:
release_status: "신작"
release_kr: {date}
release_month:
editor_pick: false
approved: false
kobis_code: "{code}"
tmdb_id:
poster:
link:
tags:
  - "자동/개봉예정"
---

## 한줄 소개


## 메모

KOBIS 개봉예정작에서 자동으로 만든 초안입니다. 사이트에 올리려면 approved를 true로 바꾸세요.
"""


def main(vault, fetch=get_json, today=None):
    key = os.environ.get("KOBIS_API_KEY", "").strip().strip("\"'")
    if not key and fetch is get_json:
        print("KOBIS_API_KEY 없음: 건너뜀")
        return []
    films_dir = Path(vault) / "films"
    today = today or dt.datetime.now(KST).date()
    codes, titles = known_codes(films_dir), known_titles(films_dir)
    made = []
    for m in upcoming(key, today, fetch):
        code, title = m.get("movieCd", ""), (m.get("movieNm") or "").strip()
        if not title or code in codes or norm(title) in titles:
            continue
        path = films_dir / f"{file_name(title)}.md"
        if path.exists():
            path = films_dir / f"{file_name(title)} ({code}).md"
        od = m["openDt"]
        path.write_text(NOTE.format(title=json.dumps(title, ensure_ascii=False),
                                    title_en=json.dumps(m.get("movieNmEn") or "", ensure_ascii=False) if m.get("movieNmEn") else "",
                                    date=f"{od[:4]}-{od[4:6]}-{od[6:8]}", code=code), encoding="utf-8")
        codes.add(code)
        titles.add(norm(title))
        made.append(f"{od[:4]}-{od[4:6]}-{od[6:8]} {title}")
    for line in sorted(made):
        print(f"draft: {line}")
    print(f"upcoming drafts {len(made)}")
    return made


if __name__ == "__main__":
    main(sys.argv[1])
