"""Shared helpers for reading the Obsidian vault."""
import datetime as dt
import re
from pathlib import Path

import yaml

FOLDERS = {
    "film": "films",
    "theater": "theaters",
    "program": "programs",
}
LINK = re.compile(r"^\s*\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]\s*$")
FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)


def split_note(text):
    """Return (frontmatter_text, body) for a note."""
    m = FRONT.match(text)
    if not m:
        return "", text
    return m.group(1), text[m.end():]


def jsonable(value):
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()[:10]
    if isinstance(value, list):
        return [jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    return value


def link_target(value):
    """'[[화양연화|alias]]' -> '화양연화'; plain text is returned trimmed."""
    if not isinstance(value, str):
        return value
    m = LINK.match(value)
    return m.group(1).strip() if m else value.strip()


def read_notes(vault, kind):
    """Yield (id, frontmatter dict, body) for every note in a kind's folder."""
    folder = Path(vault) / FOLDERS[kind]
    if not folder.exists():
        return
    for path in sorted(folder.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        front, body = split_note(text)
        try:
            data = yaml.safe_load(front) or {}
        except yaml.YAMLError as err:
            raise ValueError(f"{path}: 속성(YAML) 형식 오류: {err}") from err
        if not isinstance(data, dict):
            data = {}
        yield path.stem, jsonable(data), body


# ---- 자동으로 만든 초안 기억 (지운 초안을 다시 만들지 않으려고) ----
# data/auto_made.json = {"titles": [...], "codes": [...], "programs": {"극장|기획전": [영화...]}}
def load_made(vault):
    import json
    from pathlib import Path
    p = Path(vault) / "data" / "auto_made.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"titles": set(d.get("titles", [])), "codes": set(d.get("codes", [])), "urls": set(d.get("urls", [])),
            "programs": {k: set(v) for k, v in (d.get("programs") or {}).items()}}


def save_made(vault, made):
    import json
    from pathlib import Path
    p = Path(vault) / "data" / "auto_made.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    out = {"titles": sorted(made["titles"]), "codes": sorted(made["codes"]), "urls": sorted(made.get("urls", [])),
           "programs": {k: sorted(v) for k, v in sorted(made["programs"].items())}}
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
