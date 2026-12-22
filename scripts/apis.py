"""KOBIS·TMDB 조회를 한곳에서 한다. 매일 작업의 여러 단계가 같이 쓴다.

- 응답이 늦거나 끊기면 한 번 더 묻는다.
- KOBIS 영화 정보(movieInfo)는 data/api_cache.json 에 7일 동안 저장해 두고,
  영화 정보 채우기(enrich_films)와 키워드 채우기(fill_keywords)가 함께 쓴다.
"""
import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

KOBIS_INFO = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieInfo.json"
KOBIS_LIST = "http://www.kobis.or.kr/kobisopenapi/webservice/rest/movie/searchMovieList.json"
TMDB_SEARCH = "https://api.themoviedb.org/3/search/movie"
TMDB_MOVIE = "https://api.themoviedb.org/3/movie/"
CACHE_DAYS = 7


def get_json(url, params, timeout=20, tries=2):
    full = url + "?" + urllib.parse.urlencode(params)
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(full, timeout=timeout) as resp:
                data = json.load(resp)
            if isinstance(data, dict) and "faultInfo" in data:
                f = data["faultInfo"]
                raise RuntimeError(f"KOBIS 오류 {f.get('errorCode')}: {f.get('message')}")
            return data
        except (urllib.error.URLError, TimeoutError) as err:
            if attempt + 1 == tries:
                raise
            print(f"  다시 시도 ({err})")
            time.sleep(3)


def today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()


class Cache:
    """data/api_cache.json: {"kobis_info": {코드: {"at": 날짜, "movie": {...}}}}"""

    def __init__(self, vault):
        self.path = Path(vault) / "data" / "api_cache.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            self.data = {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def kobis_info(code, key, cache=None, fetch=get_json):
    """KOBIS movieInfo 원본. cache가 있으면 7일 안에 받은 것은 다시 묻지 않는다."""
    code = str(code)
    box = cache.data.setdefault("kobis_info", {}) if cache else None
    hit = box.get(code) if box is not None else None
    if hit and (today() - dt.date.fromisoformat(hit["at"])).days < CACHE_DAYS:
        return hit["movie"]
    movie = fetch(KOBIS_INFO, {"key": key, "movieCd": code}).get("movieInfoResult", {}).get("movieInfo") or {}
    if box is not None:
        box[code] = {"at": today().isoformat(), "movie": movie}
    return movie
