from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

MAX_FILE_CHARS = 6000
MAX_TOTAL_CHARS = 30000
MAX_ENTRIES = 200
TRIM = "\"'`()[]{}<>,;:!?"


def _resolve(candidate: str, bases: list[Path]) -> Path | None:
    cleaned = candidate.strip().strip(TRIM).removeprefix("@")
    if len(cleaned) > 400 or set(cleaned) <= set("./~\\"):
        return None
    path = Path(cleaned).expanduser()
    for found in [path] if path.is_absolute() else [base / path for base in bases]:
        try:
            if found.exists():
                resolved = found.resolve()
                return None if any(part.startswith(".") for part in resolved.parts) else resolved
        except OSError:
            return None
    return None


def find_paths(text: str, bases: list[Path]) -> list[Path]:
    """Files and folders named in the text: the whole text, or any word with a slash, a dot or a leading @ or ~."""
    words = [text] + [word for word in text.split() if any(mark in word.rstrip(".,") for mark in "/.@~")]
    found: list[Path] = []
    for word in words:
        path = _resolve(word, bases) or _resolve(word.rstrip("."), bases)
        if path is not None and path not in found:
            found.append(path)
    return found


def _hidden(path: Path, root: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def _read(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def show_paths(paths: list[Path]) -> tuple[str, list[dict[str, Any]]]:
    """The text an agent is shown for these paths, and a record of each file that went into it."""
    sections: list[str] = []
    shown: list[dict[str, Any]] = []
    room = MAX_TOTAL_CHARS
    seen: set[Path] = set()
    for path in paths:
        files = [path]
        if path.is_dir():
            inside = sorted(entry for entry in path.rglob("*") if entry.is_file() and not _hidden(entry, path))
            listing = "\n".join(str(entry.relative_to(path)) for entry in inside[:MAX_ENTRIES])
            more = f"\n… and {len(inside) - MAX_ENTRIES} more" if len(inside) > MAX_ENTRIES else ""
            sections.append(f"Folder {path} holds {len(inside)} files:\n{listing}{more}")
            files = inside
        for file in files:
            content = _read(file) if room > 0 and file not in seen else None
            if content is None:
                continue
            seen.add(file)
            part = content[: min(MAX_FILE_CHARS, room)]
            room -= len(part)
            cut = len(part) < len(content)
            sections.append(f"File {file}{' (first part only)' if cut else ''}:\n{part}")
            shown.append({"path": str(file), "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(), "complete": not cut})
    return "\n\n".join(sections), shown


def show_named(texts: list[str], bases: list[Path]) -> tuple[str, list[dict[str, Any]]]:
    paths: list[Path] = []
    for text in texts:
        paths += [path for path in find_paths(text, bases) if path not in paths]
    return show_paths(paths)
