"""aimctl: Orchestrator for single-gateway LiteLLM and parallel Claude CLI sessions.

The version of the package is determined **at runtime** with the following
fallback order:

1. **Distribution metadata** – ``importlib.metadata.version('aimctl-claude')``.
   When the package is installed (including via ``pipx``) this metadata contains
   the version that was computed at build time from the top‑level ``VERSION``
   file. This is the preferred source because it works even when the source
   ``VERSION`` file is not shipped with the wheel.
2. **Source ``VERSION`` file** – When the package is being used directly from a
   checkout (e.g., running the code without installing it), we read the file at
   the repository root. This mirrors the previous behaviour and keeps the
   development workflow unchanged.
3. **Fallback** – If both of the above fail we return ``"0.0.0"`` to avoid a
   hard import error.
"""

from pathlib import Path
from importlib import metadata


def _read_version_file() -> str:
    """Read the version from the top‑level ``VERSION`` file.

    The file is located two directories above this module (``src/aimctl`` →
    repository root). If the file cannot be read we return an empty string so
    that the caller can decide on a fallback.
    """
    version_path = Path(__file__).resolve().parents[2] / "VERSION"
    try:
        return version_path.read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def _determine_version() -> str:
    """Determine the package version using the hierarchy described in the module docstring.
    """
    # 1️⃣ Try distribution metadata – this works for installed wheels, including
    #    those installed via pipx. The distribution name is the one declared in
    #    ``pyproject.toml`` under ``[project]``.
    try:
        return metadata.version("aimctl-claude")
    except metadata.PackageNotFoundError:
        # Not installed as a distribution (e.g., running from a source checkout).
        pass
    except Exception:
        # Any unexpected error – we fall back to the file.
        pass

    # 2️⃣ Read the VERSION file from the source tree.
    version_from_file = _read_version_file()
    if version_from_file:
        return version_from_file

    # 3️⃣ Final fallback – indicate an unknown version but keep the import safe.
    return "0.0.0"


__version__: str = _determine_version()
