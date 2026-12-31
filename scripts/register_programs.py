"""상영시간표에서 '기획전' 표시가 붙은 회차를 모아 극장별 기획전 초안 노트를 만든다.

- 극장마다 초안 1개 (programs/<극장> 기획전 (이름 미정).md, approved: false)
- 상영작(films), 시작일(start), 종료일(end)은 매일 자동으로 갱신
- 기획전 이름은 상영시간표에 없으므로 사용자가 붙인다
  (파일 이름·title을 바꿔도 auto_key가 남아 있으면 계속 같은 노트로 인식)
- approved: true로 올린 뒤에는 그 노트를 건드리지 않는다.
  그 뒤 새로 '기획전' 표시가 붙은 영화가 나오면 새 초안을 만든다.

사용법: python scripts/register_programs.py <vault 경로>
"""
import json
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
from register_showing_films import SKIP, SKIP_FORMAT, clean, file_name, norm  # noqa: E402

LABEL = re.compile(r"기획전")


def split_note(text):
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            return parts[1], parts[2]
    return "", text


def film_links(films_dir):
    """제목(정규화) → 영화 노트 파일 이름"""
    out = {}
    for path in films_dir.glob("*.md"):
        out.setdefault(norm(path.stem), path.stem)
        try:
            data = yaml.safe_load(split_note(path.read_text(encoding="utf-8"))[0]) or {}
        except Exception:
            continue
        if data.get("title_ko"):
            out.setdefault(norm(str(data["title_ko"])), path.stem)
    out.pop("", None)
    return out


def collect(showtimes_dir):
    """극장 → {영화 제목: [날짜...]}"""
    seen = {}
    for path in sorted(showtimes_dir.glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        theater = data.get("theater") or path.stem
        for s in data.get("shows", []):
            label = f"{s.get('format') or ''} {s.get('info') or ''}"
            if not LABEL.search(label) or SKIP_FORMAT.search(label):
                continue
            title = s.get("title") or ""
            if not title or SKIP.search(title):
                continue
            seen.setdefault(theater, {}).setdefault(title, []).append(s.get("date"))
    return seen


def load_programs(programs_dir):
    notes = []
    for path in programs_dir.glob("*.md"):
        text = path.read_text(encoding="utf-8")
        fm, body = split_note(text)
        try:
            data = yaml.safe_load(fm) or {}
        except Exception:
            continue
        if data.get("auto_key"):
            notes.append((path, data, body))
    return notes


def _val(v):
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    s = str(v)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    return json.dumps(s, ensure_ascii=False)


def dump(data, body):
    """다른 노트와 같은 모양(큰따옴표, 두 칸 들여쓰기)으로 frontmatter를 쓴다."""
    lines = []
    for k, v in data.items():
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
            else:
                lines.append(f"{k}:")
                lines += [f"  - {_val(x)}" for x in v]
        else:
            lines.append(f"{k}: {_val(v)}".rstrip())
    return "---\n" + "\n".join(lines) + "\n---" + body


BODY = """

## 소개


## 상영작 메모

상영시간표에서 '기획전' 표시가 붙은 회차를 모아 자동으로 만든 초안입니다.
극장 홈페이지나 SNS에서 기획전 이름을 확인해 title(과 파일 이름)을 고치고,
기획전과 상관없는 영화는 films에서 지운 뒤 approved를 true로 바꾸면 사이트에 올라갑니다.
같은 극장에서 기획전이 여러 개 동시에 열리면 이 노트를 복사해 나눠 주세요
(복사본에서는 auto_key 줄을 지워 주세요).

## 함께 보면 좋은 영화
"""


def main(vault):
    vault = Path(vault)
    programs_dir = vault / "programs"
    links = film_links(vault / "films")
    seen = collect(vault / "data" / "showtimes")
    existing = load_programs(programs_dir)
    from vaultlib import load_made, save_made
    made_before = load_made(vault)
    made, updated = [], []

    for theater, films in sorted(seen.items()):
        key = f"{theater}|기획전"
        mine = [(p, d, b) for p, d, b in existing if d.get("auto_key") == key]
        approved_films = set()
        for _, d, _ in mine:
            if d.get("approved") is True:
                approved_films.update(norm(str(f)) for f in d.get("films") or [])

        entries = {}
        for title, dates in films.items():
            name, _ = clean(title)
            stem = links.get(norm(name))
            link = f"[[{stem}]]" if stem else name
            if norm(link) in approved_films:
                continue
            entries.setdefault(link, []).extend(d for d in dates if d)
        draft = next(((p, d, b) for p, d, b in mine if d.get("approved") is not True), None)
        proposed = made_before["programs"].setdefault(key, set())
        if not draft:
            # 초안이 없으면: 예전 초안에 들어갔던 영화는 주인이 지운 것이므로 다시 넣지 않는다
            entries = {k: v for k, v in entries.items() if norm(k) not in proposed}
        if not entries:
            continue
        proposed.update(norm(k) for k in entries)
        dates = sorted(d for ds in entries.values() for d in ds)

        if draft:
            path, data, body = draft
            old = list(data.get("films") or [])
            new = old + [f for f in sorted(entries) if f not in old]
            start = min(filter(None, [str(data.get("start") or ""), dates[0]]))
            end = max(filter(None, [str(data.get("end") or ""), dates[-1]]))
            if new != old or str(data.get("start")) != start or str(data.get("end")) != end:
                data["films"], data["start"], data["end"] = new, start, end
                path.write_text(dump(data, body), encoding="utf-8")
                updated.append(path.name)
            continue

        title = f"{theater} 기획전 (이름 미정)"
        path = programs_dir / f"{file_name(title)}.md"
        n = 2
        while path.exists():
            path = programs_dir / f"{file_name(title)} {n}.md"
            n += 1
        data = {
            "type": "program",
            "kind": "기획전",
            "title": title,
            "start": dates[0],
            "end": dates[-1],
            "theaters": [f"[[{theater}]]"],
            "films": sorted(entries),
            "features": [],
            "source_url": None,
            "poster": None,
            "tags": ["자동/기획전"],
            "approved": False,
            "auto_key": key,
        }
        path.write_text(dump(data, BODY), encoding="utf-8")
        made.append(path.name)

    save_made(vault, made_before)
    print(f"기획전 초안 새로 만듦 {len(made)}개, 갱신 {len(updated)}개")
    for n in made + updated:
        print(" -", n)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
