"""Submodule path resolution and isolated import helpers."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _resolve_submodules_dir() -> Path:
    """Resolve the submodules directory across editable, wheel, and custom installs."""
    env_dir = os.environ.get("ZEPP_GATEWAY_SUBMODULES_DIR")
    if env_dir:
        candidate = Path(env_dir).expanduser().resolve()
        if candidate.is_dir():
            return candidate

    repo_submodules = Path(__file__).resolve().parents[2] / "submodules"
    if repo_submodules.is_dir():
        return repo_submodules

    bundled_submodules = Path(__file__).resolve().parent / "_submodules"
    if bundled_submodules.is_dir():
        return bundled_submodules

    return repo_submodules


_SUBMODULES_DIR = _resolve_submodules_dir()

DHAVAL_DIR = _SUBMODULES_DIR / "dhaval_zepp-mcp"
FJULIO_DIR = _SUBMODULES_DIR / "fjulio_amazfit-mcp"
MATHEUS_SRC_DIR = _SUBMODULES_DIR / "matheus_amazfit-mcp" / "src"

_INITIALIZED = False


def ensure_submodules() -> None:
    """Register the three upstream submodule paths on sys.path once."""
    global _INITIALIZED
    if _INITIALIZED:
        return

    for path in (DHAVAL_DIR, FJULIO_DIR, MATHEUS_SRC_DIR):
        if not path.is_dir():
            raise RuntimeError(
                f"Required submodule directory not found: {path}. "
                "Run `git submodule update --init --recursive`."
            )
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)

    _INITIALIZED = True
