"""CLI implementation for aimctl (DESIGN.md v1.6)."""

import sys
import subprocess
from pathlib import Path

import click
import questionary
import yaml
from typing import Any

# Import shared utilities and constants from the base module explicitly to avoid
# namespace pollution and to satisfy static analysis tools.
# Import shared utilities and constants from the base module using aliases for the
# configuration paths. This allows us to re‑export the constants as module‑level
# attributes so test code (which monkey‑patches ``src.aimctl.cli.CONFIG_DIR`` etc.)
# Import the base module itself first (needed for monkey‑patch propagation).
from . import cli_base as _cli_base

# Import shared utilities and constants from the base module using aliases for the
# configuration paths. This also brings the needed functions into the current
# namespace.
from .cli_base import (
    CONFIG_DIR as _BASE_CONFIG_DIR,
    SETTINGS_PATH as _BASE_SETTINGS_PATH,
    KEYS_PATH as _BASE_KEYS_PATH,
    DEFAULT_SETTINGS,
    Settings,
    _write_env,
    _repo_root,
    compose_base_args,
    needs_docker_ollama,
    generate_claude_config,
    preseed_claude_trust,
    log_info,
    log_error,
    resolve_endpoint_base_url,  # noqa: F401
)

# Import modular command groups early to satisfy linting rules (E402).
from .cli_litellm import litellm
from .cli_opencode import opencode

# Re‑export configuration constants for external access (e.g., tests that monkey‑
# patch them). By assigning them to names defined in this module, static analysis
# tools see them as real attributes of ``src.aimctl.cli``.
CONFIG_DIR = _BASE_CONFIG_DIR
SETTINGS_PATH = _BASE_SETTINGS_PATH
KEYS_PATH = _BASE_KEYS_PATH

@click.group()
def main() -> None:
    """Root command group for aimctl."""
    pass

# Register subcommands with the main Click group
main.add_command(litellm)
main.add_command(opencode)

# ---------------------------------------------------------------------------
# Wrapper functions to ensure that monkey‑patching of configuration constants in
# the ``src.aimctl.cli`` module (as done by the test suite) propagates to the
# underlying implementation in ``cli_base``.
# ---------------------------------------------------------------------------

def ensure_config_files() -> tuple[Settings, dict[str, Any]]:
    """Proxy to ``cli_base.ensure_config_files`` with updated path constants.

    The test suite monkey‑patches ``CONFIG_DIR``, ``SETTINGS_PATH`` and
    ``KEYS_PATH`` on ``src.aimctl.cli``. Since ``cli_base.ensure_config_files``
    reads those values from its own module globals, we copy the possibly
    monkey‑patched values over before delegating.
    """
    # Update the base module's globals to reflect any monkey‑patched values.
    _cli_base.CONFIG_DIR = CONFIG_DIR
    _cli_base.SETTINGS_PATH = SETTINGS_PATH
    _cli_base.KEYS_PATH = KEYS_PATH
    return _cli_base.ensure_config_files()


@main.command("run")
def run_compose() -> None:
    """Run the Docker-Compose stack (Ollama + aim)."""
    _write_env()
    cwd = str(_repo_root())
    try:
        subprocess.check_call(["docker-compose", "up", "--build"], cwd=cwd)
    except FileNotFoundError:
        subprocess.check_call(["docker", "compose", "up", "--build"], cwd=cwd)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)


@main.group()
def config() -> None:
    """Configuration commands."""
    pass


@config.command("init")
def config_init() -> None:
    """Interactive wizard to set up your settings.yaml."""
    log_info("Welcome to the aimctl configuration wizard!")

    models_path = questionary.text(
        "Where should we store Ollama models?", default="~/.cache/aimctl/ollama_models"
    ).ask()

    litellm_port = questionary.text(
        "Which port should the LiteLLM gateway use?", default="4040"
    ).ask()

    endpoints = {}
    if questionary.confirm("Do you have a local Ollama server?").ask():
        port = questionary.text("Ollama port?", default="11434").ask()
        endpoints["host-ollama"] = {"type": "ollama", "location": "host", "port": int(port)}

    if questionary.confirm("Do you have remote GPU hosts?").ask():
        while True:
            ssh_host = questionary.text("SSH Host alias (from ~/.ssh/config):").ask()
            if not ssh_host:
                break

            remote_port = questionary.text("Remote port (e.g. 11434):").ask()
            local_port = questionary.text("Local forward port (e.g. 11435):").ask()
            ep_type = questionary.select("Endpoint type:", choices=["ollama", "vllm"]).ask()

            ep_name = f"{ssh_host}-{ep_type}"
            endpoints[ep_name] = {
                "type": ep_type,
                "location": "remote",
                "ssh_host": ssh_host,
                "remote_port": int(remote_port),
                "local_port": int(local_port),
            }
            if not questionary.confirm("Add another remote endpoint?").ask():
                break

    models = []
    if endpoints:
        log_info("Now let's define some model aliases...")
        while True:
            ep_name = questionary.select(
                "Which endpoint is this model on?", choices=list(endpoints.keys())
            ).ask()
            model_id = questionary.text("Exact model ID (e.g. llama3.2 or gemma4:26b):").ask()
            alias = questionary.text("Alias for this model (e.g. local-llama):").ask()

            models.append({"name": alias, "endpoint": ep_name, "model": model_id})
            if not questionary.confirm("Add another model?").ask():
                break

    settings = {
        "models_path": models_path,
        "litellm_port": int(litellm_port),
        "endpoints": endpoints,
        "models": models,
        "defaults": DEFAULT_SETTINGS["defaults"],
    }

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(
        yaml.safe_dump(settings, sort_keys=False), encoding="utf-8"
    )
    log_info(f"Configuration saved to {SETTINGS_PATH}")


@config.command("set-models-path")
@click.argument("path")
def config_set_models_path(path: str) -> None:
    """Set the host directory used to store Ollama models."""
    settings, _ = ensure_config_files()
    settings.models_path = path
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with SETTINGS_PATH.open("w") as f:
        yaml.safe_dump(settings.model_dump(), f)
    log_info(f"Updated {SETTINGS_PATH}")
    _write_env()


@config.command("set-litellm-port")
@click.argument("port", type=int)
def config_set_litellm_port(port: int) -> None:
    """Set the host port for the LiteLLM gateway. Requires a restart to take effect."""
    settings, _ = ensure_config_files()
    settings.litellm_port = port
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with SETTINGS_PATH.open("w") as f:
        yaml.safe_dump(settings.model_dump(), f)
    log_info(f"Updated LiteLLM port to {port} in {SETTINGS_PATH}")
    _write_env()
    log_info(
        "Please restart the service for changes to take effect: 'aim litellm stop' then 'aim litellm start'."
    )


@main.group()
def claude() -> None:
    """Launch isolated Claude CLI instances against the shared LiteLLM gateway."""
    pass


@claude.command(
    "start",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("instance")
@click.option(
    "--model",
    "-model",
    "model_name",
    required=False,
    help="Model alias from settings.yaml",
)
@click.option(
    "--workdir",
    default=".",
    type=click.Path(file_okay=False, path_type=Path),
    help="Host workspace directory",
)
@click.pass_context
def claude_start(
    ctx: click.Context, instance: str, model_name: str | None, workdir: Path
) -> None:
    settings, keys = ensure_config_files()

    # Interactive Model Picker if model_name is omitted
    if not model_name:
        aliases = [m.name for m in settings.models]
        if not aliases:
            raise click.ClickException(
                "No models configured in settings.yaml. Run 'aim config init'."
            )

        model_name = questionary.select(
            "Select a model for this instance:", choices=aliases
        ).ask()
        if not model_name:
            raise click.ClickException("No model selected.")

    resolved_workdir = str(workdir.expanduser().resolve())
    instance_claude_dir = CONFIG_DIR / "claude" / instance
    instance_config_dir = CONFIG_DIR / "config" / instance

    instance_claude_dir.mkdir(parents=True, exist_ok=True)
    instance_config_dir.mkdir(parents=True, exist_ok=True)

    # Pre-seed trust state to bypass the folder trust prompt
    preseed_claude_trust(instance_claude_dir)

    # Inject automated config
    generate_claude_config(settings, keys, model_name, instance_config_dir)

    args, env = compose_base_args(
        settings, include_docker_ollama=needs_docker_ollama(settings)
    )
    # Pass environment variables to the container
    env_vars = [
        "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1",
        "CLAUDE_CODE_TRUSTED_WORKSPACE=1",
        f"LLM_MODEL={model_name}",
        f"INSTANCE_WORKDIR={resolved_workdir}",
        f"INSTANCE_CLAUDE_DIR={instance_claude_dir}",
    ]

    run_cmd = [*args, "run", "--rm"]
    for var in env_vars:
        run_cmd.extend(["-e", var])
    if not sys.stdin.isatty():
        run_cmd.append("-T")

    # Volume mounts:
    # 1. Instance state (mounted to Claude's state directory)
    # 2. Instance config (mounted to where Claude Code expects it)
    run_cmd.extend(
        [
            "-v",
            f"{instance_claude_dir}:/root/.claude",
            "-v",
            f"{instance_config_dir}:/root/.config/claude-code",
        ]
    )

    run_cmd.extend(
        ["--name", f"aimctl-claude-{instance}", "llm-cli", "--model", model_name]
    )
    run_cmd.extend(ctx.args)

    proc = subprocess.run(run_cmd, env=env, check=False)
    sys.exit(proc.returncode)


@claude.command("run")
@click.argument("prompt")
@click.option(
    "--model",
    "-model",
    "model_name",
    required=False,
    help="Model alias from settings.yaml",
)
@click.option(
    "--workdir",
    default=".",
    type=click.Path(file_okay=False, path_type=Path),
    help="Host workspace directory",
)
def claude_run(prompt: str, model_name: str, workdir: Path) -> None:
    """One-shot execution: send a prompt to Claude and exit."""
    settings, _ = ensure_config_files()

    if not model_name:
        aliases = [m.name for m in settings.models]
        if not aliases:
            raise click.ClickException("No models configured in settings.yaml.")
        model_name = questionary.select("Select a model:", choices=aliases).ask()
        if not model_name:
            raise click.ClickException("No model selected.")

    resolved_workdir = str(workdir.expanduser().resolve())
    instance_name = "oneshot"
    instance_claude_dir = CONFIG_DIR / "claude" / instance_name
    instance_claude_dir.mkdir(parents=True, exist_ok=True)

    args, env = compose_base_args(
        settings, include_docker_ollama=needs_docker_ollama(settings)
    )
    # Pass environment variables to the container
    env_vars = [
        "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1",
        "CLAUDE_CODE_TRUSTED_WORKSPACE=1",
        f"LLM_MODEL={model_name}",
        f"INSTANCE_WORKDIR={resolved_workdir}",
        f"INSTANCE_CLAUDE_DIR={instance_claude_dir}",
    ]

    run_cmd = [
        *args,
        "run",
        "--rm",
    ]
    for var in env_vars:
        run_cmd.extend(["-e", var])

    run_cmd.extend([
        "-T",
        "--name",
        f"aimctl-claude-{instance_name}",
        "llm-cli",
        "--model",
        model_name,
        prompt,
    ])

    proc = subprocess.run(run_cmd, env=env, check=False)
    sys.exit(proc.returncode)


@claude.command("stop")
@click.argument("instance")
def claude_stop(instance: str) -> None:
    """Stop and remove a specific Claude instance container."""
    settings, _ = ensure_config_files()
    args, env = compose_base_args(settings)
    cmd = [*args, "rm", "-f", "-s", f"aimctl-claude-{instance}"]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        log_error(f"Could not stop instance '{instance}': {proc.stderr.strip()}")
    else:
        log_info(f"Stopped and removed instance '{instance}'.")


@claude.command("delete")
@click.argument("instance")
def claude_delete(instance: str) -> None:
    """Delete the state directory for a specific Claude instance."""
    # We delete both the state and config directories
    claude_dir = CONFIG_DIR / "claude" / instance
    config_dir = CONFIG_DIR / "config" / instance

    found = False
    for d in [claude_dir, config_dir]:
        if d.exists():
            import shutil
            shutil.rmtree(d)
            found = True

    if not found:
        raise click.ClickException(f"Instance '{instance}' not found in {CONFIG_DIR}")

    log_info(f"Deleted state and config directories for instance '{instance}'.")
