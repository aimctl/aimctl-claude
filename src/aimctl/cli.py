"""CLI implementation for aimctl (DESIGN.md v1.6)."""

import sys
import subprocess
import os
from pathlib import Path

import click
# ``questionary`` provides interactive prompts for the CLI. It is an optional
# dependency for non‑interactive use (e.g., during automated tests). If the
# library is not available we provide a minimal stub that raises a clear error
# when any of its functions are called. This allows the module to be imported
# without the extra package, while still surfacing a helpful message if an
# interactive prompt is attempted.
try:
    import questionary  # type: ignore
except ModuleNotFoundError:  # pragma: no cover
    class _QuestionaryStub:
        @staticmethod
        def _unavailable(*_args, **_kwargs):
            raise RuntimeError(
                "The 'questionary' package is required for interactive prompts. "
                "Install it via 'pip install questionary' or run the CLI in "
                "non‑interactive mode."
            )

        # Provide the subset of API used in this module.
        text = _unavailable
        select = _unavailable
        confirm = _unavailable

    questionary = _QuestionaryStub()
import yaml
from typing import Any
import re
import unicodedata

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

# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------

def _sanitize_instance_name(name: str) -> str:
    """Sanitize a user‑provided instance name for Docker container usage.

    Docker container names must match the regular expression ``^[a-zA-Z0-9][a-zA-Z0-9_.-]*$``.
    Users frequently copy‑paste names that contain Unicode look‑alikes (e.g. a non‑breaking hyphen ``\u2011``
    or an en‑dash ``\u2013``) which Docker rejects.  This helper normalises the Unicode string,
    replaces any character outside the allowed set with a hyphen ``-``, and then validates the result.

    If the resulting name still does not satisfy Docker's constraints a ``click.ClickException`` with a clear
    message is raised.
    """
    # Normalise Unicode to a decomposed form. ``unicodedata.normalize('NFKD', ...)``
    # separates characters from their diacritics and converts compatibility
    # characters (such as the non‑breaking hyphen) into their closest ASCII
    # equivalents where possible.
    normalized = unicodedata.normalize("NFKD", name)
    # Replace any character not in the allowed set with a hyphen. This also
    # handles Unicode hyphens or dashes (`\u2010`‑`\u2014`, etc.) because they are
    # not matched by the allowed ASCII ``-`` and will therefore be replaced.
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "-", normalized)
    # Strip any trailing hyphens that may have been introduced by replacing
    # whitespace or other disallowed characters at the end of the string.
    # We deliberately keep leading hyphens so that an input like "-invalid"
    # fails validation and yields a clear ``ClickException``.
    safe_name = safe_name.rstrip("-")
    # Ensure the first character is alphanumeric (Docker requires this).
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$", safe_name):
        raise click.ClickException(
            f"Invalid instance name '{name}'. Docker container names may only contain letters, digits, '_' '.' or '-', "
            "and must start with a letter or digit."
        )
    # If we performed any transformation, log a helpful message.
    if name != safe_name:
        log_info(f"Sanitized instance name '{name}' to '{safe_name}'.")
    return safe_name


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
# ``instance`` is now optional.  If omitted we will generate a unique name based on
# the model alias (e.g., ``jetstream-gemma4-1``) to keep backward compatibility for
# scripts that still provide it explicitly.
@click.argument("instance", required=False)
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
# NOTE: The default execution mode is now **native** (the `claude` binary runs on the
# host machine). Users can explicitly request Docker with the `--docker` flag.
# The historic `--native` flag has been removed to avoid confusion.
@click.option(
    "--docker",
    "docker_flag",
    is_flag=True,
    default=False,
    help="Run Claude using Docker (default is native execution).",
)
@click.pass_context
def claude_start(
    ctx: click.Context,
    instance: str | None,
    model_name: str | None,
    workdir: Path,
    docker_flag: bool = False,
 ) -> None:
    # -----------------------------------------------------------------------
    # Load configuration early – we need ``settings`` for model lookup and later
    # for environment preparation.
    # -----------------------------------------------------------------------
    settings, keys = ensure_config_files()

    # -----------------------------------------------------------------------
    # Resolve the model alias (interactive if not provided).
    # -----------------------------------------------------------------------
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

    # -----------------------------------------------------------------------
    # Determine the instance name. If the user omitted it we generate a unique
    # name based on the model alias (e.g., ``jetstream-gemma4-1``). The result is
    # passed through ``_sanitize_instance_name`` to guarantee compliance with
    # Docker naming rules.
    # -----------------------------------------------------------------------
    if not instance:
        base_name = _sanitize_instance_name(model_name)
        try:
            proc = subprocess.run(
                [
                    "docker",
                    "ps",
                    "-a",
                    "--filter",
                    f"name=aimctl-claude-{base_name}",
                    "--format",
                    "{{.Names}}",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            # Docker CLI not available – start numbering from 1.
            existing_count = 0
        else:
            existing_names = [
                line for line in proc.stdout.splitlines() if line.strip()
            ]
            existing_count = len(existing_names)
        candidate = f"{base_name}-{existing_count + 1}"
        instance = _sanitize_instance_name(candidate)
    else:
        # Clean up the user‑provided instance name.
        instance = _sanitize_instance_name(instance)

    # Determine execution mode.  By default we run *native*; if the user passes
    # ``--docker`` we switch to the Docker path.
    use_native = not docker_flag

    # Model name is already resolved earlier; no further interactive prompt needed.

    resolved_workdir = str(workdir.expanduser().resolve())

    # Build the common environment variable list used by both Docker and native runs.
    # These are the same variables that were previously injected into the Docker
    # container via ``-e`` flags.
    settings, keys = ensure_config_files()
    master_key = (
        keys.get("AIMCTL_LITELLM_KEY")
        or keys.get("LITELLM_MASTER_KEY")
        or "sk-default-key"
    )

    env_vars = [
        "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1",
        "CLAUDE_CODE_TRUSTED_WORKSPACE=1",
        f"LLM_MODEL={model_name}",
        f"ANTHROPIC_API_KEY={master_key}",
        f"ANTHROPIC_AUTH_TOKEN={master_key}",
        f"ANTHROPIC_MODEL={model_name}",
        f"ANTHROPIC_DEFAULT_OPUS_MODEL={model_name}",
        f"ANTHROPIC_DEFAULT_SONNET_MODEL={model_name}",
        f"ANTHROPIC_DEFAULT_HAIKU_MODEL={model_name}",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
    ]

    if use_native:
        # -------------------------------------------------------------------
        # Native execution: run the local ``claude`` binary directly.
        # -------------------------------------------------------------------
        # Ensure a config directory exists where Claude Code expects its
        # generated ``config.json``.
        native_config_dir = Path.home() / ".config" / "claude-code"
        generate_claude_config(settings, keys, model_name, native_config_dir)

        # Build an environment dictionary from the current process env and the
        # calculated ``env_vars``.
        native_env = os.environ.copy()
        for var in env_vars:
            k, v = var.split("=", 1)
            native_env[k] = v

        # Execute the binary. ``ctx.args`` contains any extra arguments the user
        # passed after ``instance`` (e.g., ``-- <extra>``). Preserve them.
        cmd = ["claude"] + ctx.args
        proc = subprocess.run(cmd, env=native_env, check=False)
        sys.exit(proc.returncode)

    # -------------------------------------------------------------------
    # Docker execution (original behaviour)
    # -------------------------------------------------------------------
    instance_claude_dir = CONFIG_DIR / "claude" / instance
    instance_config_dir = CONFIG_DIR / "config" / instance

    instance_claude_dir.mkdir(parents=True, exist_ok=True)
    instance_config_dir.mkdir(parents=True, exist_ok=True)

    # Pre‑seed trust state to bypass the folder trust prompt
    preseed_claude_trust(instance_claude_dir)

    # Inject automated config for the container
    generate_claude_config(settings, keys, model_name, instance_config_dir)

    args, env = compose_base_args(
        settings, include_docker_ollama=needs_docker_ollama(settings)
    )
    # Ensure the host environment for Docker Compose has the appropriate
    # variables for the host‑side volume mounts defined in ``docker-compose.yml``.
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)
    # Pass environment variables to the container
    env_vars.extend([
        f"INSTANCE_WORKDIR={resolved_workdir}",
        f"INSTANCE_CLAUDE_DIR={instance_claude_dir}",
    ])

    run_cmd = [*args, "run", "--rm"]
    for var in env_vars:
        run_cmd.extend(["-e", var])
    # The original implementation added "-T" (disable TTY) when the host stdin
    # was not a TTY. This caused the ``claude`` binary (which expects an
    # interactive terminal or input from stdin) to error out with:
    # "Input must be provided either through stdin or as a prompt argument when using --print".
    # Removing the ``-T`` flag lets Docker allocate a pseudo‑TTY by default,
    # allowing the interactive Claude CLI to run correctly even when the
    # surrounding process is non‑interactive (e.g., when invoked from a CI job
    # or the test harness).
    # If the user explicitly wants to disable TTY allocation they can pass the
    # ``--no-tty`` flag in the future – but for now we keep the default behaviour.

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

    # Run the Docker Compose command from the repository root where the
    # ``docker-compose.yml`` (or ``docker-compose.yaml``) file resides. This
    # enables ``aimctl claude start`` to be invoked from any working directory
    # (e.g., a temporary junk folder) without Docker complaining about a missing
    # configuration file.
    proc = subprocess.run(run_cmd, env=env, cwd=str(_repo_root()), check=False)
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
    # As with ``claude start``, ensure Docker Compose receives the correct host‑side
    # environment variables for the volume mount of the workspace.
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)
    # Pass environment variables to the container
    env_vars = [
        "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1",
        "CLAUDE_CODE_TRUSTED_WORKSPACE=1",
        f"LLM_MODEL={model_name}",
        f"INSTANCE_WORKDIR={resolved_workdir}",
        f"INSTANCE_CLAUDE_DIR={instance_claude_dir}",
    ]
    # Mirror the working environment configuration
    settings, keys = ensure_config_files()
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"

    # These specific names are used by Claude Code for auth and model routing
    env_vars.append(f"ANTHROPIC_API_KEY={master_key}")
    env_vars.append(f"ANTHROPIC_AUTH_TOKEN={master_key}")
    env_vars.append(f"ANTHROPIC_MODEL={model_name}")
    env_vars.append(f"ANTHROPIC_DEFAULT_OPUS_MODEL={model_name}")
    env_vars.append(f"ANTHROPIC_DEFAULT_SONNET_MODEL={model_name}")
    env_vars.append(f"ANTHROPIC_DEFAULT_HAIKU_MODEL={model_name}")
    env_vars.append("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1")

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
    instance = _sanitize_instance_name(instance)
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
    # Sanitize the instance name (same rules as start/stop) to avoid path traversal
    instance = _sanitize_instance_name(instance)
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
