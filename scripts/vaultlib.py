"""Shared helpers for reading the Obsidian vault."""
import datetime as dt
import re
from pathlib import Path

import yaml

FOLDERS = {
    "film": "films",
    "theater": "theaters",
    "program": "programs",
    "curation": "curation",
    "newsletter": "newsletter",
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
