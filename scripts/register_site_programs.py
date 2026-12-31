"""극장 기획전 페이지에서 모은 목록(data/showtimes/_programs.json)을 기획전 초안으로 만든다.

- PC 수집기가 극장의 programs_url 페이지(지금은 아트하우스 모모)를 읽어 _programs.json에 남긴다.
- 끝나지 않은 기획전 중 vault에 없는 것만 programs/ 에 approved: false 초안으로 만든다.
- 같은 링크(source_url)나 같은 이름의 노트가 이미 있으면 건너뛴다.
- 한 번 만든 초안은 data/auto_made.json에 기억해서, 주인이 지우면 다시 만들지 않는다.
- 상영작 목록은 비워 둔다. 소개 글 첫 부분과 링크를 본문에 남긴다.
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from register_showing_films import file_name, norm  # noqa: E402
from register_programs import dump, load_programs  # noqa: E402
from vaultlib import load_made, save_made  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
BODY = """
## 소개

{excerpt}

## 상영작 메모

극장 기획전 페이지에서 자동으로 만든 초안입니다. 상영작은 아래 링크에서 확인해 `films`에 채워 주세요.
- {url}
"""


def main(vault, today=None):
    vault = Path(vault)
    feed = vault / "data" / "showtimes" / "_programs.json"
    if not feed.exists():
        print("기획전 페이지 목록 없음: 건너뜀")
        return []
    items = json.loads(feed.read_text(encoding="utf-8")).get("items", [])
    today = today or dt.datetime.now(KST).date()
    programs_dir = vault / "programs"
    existing = load_programs(programs_dir)
    urls = {str(d.get("source_url") or "").strip() for _, d, _ in existing}
    titles = {norm(str(d.get("title") or "")) for _, d, _ in existing}
    made_before = load_made(vault)
    done = made_before.setdefault("urls", set())
    made = []
    for it in items:
        url, title = it.get("url", ""), (it.get("title") or "").strip()
        if not url or not title or str(it.get("end", "")) < today.isoformat():
            continue
        if url in urls or url in done or norm(title) in titles:
            continue
        kind = "영화제" if "영화제" in title else ("특별상영" if "특별상영" in title else "기획전")
        name = re.sub(r"[<>]", "", title)
        path = programs_dir / f"{file_name(name)}.md"
        n = 2
        while path.exists():
            path = programs_dir / f"{file_name(name)} {n}.md"
            n += 1
        data = {
            "type": "program", "kind": kind, "title": title,
            "start": it.get("start"), "end": it.get("end"),
            "theaters": [f"[[{it.get('theater')}]]"], "films": [], "features": [],
            "source_url": url, "poster": None, "tags": ["자동/기획전페이지"], "approved": False,
        }
        path.write_text(dump(data, BODY.format(excerpt=(it.get("excerpt") or "").strip(), url=url)), encoding="utf-8")
        done.add(url)
        urls.add(url)
        titles.add(norm(title))
        made.append(path.name)
    save_made(vault, made_before)
    for m in made:
        print(f"기획전 페이지 초안: {m}")
    print(f"기획전 페이지 초안 {len(made)}개")
    return made


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
