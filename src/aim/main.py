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

# Optional import of PyYAML. If the library is not installed we provide a clear
# error message when configuration commands are used.
try:
    import yaml
except Exception:  # pragma: no cover – import failure is handled at runtime
    yaml = None


def _repo_root() -> Path:
    """Return the absolute path to the repository root.

    The ``main.py`` file lives under ``src/aim``; the repository root is two
    directories up from this file.
    """
    return Path(__file__).resolve().parents[2]


def _load_settings() -> dict:
    """Load ``settings.yaml`` from the repository root.

    Returns a dictionary with at least the ``models_path`` key. If the file does
    not exist, a default configuration is returned and the file is created on
    disk so that users can edit it.
    """
    settings_path = _repo_root() / "settings.yaml"
    default = {"models_path": "./ollama_models"}
    if not settings_path.is_file():
        # Create a default settings file for first‑time users.
        settings_path.write_text(yaml.safe_dump(default) if yaml else "models_path: ./ollama_models\n")
        return default
    if yaml is None:
        raise RuntimeError(
            "PyYAML is required to read settings.yaml. Install it via 'pip install PyYAML'"
        )
    with settings_path.open() as f:
        data = yaml.safe_load(f) or {}
    # Ensure the key exists even if the file is malformed.
    if "models_path" not in data:
        data["models_path"] = default["models_path"]
    return data


def _save_settings(settings: dict) -> None:
    """Write the provided ``settings`` dictionary back to ``settings.yaml``.

    ``settings`` should be serializable by PyYAML.
    """
    if yaml is None:
        raise RuntimeError(
            "PyYAML is required to write settings.yaml. Install it via 'pip install PyYAML'"
        )
    settings_path = _repo_root() / "settings.yaml"
    with settings_path.open("w") as f:
        yaml.safe_dump(settings, f)
    print(f"Updated {settings_path}")


def _write_env(model: str | None = None) -> None:
    """Write environment variables to ``.env`` for ``docker‑compose``.

    The file always includes ``OLLAMA_MODELS_PATH`` derived from ``settings.yaml``.
    If ``model`` is provided the ``OLLAMA_MODEL`` variable is also written; if the
    function is called without a model it preserves any existing ``OLLAMA_MODEL``
    line in the file (useful for the ``aim run`` command).
    """
    env_path = _repo_root() / ".env"
    settings = _load_settings()
    lines = [f"OLLAMA_MODELS_PATH={settings.get('models_path', './ollama_models')}" ]
    if model:
        lines.append(f"OLLAMA_MODEL={model}")
    else:
        # Preserve existing model line if present.
        if env_path.is_file():
            for line in env_path.read_text().splitlines():
                # Preserve only the explicit model variable (not the models path).
                if line.startswith("OLLAMA_MODEL="):
                    lines.append(line)
    env_path.write_text("\n".join(lines) + "\n")
    print(f"Wrote .env file with variables: {', '.join(lines)}")


def _run_compose() -> None:
    """Execute ``docker-compose up --build`` in the repository root.

    The function streams the output of the subprocess directly to the console.
    If the command fails, the exit code is propagated.
    """
    # Ensure the .env file contains the latest configuration before starting.
    _write_env()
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

    # ``aim config`` – configuration sub‑commands (e.g., setting the models path).
    parser_config = subparsers.add_parser("config", help="Configuration commands")
    config_subparsers = parser_config.add_subparsers(dest="config_cmd")
    parser_set_path = config_subparsers.add_parser(
        "set-models-path", help="Set the host directory used to store Ollama models"
    )
    parser_set_path.add_argument("path", help="Path to the models directory on the host")

    args = parser.parse_args()

    if args.command == "ollama":
        # Store the selected model and ensure the .env reflects the current
        # models_path configuration.
        _write_env(args.model)
    elif args.command == "run":
        _run_compose()
    elif args.command == "config":
        # ``config`` has its own sub‑command handling.
        if getattr(args, "config_cmd", None) == "set-models-path":
            # Update the settings file.
            if yaml is None:
                raise RuntimeError(
                    "PyYAML is required to modify settings.yaml. Install it via 'pip install PyYAML'"
                )
            settings = _load_settings()
            settings["models_path"] = args.path
            _save_settings(settings)
            # Refresh .env so the new path is used on the next ``aim run``.
            _write_env()
        else:
            parser.error("config command requires a sub‑command (e.g., set-models-path)")
    else:
        # Default placeholder behaviour.
        print("Hello world")


if __name__ == "__main__":
    # Allow execution via ``python -m aim.main`` for convenience.
    main()
