"""Runtime integration test for ``aimctl litellm models``.

The test creates a temporary configuration directory (under a fake ``$HOME``),
writes a minimal ``settings.yaml`` describing a handful of model aliases, then
executes the installed ``aimctl`` console script as a subprocess. The output is
checked for the presence of each model alias, confirming that the command can
load the configuration and render the table correctly.
"""

import os
import subprocess
from pathlib import Path

import yaml


def _write_test_settings(config_root: Path) -> None:
    """Create ``settings.yaml`` and an empty ``keys.yaml`` for the CLI.

    The configuration mirrors what the original smoke tests used. The
    ``litellm_port`` value is irrelevant for the ``models`` sub‑command, but we
    keep it realistic.
    """
    settings = {
        "models_path": "~/.cache/aimctl/ollama_models",
        "litellm_port": 4040,
        "endpoints": {
            "host-ollama": {"type": "ollama", "location": "host", "port": 11434},
            "jetstream-api": {"type": "vllm", "location": "remote"},
        },
        "models": [
            {"name": "qwen3", "endpoint": "host-ollama", "model": "qwen3.5:4b"},
            {"name": "phi3", "endpoint": "host-ollama", "model": "phi3:latest"},
            {"name": "jetstream-gpt-oss", "endpoint": "jetstream-api", "model": "gpt-oss-120b"},
            {"name": "jetstream-muse", "endpoint": "jetstream-api", "model": "muse-glimmer"},
            {"name": "jetstream-qwen", "endpoint": "jetstream-api", "model": "qwen-3.8-27b"},
            {"name": "jetstream-gemma4", "endpoint": "jetstream-api", "model": "gemma-4-31b-it"},
        ],
        "defaults": {"temperature": 0.7, "max_tokens": 4096, "request_timeout": 300},
    }
    (config_root / "settings.yaml").write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    (config_root / "keys.yaml").write_text("{}", encoding="utf-8")


def test_litellm_models_runtime(tmp_path):
    """Run ``aimctl litellm models`` against a temporary configuration.

    The test verifies that the command exits cleanly and that the table output
    contains all six model aliases defined in the temporary ``settings.yaml``.
    """
    # Build a fake ``$HOME/.config/aimctl`` hierarchy.
    config_dir = tmp_path / ".config" / "aimctl"
    config_dir.mkdir(parents=True, exist_ok=True)
    _write_test_settings(config_dir)

    env = os.environ.copy()
    env["HOME"] = str(tmp_path)

    # Execute the installed console script.
    result = subprocess.run(["aimctl", "litellm", "models"], env=env, capture_output=True, text=True)
    # Debug print – shows return code, stdout, and stderr of the subprocess.
    print(result)
    assert result.returncode == 0, f"aimctl litellm models failed: {result.stderr}"
    output = result.stdout

    # Ensure each defined alias appears in the printed table.
    for alias in [
        "qwen3",
        "phi3",
        "jetstream-gpt-oss",
        "jetstream-muse",
        "jetstream-qwen",
        "jetstream-gemma4",
    ]:
        assert alias in output, f"Alias '{alias}' not found in aimctl output"
