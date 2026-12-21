"""Turn the vault into JSON files for the website.

Usage: python build_data.py <vault_dir> <out_dir>

Writes films.json, theaters.json, programs.json, curation.json,
newsletters.json, newsletter_compat.json (shape the current site reads),
and report.json (broken links and other problems to fix in Obsidian).
Notes with `approved: false` are drafts and are left out.
"""
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vaultlib import link_target, read_notes  # noqa: E402

LINK_FIELDS = {
    "program": ["theaters", "films"],
    "curation": ["films", "programs"],
    "newsletter": ["films", "programs"],
}
LINK_KINDS = {"theaters": "theater", "films": "film", "programs": "program"}
STATUS_CODE = {"신작": "new", "재개봉": "re"}


def as_list(value):
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def body_text(body):
    """Body sections as {heading: text}, skipping empty ones."""
    sections, current, lines = {}, None, []
    for line in body.splitlines():
        m = re.match(r"^##\s+(.+)$", line)
        if m:
            if current and "\n".join(lines).strip():
                sections[current] = "\n".join(lines).strip()
            current, lines = m.group(1).strip(), []
        elif current:
            lines.append(line)
    if current and "\n".join(lines).strip():
        sections[current] = "\n".join(lines).strip()
    return sections


def load(vault):
    items = {}
    for kind in ["film", "theater", "program", "curation", "newsletter"]:
        items[kind] = {}
        for note_id, data, body in read_notes(vault, kind):
            if data.get("approved") is False:
                continue
            data.pop("type", None)
            data["id"] = note_id
            sections = body_text(body)
            if sections:
                data["sections"] = sections
            items[kind][note_id] = data
    return items


def resolve_links(items, report):
    for kind, fields in LINK_FIELDS.items():
        for note_id, data in items[kind].items():
            for field in fields:
                target_kind = LINK_KINDS[field]
                ids = []
                for raw in as_list(data.get(field)):
                    target = link_target(raw)
                    if target in items[target_kind]:
                        ids.append(target)
                    else:
                        report["broken_links"].append(
                            {"note": f"{kind}:{note_id}", "field": field, "target": target})
                data[field] = ids


def back_links(items):
    """Give each film and theater the programs that include it."""
    for film in items["film"].values():
        film["programs"] = []
    for theater in items["theater"].values():
        theater["programs"] = []
    for pid, program in items["program"].items():
        for fid in program.get("films", []):
            items["film"][fid]["programs"].append(pid)
        for tid in program.get("theaters", []):
            items["theater"][tid]["programs"].append(pid)


def load_review_sites(vault):
    """`리뷰 사이트.md` 표 → {도메인: (사이트 이름, 언어)}"""
    path = Path(vault) / "리뷰 사이트.md"
    sites = {}
    if not path.exists():
        return sites
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 3 and "." in cells[1] and not set(cells[1]) <= set("-: "):
            sites[cells[1].lower().removeprefix("www.")] = (cells[0], cells[2])
    return sites


def parse_reviews(raw, sites, titles):
    """노트의 reviews 칸 → [{url, title, site, lang}]
    한 줄 형식: "https://..." 또는 "글 제목 | https://..." """
    out = []
    for item in as_list(raw):
        text = str(item).strip()
        title, url = "", text
        if " | " in text:
            title, url = [x.strip() for x in text.rsplit(" | ", 1)]
        if not re.match(r"^https?://", url):
            continue
        host = re.sub(r"^https?://", "", url).split("/")[0].lower().removeprefix("www.")
        site, lang = next(((n, l) for d, (n, l) in sites.items() if host == d or host.endswith("." + d)), (host, ""))
        out.append({"url": url, "title": title or titles.get(url, ""), "site": site, "lang": lang})
    return out


def compat(films):
    """Same shape as the old Apps Script response, so the current site can switch over."""
    weeks = {}
    for f in films:
        if f.get("in_releases") is False:   # 상영작 자동등록 노트 등: 개봉 일정 표에서 제외
            continue
        date = f.get("release_kr") or ""
        planned = str(f.get("release_month") or "")
        if re.match(r"^\d{4}-\d{2}", date):
            month = date[:7]
        elif re.match(r"^\d{4}-\d{2}$", planned):
            month = planned
        else:
            month = "미정"
        weeks.setdefault(month, []).append({
            "title": f.get("title_en") or "",
            "titleKo": f.get("title_ko") or f["id"],
            "dirEn": ", ".join(as_list(f.get("director_en"))),
            "dirKo": ", ".join(as_list(f.get("director"))),
            "cast": ", ".join(as_list(f.get("cast"))),
            "runtime": f.get("runtime") or 0,
            "country": " / ".join(as_list(f.get("country"))),
            "type": f.get("film_type") or "",
            "keywords": [t for t in as_list(f.get("tags")) if not str(t).startswith("자동/")],
            "status": STATUS_CODE.get(f.get("release_status"), "new"),
            "date": date,
            "pick": bool(f.get("editor_pick")),
            "link": f.get("link") or "",
            "movieCd": f.get("kobis_code") or "",
            "poster": f.get("poster") or "",
            "reviews": f.get("reviews") or [],
        })
    for month in weeks:
        weeks[month].sort(key=lambda m: (m["date"], m["titleKo"]))
    return {"status": 200, "weeks": weeks, "festivals": {}}


def check(items, report):
    for fid, f in items["film"].items():
        missing = [k for k in ("title_ko", "release_kr", "poster", "director") if not f.get(k)]
        if missing:
            report["incomplete_films"].append({"film": fid, "missing": missing})


def main(vault, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"broken_links": [], "incomplete_films": []}
    items = load(vault)
    resolve_links(items, report)
    back_links(items)
    check(items, report)
    sites = load_review_sites(vault)
    titles_path = Path(vault) / "data" / "review_titles.json"
    titles = json.loads(titles_path.read_text(encoding="utf-8")) if titles_path.exists() else {}
    for f in items["film"].values():
        f["reviews"] = parse_reviews(f.get("reviews"), sites, titles)
    names = {"film": "films", "theater": "theaters", "program": "programs",
             "curation": "curation", "newsletter": "newsletters"}
    for kind, name in names.items():
        rows = sorted(items[kind].values(), key=lambda d: d["id"])
        (out / f"{name}.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    films = sorted(items["film"].values(), key=lambda d: d["id"])
    (out / "newsletter_compat.json").write_text(
        json.dumps(compat(films), ensure_ascii=False), encoding="utf-8")
    showtimes = []
    for path in sorted((Path(vault) / "data" / "showtimes").glob("*.json")):
        if not path.name.startswith("_"):
            showtimes.append(json.loads(path.read_text(encoding="utf-8")))
    (out / "showtimes.json").write_text(
        json.dumps(showtimes, ensure_ascii=False), encoding="utf-8")
    report["generated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    report["counts"] = {name: len(items[kind]) for kind, name in names.items()}
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["counts"], ensure_ascii=False))
    print(f"broken links: {len(report['broken_links'])}, "
          f"incomplete films: {len(report['incomplete_films'])}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
