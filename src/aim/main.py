"""Entry point for the `aim` command.

The CLI supports two sub‑commands that are useful for the Docker‑Compose based
deployment you requested:

* ``aim ollama <model>`` – writes the chosen Ollama model name to a ``.env``
  file at the repository root. The ``docker-compose.yml`` file reads this
  variable and passes it to the ``aim`` service.
* ``aim run`` – invokes ``docker-compose up --build`` to start both the Ollama
  service and the ``aim`` service. The ``aim`` service simply prints a greeting
  (or could be extended to call the model). The command is executed via
  ``subprocess`` so that the user sees the container output in the terminal.

If no sub‑command is provided the script falls back to the original placeholder
behaviour and prints ``Hello world``.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def _repo_root() -> Path:
    """Return the absolute path to the repository root.

    The ``main.py`` file lives under ``src/aim``; the repository root is two
    directories up from this file.
    """
    return Path(__file__).resolve().parents[2]


def _write_env(model: str) -> None:
    """Write ``OLLAMA_MODEL`` to a ``.env`` file at the repository root.

    ``docker-compose`` automatically loads variables defined in a ``.env`` file
    located next to the ``docker-compose.yml`` file.
    """
    env_path = _repo_root() / ".env"
    env_path.write_text(f"OLLAMA_MODEL={model}\n")
    print(f"Wrote OLLAMA_MODEL='{model}' to {env_path}")


def _run_compose() -> None:
    """Execute ``docker-compose up --build`` in the repository root.

    The function streams the output of the subprocess directly to the console.
    If the command fails, the exit code is propagated.
    """
    cwd = str(_repo_root())
    try:
        # ``docker-compose`` is the legacy command; newer Docker installations
        # provide ``docker compose``. We attempt the legacy command first because
        # it is more widely installed on CI systems.
        subprocess.check_call(["docker-compose", "up", "--build"], cwd=cwd)
    except FileNotFoundError:
        # Fallback to the newer ``docker compose`` syntax.
        subprocess.check_call(["docker", "compose", "up", "--build"], cwd=cwd)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(prog="aim", description="aimctl-claude CLI")
    subparsers = parser.add_subparsers(dest="command")

    # ``aim ollama <model>`` – store the selected model.
    parser_ollama = subparsers.add_parser(
        "ollama", help="Select an Ollama model to use (writes to .env)"
    )
    parser_ollama.add_argument("model", help="Name of the Ollama model (e.g., llama2)")

    # ``aim run`` – start the Docker Compose environment.
    subparsers.add_parser("run", help="Run the Docker‑Compose stack (Ollama + aim)")

    args = parser.parse_args()

    if args.command == "ollama":
        _write_env(args.model)
    elif args.command == "run":
        _run_compose()
    else:
        # Default placeholder behaviour.
        print("Hello world")


if __name__ == "__main__":
    # Allow execution via ``python -m aim.main`` for convenience.
    main()
