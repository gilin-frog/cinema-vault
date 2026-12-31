"""TMDB에서 받은 정보를 6개월 안에 새로 받는다 (TMDB 약관: 받은 내용은 6개월 넘게 저장하지 않는다).

매일 새벽(enrich.yml) 조금씩 돈다.
- 대상: tmdb_id가 있는 영화. 마지막으로 받은 날은 data/tmdb_refresh.json 에 적는다.
  날짜가 없거나 REFRESH_DAYS가 지난 영화부터, 하루 PER_RUN편씩 다시 받는다.
- 키워드 저장(data/keyword_cache.json)의 TMDB 장르·키워드를 새 값으로 바꾼다.
  (노트에 이미 붙은 키워드 태그는 건드리지 않는다. 주인이 고쳤을 수 있다.)
- 포스터: 노트의 poster가 TMDB 이미지 주소이고 TMDB 쪽 포스터가 바뀌었으면 새 주소로 바꾼다.
  주인이 다른 주소로 바꿔 둔 포스터는 그대로 둔다.
- TMDB에서 영화가 지워졌으면(404) 포스터를 비우지 않고 기록만 남긴다.

환경변수: TMDB_API_KEY (없으면 건너뜀)
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from apis import TMDB_MOVIE, get_json  # noqa: E402
from vaultlib import FRONT  # noqa: E402

import yaml  # noqa: E402

REFRESH_DAYS = 170   # 6개월보다 조금 일찍
PER_RUN = 20
POSTER_BASE = "https://image.tmdb.org/t/p/w185"
KST = dt.timezone(dt.timedelta(hours=9))


def due(films, state, today):
    out = []
    for path, data in films:
        tid = str(data["tmdb_id"])
        last = state.get(tid)
        if last and (today - dt.date.fromisoformat(last)).days < REFRESH_DAYS:
            continue
        out.append((last or "", path, data))
    out.sort(key=lambda x: x[0])  # 오래된 것(날짜 없는 것)부터
    return out


def set_poster(path, old, new):
    text = path.read_text(encoding="utf-8")
    m = FRONT.match(text)
    front = re.sub(r"^poster:.*$", "poster: " + json.dumps(new), m.group(1), count=1, flags=re.M)
    path.write_text(text[:m.start(1)] + front + text[m.end(1):], encoding="utf-8")


def main(vault, fetch=get_json, today=None):
    vault = Path(vault)
    key = os.environ.get("TMDB_API_KEY", "").strip().strip("\"'")
    if not key:
        print("TMDB_API_KEY 없음: 건너뜀")
        return
    today = today or dt.datetime.now(KST).date()
    state_path = vault / "data" / "tmdb_refresh.json"
    cache_path = vault / "data" / "keyword_cache.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    films = []
    for path in sorted((vault / "films").glob("*.md")):
        m = FRONT.match(path.read_text(encoding="utf-8"))
        if not m:
            continue
        try:
            data = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            continue
        if data.get("type") == "film" and data.get("tmdb_id"):
            films.append((path, data))
    todo = due(films, state, today)
    posters = kws = gone = 0
    for _, path, data in todo[:PER_RUN]:
        tid = str(data["tmdb_id"])
        try:
            ko = fetch(TMDB_MOVIE + tid, {"api_key": key, "language": "ko-KR"})
            en = fetch(TMDB_MOVIE + tid, {"api_key": key, "language": "en-US", "append_to_response": "keywords"})
        except urllib.error.HTTPError as err:
            if err.code == 404:
                print(f"  {path.stem}: TMDB에 없음 (tmdb_id {tid} 확인 필요)")
                state[tid] = today.isoformat()
                gone += 1
            else:
                print(f"  {path.stem}: 실패 {err}")
            continue
        except Exception as err:  # noqa: BLE001
            print(f"  {path.stem}: 실패 {err}")
            continue
        ck = f"tmdb:{tid}"
        if ck in cache:
            cache[ck]["tmdb_genres"] = [g["name"] for g in en.get("genres", [])]
            cache[ck]["tmdb_keywords"] = [k["name"] for k in (en.get("keywords") or {}).get("keywords", [])]
            kws += 1
        old = str(data.get("poster") or "")
        if old.startswith("https://image.tmdb.org/") and ko.get("poster_path"):
            new = POSTER_BASE + ko["poster_path"]
            if new != old:
                set_poster(path, old, new)
                posters += 1
                print(f"  {path.stem}: 포스터 새 주소")
        state[tid] = today.isoformat()
        time.sleep(0.3)
    ids = {str(d["tmdb_id"]) for _, d in films}
    for tid in [t for t in state if t not in ids]:
        state.pop(tid)
    state_path.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"TMDB 새로 받기: {min(len(todo), PER_RUN)}편 (남은 대상 {max(len(todo) - PER_RUN, 0)}편), "
          f"키워드 저장 갱신 {kws}, 포스터 바뀜 {posters}, TMDB에 없음 {gone}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
