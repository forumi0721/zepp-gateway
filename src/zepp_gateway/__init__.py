"""Unified Zepp/Amazfit client wrapping upstream submodules."""

from __future__ import annotations

from ._loader import ensure_submodules
from .auth import UnifiedCredential, ZeppAuthError, ZeppAuthManager
from .client import ZeppGateway

__all__ = [
    "UnifiedCredential",
    "ZeppAuthError",
    "ZeppAuthManager",
    "ZeppGateway",
    "ensure_submodules",
]
