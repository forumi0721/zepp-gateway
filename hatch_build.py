"""Custom Hatchling build hook to validate and bundle upstream submodules."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

_FJULIO_FILES = (
    "decoder.py",
    "known_devices.py",
    "normalize.py",
    "training.py",
    "zepp_client.py",
)


def _check_submodules(root: Path) -> None:
    sub = root / "submodules"
    required = [
        sub / "dhaval_zepp-mcp" / "zepp_mcp" / "__init__.py",
        sub / "matheus_amazfit-mcp" / "src" / "amazfit_mcp" / "__init__.py",
        *(sub / "fjulio_amazfit-mcp" / name for name in _FJULIO_FILES),
    ]
    missing = [str(p.relative_to(root)) for p in required if not p.is_file()]
    if missing:
        raise RuntimeError(
            "Cannot build zepp-gateway: missing upstream submodule files: "
            f"{', '.join(missing)}. Run `git submodule update --init --recursive`."
        )


class CustomBuildHook(BuildHookInterface):
    """Validates submodules exist and bundles them into zepp_gateway/_vendor/."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        root = Path(self.root)
        _check_submodules(root)

        if self.target_name != "wheel":
            return

        force_include = build_data.setdefault("force_include", {})
        sub = root / "submodules"

        force_include[str(sub / "dhaval_zepp-mcp" / "zepp_mcp")] = (
            "zepp_gateway/_vendor/dhaval/zepp_mcp"
        )
        force_include[str(sub / "matheus_amazfit-mcp" / "src" / "amazfit_mcp")] = (
            "zepp_gateway/_vendor/matheus/amazfit_mcp"
        )
        for name in _FJULIO_FILES:
            force_include[str(sub / "fjulio_amazfit-mcp" / name)] = (
                f"zepp_gateway/_vendor/fjulio/{name}"
            )
