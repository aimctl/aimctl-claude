"""OpenCode command group for aimctl.

This module defines the ``opencode`` Click group and its associated commands.
It has been extracted from ``cli.py`` to keep the main CLI file small.
"""
import click
import json
import questionary
import subprocess
import sys
from pathlib import Path

# Import shared utilities and constants explicitly for static analysis.
from .cli_base import (
    CONFIG_DIR,
    ensure_config_files,
    compose_base_args,
    needs_docker_ollama,
    log_info,
    log_error,
)


@click.group()
def opencode() -> None:
    """Launch isolated OpenCode CLI instances against the shared LiteLLM gateway."""
    pass


def write_opencode_config(config_dir, model_name, api_key):
    """Write a V2 compatible opencode.json configuration file."""
    config = {
        "$schema": "https://opencode.ai/config.json",
        "model": f"litellm/{model_name}",
        "providers": {
            "litellm": {
                "name": "LiteLLM",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {
                    "baseURL": "http://host.docker.internal:4040/v1",
                    "apiKey": api_key,
                },
                "models": {
                    model_name: {
                        "modelID": f"openai/{model_name}",
                        "capabilities": {
                            "tools": True,
                            "input": ["text"],
                            "output": ["text"],
                        }
                    }
                },
            }
        },
    }
    config_file = config_dir / "opencode.json"
    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")


@opencode.command(
    "start",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("instance")
@click.option(
    "--model",
    "-m",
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
@click.option(
    "--port",
    "-p",
    type=int,
    help="Host port to map to the OpenCode server (e.g. 8080).",
)
@click.option(
    "--detach",
    "-d",
    is_flag=True,
    help="Run the instance in the background.",
)
@click.pass_context
def opencode_start(
    ctx: click.Context, instance: str, model_name: str | None, workdir: Path, port: int | None, detach: bool
) -> None:
    """Launch isolated OpenCode CLI instances against the shared LiteLLM gateway."""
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
    instance_opencode_dir = CONFIG_DIR / "opencode" / instance

    instance_opencode_dir.mkdir(parents=True, exist_ok=True)

    args, env = compose_base_args(
        settings, include_docker_ollama=needs_docker_ollama(settings)
    )

    session_id = instance if instance.startswith("ses") else f"ses-{instance}"

    # Use the Master Key for the OpenCode container to ensure full access to all aliases
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"
    api_key = master_key

    # Create the V2 compatible config file in the instance directory
    write_opencode_config(instance_opencode_dir, model_name, api_key)

    # Environment variables for the container
    # We use host.docker.internal:4040 to match the host's access to the gateway
    env_vars = [
        f"LLM_MODEL=openai/{model_name}",
        f"INSTANCE_WORKDIR={resolved_workdir}",
        f"INSTANCE_OPENCODE_DIR={instance_opencode_dir}",
        f"OPENAI_API_KEY={api_key}",
        "OPENAI_BASE_URL=http://host.docker.internal:4040/v1",
        "OPENAI_API_BASE=http://host.docker.internal:4040/v1",
        "OPENAI_API_URL=http://host.docker.internal:4040/v1",
        "BASE_URL=http://host.docker.internal:4040/v1",
        # OpenCode specific variables
        f"OPENCODE_API_KEY={api_key}",
        "OPENCODE_API_BASE=http://host.docker.internal:4040/v1",
        f"OPENCODE_MODEL=litellm/{model_name}",
        "OPENCODE_CONFIG=/root/.opencode/opencode.json",
    ]

    # Remove existing container with the same name to avoid conflicts
    container_name = f"aimctl-opencode-{instance}"
    subprocess.run(["docker", "rm", "-f", container_name], capture_output=True)

    if detach:
        # For detached mode, we use 'docker run -dt' to provide the TTY that 'opencode mini' requires
        # while still running in the background.
        run_cmd = [
            "docker", "run", "-dt",
            "--name", f"aimctl-opencode-{instance}",
            "--network", "aimctl_default",
        ]
        for var in env_vars:
            run_cmd.extend(["-e", var])
        run_cmd.extend(["-v", f"{instance_opencode_dir}:/root/.opencode"])
        if port:
            run_cmd.extend(["-p", f"{port}:8000"])
        run_cmd.extend([
            "aimctl-opencode-cli",
            "mini",
            "--standalone",
            "--session", session_id,
            "--model", f"litellm/{model_name}"
        ])
        run_cmd.extend(ctx.args)

        log_info(f"Starting OpenCode instance '{instance}' in background (port {port if port else 'default'}).")
        proc = subprocess.run(run_cmd, env=env, check=False)
        sys.exit(proc.returncode)
    else:
        # For interactive mode, we use 'docker run' to ensure TTY and name control
        run_cmd = [
            "docker", "run", "--rm", "-it",
            "--name", f"aimctl-opencode-{instance}",
            "--network", "aimctl_default",
        ]
        for var in env_vars:
            run_cmd.extend(["-e", var])
        run_cmd.extend(["-v", f"{instance_opencode_dir}:/root/.opencode"])
        if port:
            run_cmd.extend(["-p", f"{port}:8000"])
        run_cmd.extend([
            "aimctl-opencode-cli",
            "mini",
            "--standalone",
            "--session", session_id,
            "--model", f"litellm/{model_name}"
        ])
        run_cmd.extend(ctx.args)

        # Use os.execvp to replace the current process and maintain TTY
        import os
        os.environ.update(env)
        os.execvp(run_cmd[0], run_cmd)


@opencode.command("list")
def opencode_list() -> None:
    """List all running OpenCode instances."""
    try:
        result = subprocess.run(
            ["docker", "ps", "--filter", "name=aimctl-opencode-", "--format", "{{.Names}}\t{{.Ports}}"],
            capture_output=True, text=True, check=True
        )
        output = result.stdout.strip()
        if not output:
            click.echo("No running OpenCode instances found.")
        else:
            click.echo("NAME\t\tPORTS")
            click.echo("-" * 40)
            click.echo(output)
    except Exception as e:
        log_error(f"Failed to list instances: {e}")
        click.echo("Error listing OpenCode instances.")


@opencode.command("stop")
@click.argument("instance")
def opencode_stop(instance: str) -> None:
    """Stop and remove a specific OpenCode instance."""
    # If the user provides the full container name (starting with aimctl-opencode-),
    # use it as is. Otherwise, prepend the prefix.
    if instance.startswith("aimctl-opencode-"):
        name = instance
    else:
        name = f"aimctl-opencode-{instance}"

    try:
        subprocess.run(["docker", "rm", "-f", name], check=True)
        log_info(f"Stopped and removed OpenCode instance '{instance}'.")
        click.echo(f"Instance '{instance}' stopped and removed.")
    except subprocess.CalledProcessError:
        log_error(f"Could not stop instance '{instance}': container {name} not found.")
        click.echo(f"Error: Instance '{instance}' not found or not running.")
