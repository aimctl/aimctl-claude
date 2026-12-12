"""CLI implementation for aimctl (DESIGN.md v1.6)."""

import sys
import subprocess
import os
from pathlib import Path
import click
import yaml
import re
import unicodedata
from typing import Any

from . import __version__
from . import cli_base as _cli_base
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
    resolve_endpoint_base_url,
)
from .cli_litellm import litellm, litellm_start, litellm_stop
from .cli_opencode import opencode

CONFIG_DIR = _BASE_CONFIG_DIR
SETTINGS_PATH = _BASE_SETTINGS_PATH

@click.group()
@click.version_option(version=__version__, prog_name="aimctl")
def cli_group():
    """Root command group for aimctl."""
    pass

def main():
    """Entry point for aimctl."""
    if len(sys.argv) > 1:
        if sys.argv[1] == 'start':
            sys.argv[1:] = ['litellm', 'start']
        elif sys.argv[1] == 'stop':
            sys.argv[1:] = ['litellm', 'stop']
    return cli_group()

cli_group.add_command(litellm)
cli_group.add_command(opencode)

@cli_group.command("run")
def run_compose():
    """Run the Docker-Compose stack (Ollama + aim)."""
    _write_env()
    cwd = str(_repo_root())
    try:
        subprocess.check_call(["docker-compose", "up", "--build"], cwd=cwd)
    except FileNotFoundError:
        subprocess.check_call(["docker", "compose", "up", "--build"], cwd=cwd)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)

@cli_group.command("start")
def start_alias():
    """Alias for `aimctl litellm start`."""
    litellm_start()

@cli_group.command("stop")
def stop_alias():
    """Alias for `aimctl litellm stop`."""
    litellm_stop()

@cli_group.group()
def config():
    """Configuration commands."""
    pass

@config.command("init")
def config_init():
    """Interactive wizard to set up your settings.yaml."""
    log_info("Welcome to the aimctl configuration wizard!")
    models_path = questionary.text("Where should we store Ollama models?", default="~/.cache/aimctl/ollama_models").ask()
    litellm_port = questionary.text("Which port should the LiteLLM gateway use?", default="4040").ask()
    endpoints = {}
    if questionary.confirm("Do you have a local Ollama server?").ask():
        port = questionary.text("Ollama port?", default="11434").ask()
        endpoints["host-ollama"] = {"type": "ollama", "location": "host", "port": int(port)}
    if questionary.confirm("Do you have remote GPU hosts?").ask():
        while True:
            ssh_host = questionary.text("SSH Host alias (from ~/.ssh/config):").ask()
            if not ssh_host: break
            remote_port = questionary.text("Remote port (e.g. 11434):").ask()
            local_port = questionary.text("Local forward port (e.g. 11435):").ask()
            ep_type = questionary.select("Endpoint type:", choices=["ollama", "vllm"]).ask()
            ep_name = f"{ssh_host}-{ep_type}"
            endpoints[ep_name] = {"type": ep_type, "location": "remote", "ssh_host": ssh_host, "remote_port": int(remote_port), "local_port": int(local_port)}
            if not questionary.confirm("Add another remote endpoint?").ask(): break
    models = []
    if endpoints:
        log_info("Now let's define some model aliases...")
        while True:
            ep_name = questionary.select("Which endpoint is this model on?", choices=list(endpoints.keys())).ask()
            model_id = questionary.text("Exact model ID (e.g. llama3.2 or gemma4:26b):").ask()
            alias = questionary.text("Alias for this model (e.g. local-llama):").ask()
            models.append({"name": alias, "endpoint": ep_name, "model": model_id})
            if not questionary.confirm("Add another model?").ask(): break
    settings = {"models_path": models_path, "litellm_port": int(litellm_port), "endpoints": endpoints, "models": models, "defaults": DEFAULT_SETTINGS["defaults"]}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    log_info(f"Configuration saved to {SETTINGS_PATH}")

@config.command("set-models-path")
@click.argument("path")
def config_set_models_path(path):
    settings, _ = ensure_config_files()
    settings.models_path = path
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with SETTINGS_PATH.open("w") as f:
        yaml.safe_dump(settings.model_dump(), f)
    log_info(f"Updated {SETTINGS_PATH}")
    _write_env()

@config.command("set-litellm-port")
@click.argument("port", type=int)
def config_set_litellm_port(port):
    settings, _ = ensure_config_files()
    settings.litellm_port = port
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with SETTINGS_PATH.open("w") as f:
        yaml.safe_dump(settings.model_dump(), f)
    log_info(f"Updated LiteLLM port to {port} in {SETTINGS_PATH}")
    _write_env()
    log_info("Please restart the service for changes to take effect: 'aim litellm stop' then 'aim litellm start'.")

@cli_group.group(invoke_without_command=True)
@click.pass_context
def claude(ctx):
    if ctx.invoked_subcommand is None:
        ctx.invoke(claude_start, instance=None, model_name="jetstream-gemma4", workdir=Path("."), docker_flag=False)

@claude.command("start", context_settings={"ignore_unknown_options": True, "allow_extra_args": True})
@click.argument("instance", required=False)
@click.option("--model", "-model", "model_name", required=False, help="Model alias from settings.yaml")
@click.option("--workdir", default=".", type=click.Path(file_okay=False, path_type=Path), help="Host workspace directory")
@click.option("--docker", "docker_flag", is_flag=True, default=False, help="Run Claude using Docker (default is native execution).")
@click.pass_context
def claude_start(ctx, instance, model_name, workdir, docker_flag=False):
    settings, keys = ensure_config_files()
    if not model_name:
        aliases = [m.name for m in settings.models]
        if not aliases: raise click.ClickException("No models configured in settings.yaml. Run 'aim config init'.")
        model_name = questionary.select("Select a model for this instance:", choices=aliases).ask()
        if not model_name: raise click.ClickException("No model selected.")
    if not instance:
        base_name = _sanitize_instance_name(model_name)
        try:
            proc = subprocess.run(["docker", "ps", "-a", "--filter", f"name=aimctl-claude-{base_name}", "--format", "{{.Names}}"], capture_output=True, text=True, check=False)
        except FileNotFoundError:
            existing_count = 0
        else:
            existing_names = [line for line in proc.stdout.splitlines() if line.strip()]
            existing_count = len(existing_names)
        candidate = f"{base_name}-{existing_count + 1}"
        instance = _sanitize_instance_name(candidate)
    else:
        instance = _sanitize_instance_name(instance)
    use_native = not docker_flag
    resolved_workdir = str(workdir.expanduser().resolve())
    settings, keys = ensure_config_files()
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"
    env_vars = ["CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1", "CLAUDE_CODE_TRUSTED_WORKSPACE=1", f"LLM_MODEL={model_name}", f"ANTHROPIC_API_KEY={master_key}", f"ANTHROPIC_AUTH_TOKEN={master_key}", f"ANTHROPIC_MODEL={model_name}", f"ANTHROPIC_DEFAULT_OPUS_MODEL={model_name}", f"ANTHROPIC_DEFAULT_SONNET_MODEL={model_name}", f"ANTHROPIC_DEFAULT_HAIKU_MODEL={model_name}", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1"]
    if use_native:
        native_config_dir = Path.home() / ".config" / "claude-code"
        generate_claude_config(settings, keys, model_name, native_config_dir)
        native_env = os.environ.copy()
        for var in env_vars:
            k, v = var.split("=", 1)
            native_env[k] = v
        cmd = ["claude"] + ctx.args
        proc = subprocess.run(cmd, env=native_env, check=False)
        sys.exit(proc.returncode)
    instance_claude_dir = CONFIG_DIR / "claude" / instance
    instance_config_dir = CONFIG_DIR / "config" / instance
    instance_claude_dir.mkdir(parents=True, exist_ok=True)
    instance_config_dir.mkdir(parents=True, exist_ok=True)
    preseed_claude_trust(instance_claude_dir)
    generate_claude_config(settings, keys, model_name, instance_config_dir)
    args, env = compose_base_args(settings, include_docker_ollama=needs_docker_ollama(settings))
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)
    env_vars.extend([f"INSTANCE_WORKDIR={resolved_workdir}", f"INSTANCE_CLAUDE_DIR={instance_claude_dir}"])
    run_cmd = [*args, "run", "--rm"]
    for var in env_vars:
        run_cmd.extend(["-e", var])
    run_cmd.extend(["-T", "--name", f"aimctl-claude-{instance}", "llm-cli", "--model", model_name])
    run_cmd.extend(ctx.args)
    proc = subprocess.run(run_cmd, env=env, cwd=str(_repo_root()), check=False)
    sys.exit(proc.returncode)

@claude.command("gemma4")
@click.argument("instance", required=False)
@click.option("--workdir", default=".", type=click.Path(file_okay=False, path_type=Path), help="Host workspace directory")
@click.option("--docker", "docker_flag", is_flag=True, default=False, help="Run Claude using Docker (default is native execution).")
@click.pass_context
def claude_gemma4(ctx, instance, workdir, docker_flag=False):
    ctx.invoke(claude_start, instance=instance, model_name="jetstream-gemma4", workdir=workdir, docker_flag=docker_flag)

@claude.command("run")
@click.argument("prompt")
@click.option("--model", "-model", "model_name", required=False, help="Model alias from settings.yaml")
@click.option("--workdir", default=".", type=click.Path(file_okay=False, path_type=Path), help="Host workspace directory")
def claude_run(prompt, model_name, workdir):
    settings, _ = ensure_config_files()
    if not model_name:
        aliases = [m.name for m in settings.models]
        if not aliases: raise click.ClickException("No models configured in settings.yaml.")
        model_name = questionary.select("Select a model:", choices=aliases).ask()
        if not model_name: raise click.ClickException("No model selected.")
    resolved_workdir = str(workdir.expanduser().resolve())
    instance_name = "oneshot"
    instance_claude_dir = CONFIG_DIR / "claude" / instance_name
    instance_claude_dir.mkdir(parents=True, exist_ok=True)
    args, env = compose_base_args(settings, include_docker_ollama=needs_docker_ollama(settings))
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)
    env_vars = ["CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1", "CLAUDE_CODE_TRUSTED_WORKSPACE=1", f"LLM_MODEL={model_name}", f"INSTANCE_WORKDIR={resolved_workdir}", f"INSTANCE_CLAUDE_DIR={instance_claude_dir}"]
    settings, keys = ensure_config_files()
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"
    env_vars.append(f"ANTHROPIC_API_KEY={master_key}")
    env_vars.append(f"ANTHROPIC_AUTH_TOKEN={master_key}")
    env_vars.append(f"ANTHROPIC_MODEL={model_name}")
    env_vars.append(f"ANTHROPIC_DEFAULT_OPUS_MODEL={model_name}")
    env_vars.append(f"ANTHROPIC_DEFAULT_SONNET_MODEL={model_name}")
    env_vars.append(f"ANTHROPIC_DEFAULT_HAIKU_MODEL={model_name}")
    env_vars.append("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1")
    run_cmd = [*args, "run", "--rm"]
    for var in env_vars:
        run_cmd.extend(["-e", var])
    run_cmd.extend(["-T", "--name", f"aimctl-claude-{instance_name}", "llm-cli", "--model", model_name, prompt])
    proc = subprocess.run(run_cmd, env=env, check=False)
    sys.exit(proc.returncode)

@claude.command("stop")
@click.argument("instance")
def claude_stop(instance):
    instance = _sanitize_instance_name(instance)
    settings, _ = ensure_config_files()
    args, env = compose_base_args(settings)
    cmd = [*args, "rm", "-f", "-s", f"aimctl-claude-{instance}"]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0: log_error(f"Could not stop instance '{instance}': {proc.stderr.strip()}")
    else: log_info(f"Stopped and removed instance '{instance}'.")

@claude.command("delete")
@click.argument("instance")
def claude_delete(instance):
    instance = _sanitize_instance_name(instance)
    claude_dir = CONFIG_DIR / "claude" / instance
    config_dir = CONFIG_DIR / "config" / instance
    found = False
    for d in [claude_dir, config_dir]:
        if d.exists():
            import shutil
            shutil.rmtree(d)
            found = True
    if not found: raise click.ClickException(f"Instance '{instance}' not found in {CONFIG_DIR}")
    log_info(f"Deleted state and config directories for instance '{instance}'.")

def ensure_config_files():
    _cli_base.CONFIG_DIR = CONFIG_DIR
    _cli_base.SETTINGS_PATH = SETTINGS_PATH
    _cli_base.KEYS_PATH = KEYS_PATH
    return _cli_base.ensure_config_files()

if __name__ == "__main__":
    sys.exit(main())
