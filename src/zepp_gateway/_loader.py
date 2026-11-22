"""Submodule path resolution and isolated import helpers."""

from __future__ import annotations

import sys
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent
_VENDOR_DIR = _PKG_DIR / "_vendor"
_REPO_ROOT = _PKG_DIR.parents[1]
_SUBMODULES_DIR = _REPO_ROOT / "submodules"

_INITIALIZED = False


def _resolve_paths(root: Path | None = None) -> tuple[Path, Path, Path]:
    """Return (dhaval_path, fjulio_path, matheus_src_path) from _vendor or submodules."""
    if root is None and _VENDOR_DIR.is_dir():
        dhaval = _VENDOR_DIR / "dhaval"
        fjulio = _VENDOR_DIR / "fjulio"
        matheus = _VENDOR_DIR / "matheus"
        if (
            (dhaval / "zepp_mcp" / "__init__.py").is_file()
            and (fjulio / "zepp_client.py").is_file()
            and (matheus / "amazfit_mcp" / "__init__.py").is_file()
        ):
            return dhaval, fjulio, matheus

    sub_dir = (root / "submodules") if root is not None else _SUBMODULES_DIR
    dhaval = sub_dir / "dhaval_zepp-mcp"
    fjulio = sub_dir / "fjulio_amazfit-mcp"
    matheus = sub_dir / "matheus_amazfit-mcp" / "src"
    return dhaval, fjulio, matheus


def validate_submodules(root: Path | None = None) -> tuple[Path, Path, Path]:
    """Verify all three submodule entrypoints exist; raise RuntimeError if missing."""
    dhaval, fjulio, matheus = _resolve_paths(root)
    checks = [
        (dhaval, dhaval / "zepp_mcp" / "__init__.py"),
        (fjulio, fjulio / "zepp_client.py"),
        (matheus, matheus / "amazfit_mcp" / "__init__.py"),
    ]
    for base, sentinel in checks:
        if not sentinel.is_file():
            raise RuntimeError(
                f"Required submodule directory or entrypoint not found: {base} "
                f"(expected {sentinel}). Run `git submodule update --init --recursive`."
            )
    return dhaval, fjulio, matheus


def ensure_submodules() -> None:
    """Register the three upstream submodule paths on sys.path once."""
    global _INITIALIZED
    if _INITIALIZED:
        return

    paths = validate_submodules()
    for path in paths:
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)

    _INITIALIZED = True
