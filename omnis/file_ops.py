"""Direct OS-level file management tools for OMNIS (fast, reliable, with delete guardrail)."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

_CATEGORY_MAP: dict[str, str] = {
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".gif": "Images",
    ".webp": "Images",
    ".svg": "Images",
    ".bmp": "Images",
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".xlsx": "Documents",
    ".csv": "Documents",
    ".pptx": "Documents",
    ".mp4": "Videos",
    ".mkv": "Videos",
    ".avi": "Videos",
    ".mov": "Videos",
    ".webm": "Videos",
    ".mp3": "Audio",
    ".wav": "Audio",
    ".flac": "Audio",
    ".m4a": "Audio",
    ".zip": "Archives",
    ".rar": "Archives",
    ".7z": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".exe": "Installers",
    ".msi": "Installers",
    ".py": "Code",
    ".js": "Code",
    ".ts": "Code",
    ".json": "Code",
    ".html": "Code",
    ".css": "Code",
}

_SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "$RECYCLE.BIN", "System Volume Information"}


def _resolve_path(raw: str) -> Path:
    return Path(os.path.expandvars(raw.strip())).expanduser().resolve()


def list_dir(path: str) -> dict[str, object]:
    """List folders and files in a directory."""
    target = _resolve_path(path)
    if not target.exists():
        return {"ok": False, "error": f"Path not found: {target}"}
    if not target.is_dir():
        return {"ok": False, "error": f"Not a directory: {target}"}
    folders: list[str] = []
    files: list[str] = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if entry.is_dir():
            folders.append(entry.name)
        else:
            files.append(entry.name)
    return {
        "ok": True,
        "path": str(target),
        "folders": folders[:50],
        "files": files[:50],
        "total_folders": len(folders),
        "total_files": len(files),
    }


def create_folder(path: str) -> dict[str, object]:
    """Create a folder (including missing parent directories)."""
    target = _resolve_path(path)
    target.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "created": str(target)}


def copy_item(src: str, dst: str) -> dict[str, object]:
    """Copy a file or directory from src to dst."""
    src_p = _resolve_path(src)
    dst_p = _resolve_path(dst)
    if not src_p.exists():
        return {"ok": False, "error": f"Source not found: {src_p}"}
    if src_p.is_dir():
        final_dst = dst_p / src_p.name if dst_p.exists() and dst_p.is_dir() else dst_p
        shutil.copytree(src_p, final_dst, dirs_exist_ok=True)
        return {"ok": True, "src": str(src_p), "dst": str(final_dst)}
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    out = shutil.copy2(src_p, dst_p)
    return {"ok": True, "src": str(src_p), "dst": str(out)}


def move_item(src: str, dst: str) -> dict[str, object]:
    """Move a file or directory from src to dst."""
    src_p = _resolve_path(src)
    dst_p = _resolve_path(dst)
    if not src_p.exists():
        return {"ok": False, "error": f"Source not found: {src_p}"}
    dst_p.parent.mkdir(parents=True, exist_ok=True)
    out = shutil.move(str(src_p), str(dst_p))
    return {"ok": True, "src": str(src_p), "dst": str(out)}


def rename_item(path: str, new_name: str) -> dict[str, object]:
    """Rename a file or directory in place."""
    src_p = _resolve_path(path)
    if not src_p.exists():
        return {"ok": False, "error": f"Path not found: {src_p}"}
    clean_name = new_name.strip()
    if not clean_name or "/" in clean_name or "\\" in clean_name:
        return {"ok": False, "error": "new_name must be a valid filename without path separators."}
    dst_p = src_p.with_name(clean_name)
    src_p.rename(dst_p)
    return {"ok": True, "old": str(src_p), "new": str(dst_p)}


def search_files(query: str, root: str | None = None, max_results: int = 20) -> dict[str, object]:
    """Search for files or folders matching `query` (case-insensitive substring)."""
    q = query.strip().lower()
    if not q:
        return {"ok": False, "error": "Empty search query"}
    roots: list[Path]
    if root and root.strip():
        roots = [_resolve_path(root)]
    else:
        home = Path.home()
        roots = [p for p in (home / "Desktop", home / "Downloads", home / "Documents") if p.exists()]
        if not roots:
            roots = [home]

    matches: list[str] = []
    limit = max(1, min(100, int(max_results)))
    for r in roots:
        if not r.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in (*dirnames, *filenames):
                if q in name.lower():
                    matches.append(str(Path(dirpath) / name))
                    if len(matches) >= limit:
                        return {"ok": True, "query": query, "matches": matches}
    return {"ok": True, "query": query, "matches": matches}


def organize_folder(path: str) -> dict[str, object]:
    """Batch-organize loose files in a folder into category subfolders (Images, Documents, etc.)."""
    target = _resolve_path(path)
    if not target.exists() or not target.is_dir():
        return {"ok": False, "error": f"Invalid folder: {target}"}
    moved: dict[str, int] = {}
    for entry in list(target.iterdir()):
        if entry.is_dir() or entry.name.startswith("."):
            continue
        category = _CATEGORY_MAP.get(entry.suffix.lower(), "Other")
        dest_dir = target / category
        dest_dir.mkdir(exist_ok=True)
        dest_file = dest_dir / entry.name
        if dest_file.exists():
            dest_file = dest_dir / f"{entry.stem}_copy{entry.suffix}"
        shutil.move(str(entry), str(dest_file))
        moved[category] = moved.get(category, 0) + 1
    return {"ok": True, "path": str(target), "organized": moved, "total_moved": sum(moved.values())}


def open_file(path: str) -> dict[str, object]:
    """Open a file visually using the OS default application."""
    target = _resolve_path(path)
    if not target.exists():
        return {"ok": False, "error": f"File not found: {target}"}
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
        return {"ok": True, "opened": str(target)}
    return {"ok": False, "error": "open_file is only supported on Windows"}


def delete_item(path: str, confirm: bool = False) -> dict[str, object]:
    """Delete a file or folder ONLY after explicit user confirmation (`confirm=True`)."""
    target = _resolve_path(path)
    if not target.exists():
        return {"ok": False, "error": f"Path not found: {target}"}
    if not confirm:
        return {
            "ok": False,
            "requires_confirmation": True,
            "path": str(target),
            "message": f"Confirmation required before deleting '{target.name}'. Ask user via show_message.",
        }
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"ok": True, "deleted": str(target)}
