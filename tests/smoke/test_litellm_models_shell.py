"""Real smoke test that executes the ``aim litellm models`` CLI command.

Unlike the unit‑style test that invokes the click command via ``CliRunner``,
this test spawns a separate Python process and runs the entry‑point module as a
shell command. It verifies that the output contains the expected model alias
names.

The test creates a temporary ``~/.config/aimctl`` configuration directory,
writes a minimal ``settings.yaml`` describing six model aliases, and sets the
``HOME`` environment variable so that the subprocess picks up the temporary
configuration.
"""

import os
import subprocess
from pathlib import Path

import yaml


def _write_test_settings(config_root: Path) -> None:
    """Write ``settings.yaml`` and an empty ``keys.yaml`` under ``config_root``.

    ``config_root`` should be the path ``$HOME/.config/aimctl`` where the CLI
    expects to find its configuration files.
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
    # Write settings and an empty keys file.
    (config_root / "settings.yaml").write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    (config_root / "keys.yaml").write_text("{}", encoding="utf-8")


def test_litellm_models_shell_output(tmp_path, monkeypatch):
    """Execute ``aim litellm models`` in a subprocess and check output.

    The test verifies that the command lists all six model aliases defined in
    the temporary configuration.
    """
    # Create a temporary ``$HOME/.config/aimctl`` hierarchy.
    config_dir = tmp_path / ".config" / "aimctl"
    config_dir.mkdir(parents=True, exist_ok=True)
    _write_test_settings(config_dir)

    # Ensure the subprocess sees the temporary ``HOME``.
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)

    # Run the console entry point ``aimctl`` (installed by the package). Using
    # the script ensures the click command group is executed correctly – the
    # ``-m aimctl.cli`` approach would only import the module without invoking
    # ``main()``.
    cmd = ["aimctl", "litellm", "models"]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, f"Command failed (stderr: {proc.stderr})"
    output = proc.stdout

    for alias in [
        "qwen3",
        "phi3",
        "jetstream-gpt-oss",
        "jetstream-muse",
        "jetstream-qwen",
        "jetstream-gemma4",
    ]:
        assert alias in output, f"Alias '{alias}' not found in output"
