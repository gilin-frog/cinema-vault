"""상영시간표에 나오는데 films/에 노트가 없는 영화의 노트를 자동으로 만든다.

- 만든 노트는 in_releases: false 라서 개봉 일정 표에는 나오지 않는다 (포스터·정보용).
  단, KOBIS 개봉일이 최근 신작이면 enrich_films.py가 개봉 일정에 넣는다.
- 제목 뒤 (1975) 같은 연도는 year 칸에 넣어, 자동 보강이 같은 제목의 다른 영화와 헷갈리지 않게 한다.
- 영화제 섹션, 단편 묶음처럼 영화 한 편이 아닌 회차는 건너뛴다.
- 이미 있는 노트는 절대 건드리지 않는다. 내용은 다음 단계(enrich_films.py)가 KOBIS·TMDB로 채운다.

Usage: python register_showing_films.py <vault_dir>
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vaultlib import split_note  # noqa: E402

import yaml  # noqa: E402

SKIP = re.compile(r"day\s*\d|section|섹션|단편\s*(모음|묶음|섹션|선)|패키지|상영회|개막작|폐막작|시사회|특별\s*상영회|미정", re.I)
SKIP_FORMAT = re.compile(r"영화제")


def norm(s):
    s = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", (s or "").lower())
    return re.sub(r"[\W_]+", "", s)


def clean(title):
    """'[오페라] 육체의 약속 (1975)' → ('육체의 약속', 1975)"""
    t = re.sub(r"\[[^\]]*\]", " ", title or "")
    m = re.search(r"\((19\d\d|20\d\d)\)", t)
    year = int(m.group(1)) if m else None
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -·")
    return t, year


def file_name(title):
    name = title.replace(":", " -").replace("/", " ").replace("\\", " ")
    name = re.sub(r'[?*"<>|]', "", name)
    return re.sub(r"\s+", " ", name).strip()[:80]


def known_titles(films_dir):
    seen = set()
    for path in films_dir.glob("*.md"):
        seen.add(norm(path.stem))
        try:
            data = yaml.safe_load(split_note(path.read_text(encoding="utf-8"))[0]) or {}
        except Exception:
            continue
        for key in ("title_ko", "title_en"):
            if data.get(key):
                seen.add(norm(str(data[key])))
    seen.discard("")
    return seen


NOTE = """---
type: film
title_ko: {title}
title_en:
director: []
director_en: []
cast: []
runtime:
country: []
film_type:
release_status:
release_kr:
release_month:
year: {year}
in_releases: false
editor_pick: false
approved: true
kobis_code:
tmdb_id:
poster:
link:
tags:
  - "자동/상영작"
---

## 한줄 소개


## 메모

상영시간표에서 자동으로 만든 노트입니다. 정보가 틀리면 고쳐 주세요. (첫 상영 확인: {first})
"""


def main(vault):
    vault = Path(vault)
    films_dir = vault / "films"
    seen = known_titles(films_dir)
    from vaultlib import load_made, save_made
    made_before = load_made(vault)
    seen |= made_before["titles"]   # 예전에 만들었다가 주인이 지운 초안은 다시 만들지 않는다
    found = {}
    for path in sorted((vault / "data" / "showtimes").glob("*.json")):
        if path.name.startswith("_"):
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        for s in doc.get("shows", []):
            raw = s.get("title") or ""
            if SKIP.search(raw) or SKIP_FORMAT.search(s.get("format") or "") or SKIP_FORMAT.search(s.get("info") or ""):
                continue
            title, year = clean(raw)
            key = norm(title)
            if len(key) < 2 or key in seen:
                continue
            first = f"{s.get('date', '')} {doc.get('theater', '')}".strip()
            if key not in found:
                found[key] = (title, year, first)
            elif year and not found[key][1]:
                found[key] = (title, year, found[key][2])
    made = []
    for title, year, first in found.values():
        path = films_dir / f"{file_name(title)}.md"
        if path.exists():
            continue
        path.write_text(NOTE.format(title=json.dumps(title, ensure_ascii=False), year=year or "", first=first), encoding="utf-8")
        made.append(title)
        made_before["titles"].add(norm(title))
    save_made(vault, made_before)
    for t in made:
        print(f"new: {t}")
    print(f"registered {len(made)} films")


if __name__ == "__main__":
    main(sys.argv[1])
