"""CLI implementation for aimctl (DESIGN.md v1.6)."""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import click
import questionary
import yaml
from pydantic import ValidationError

from .models import Endpoint, Settings

# Configuration Constants
CONFIG_DIR = Path.home() / ".config" / "aimctl"
SETTINGS_PATH = CONFIG_DIR / "settings.yaml"
KEYS_PATH = CONFIG_DIR / "keys.yaml"
GENERATED_LITELLM_PATH = CONFIG_DIR / "litellm.generated.yaml"
INSTANCES_DIR = CONFIG_DIR / "instances"
TUNNELS_STATE_PATH = CONFIG_DIR / "tunnels.json"
LOG_FILE = CONFIG_DIR / "logs" / "aimctl.log"

DEFAULT_SETTINGS = {
    "models_path": "~/.cache/aimctl/ollama_models",
    "litellm_port": 4040,
    "endpoints": {
        "host-ollama": {
            "type": "ollama",
            "location": "host",
            "port": 11434,
        },
        "host-vllm": {
            "type": "vllm",
            "location": "host",
            "port": 8000,
        },
    },
    "models": [
        {
            "name": "host-gemma",
            "endpoint": "host-ollama",
            "model": "gemma4:26b",
        },
        {
            "name": "local-vllm",
            "endpoint": "host-vllm",
            "model": "Qwen/Qwen2.5-Coder-32B-Instruct",
        },
    ],
    "defaults": {
        "temperature": 0.7,
        "max_tokens": 4096,
        "request_timeout": 300,
    },
}

DEFAULT_KEYS: dict[str, Any] = {}

# Global Logger
logger = logging.getLogger("aimctl")


def setup_logging(verbose: bool) -> None:
    """Configure structured logging to file and console."""
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    level = logging.DEBUG if verbose else logging.INFO

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)],
    )
    # Silence noisy libraries
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def log_info(msg: str) -> None:
    logger.info(msg)
    click.echo(msg)


def log_warn(msg: str) -> None:
    logger.warning(msg)
    click.echo(click.style(msg, fg="yellow"))


def log_error(msg: str) -> None:
    logger.error(msg)
    click.echo(click.style(msg, fg="red"), err=True)


def ensure_config_files() -> tuple[Settings, dict[str, Any]]:
    """Create default settings.yaml and keys.yaml (0600) if missing, and validate."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not SETTINGS_PATH.exists():
        SETTINGS_PATH.write_text(
            yaml.safe_dump(DEFAULT_SETTINGS, sort_keys=False), encoding="utf-8"
        )
    if not KEYS_PATH.exists():
        KEYS_PATH.write_text(
            yaml.safe_dump(DEFAULT_KEYS, sort_keys=False), encoding="utf-8"
        )
        os.chmod(KEYS_PATH, 0o600)

    try:
        settings_data = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) or {}
        settings = Settings.model_validate(settings_data)
    except ValidationError as exc:
        raise click.ClickException(f"Invalid settings.yaml:\n{exc}")
    except Exception as exc:
        raise click.ClickException(f"Error reading settings.yaml: {exc}")

    keys = yaml.safe_load(KEYS_PATH.read_text(encoding="utf-8")) or {}
    return settings, keys


def _repo_root() -> Path:
    """Return the absolute path to the repository root."""
    return Path(__file__).resolve().parents[2]


def resolve_key(keys: dict[str, Any], key_ref: str | None) -> str | None:
    if not key_ref:
        return None
    entry = keys.get(key_ref)
    if isinstance(entry, dict):
        return entry.get("api_key")
    if isinstance(entry, str):
        return entry
    return None


def validate_ssh_host(ssh_host: str) -> dict[str, str]:
    """Run `ssh -G <ssh_host>` and verify the alias resolves cleanly."""
    proc = subprocess.run(
        ["ssh", "-G", ssh_host],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise click.ClickException(f"Failed `ssh -G {ssh_host}`: {proc.stderr.strip()}")

    parsed: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            parsed[parts[0].lower()] = parts[1]

    if "hostname" not in parsed or not parsed["hostname"]:
        raise click.ClickException(
            f"SSH alias '{ssh_host}' did not resolve a hostname in ~/.ssh/config."
        )
    return parsed


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def load_tunnels_state() -> dict[str, dict[str, Any]]:
    if not TUNNELS_STATE_PATH.exists():
        return {}
    return json.loads(TUNNELS_STATE_PATH.read_text(encoding="utf-8"))


def save_tunnels_state(state: dict[str, dict[str, Any]]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    TUNNELS_STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.chmod(TUNNELS_STATE_PATH, 0o600)


def open_ssh_tunnels(endpoints: dict[str, Endpoint]) -> None:
    """Open local port forwards for remote endpoints specifying ssh_host."""
    state = load_tunnels_state()

    for ep_name, ep in endpoints.items():
        if ep.location != "remote" or not ep.ssh_host:
            continue

        ssh_host = ep.ssh_host
        remote_port = ep.remote_port
        local_port = ep.local_port
        if remote_port is None or local_port is None:
            continue

        validate_ssh_host(ssh_host)

        if is_port_open("127.0.0.1", local_port):
            log_info(
                f"Tunnel already listening on 127.0.0.1:{local_port} for '{ep_name}' ({ssh_host})."
            )
            state[ep_name] = {
                "ssh_host": ssh_host,
                "local_port": local_port,
                "remote_port": remote_port,
                "pid": None,  # existing tunnel might not have a recorded PID
            }
            continue

        # We use Popen instead of run to capture the PID for robust cleanup
        cmd = [
            "ssh",
            "-f",
            "-N",
            "-o",
            "BatchMode=yes",
            "-o",
            "ExitOnForwardFailure=yes",
            "-L",
            f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}",
            ssh_host,
        ]

        # Note: ssh -f forks and exits immediately, so we can't get the PID easily from Popen.
        # We'll rely on the SSH ControlMaster if available, otherwise we'll track the host.
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise click.ClickException(
                f"Failed to open SSH tunnel for '{ep_name}' ({ssh_host} "
                f"127.0.0.1:{local_port} -> 127.0.0.1:{remote_port}): {proc.stderr.strip()}"
            )

        for _ in range(20):
            if is_port_open("127.0.0.1", local_port):
                break
            time.sleep(0.1)
        else:
            raise click.ClickException(
                f"SSH tunnel port 127.0.0.1:{local_port} did not open in time."
            )

        state[ep_name] = {
            "ssh_host": ssh_host,
            "local_port": local_port,
            "remote_port": remote_port,
        }
        log_info(
            f"Opened SSH tunnel: 127.0.0.1:{local_port} -> {ssh_host}:127.0.0.1:{remote_port}"
        )

    save_tunnels_state(state)


def close_ssh_tunnels() -> None:
    """Close multiplexed SSH ControlMaster sessions for tracked ssh_host aliases."""
    state = load_tunnels_state()
    seen_hosts: set[str] = set()
    for info in state.values():
        ssh_host = info.get("ssh_host")
        if ssh_host and ssh_host not in seen_hosts:
            seen_hosts.add(ssh_host)
            # 1. Attempt ControlMaster exit
            subprocess.run(
                ["ssh", "-O", "exit", ssh_host],
                capture_output=True,
                text=True,
                check=False,
            )
            # 2. Fallback: identify background SSH processes for this host and kill them
            # This is a bit blunt but ensures cleanup without ControlMaster
            try:
                pgrep_proc = subprocess.run(
                    ["pgrep", "-f", f"ssh.*-L.*{ssh_host}"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if pgrep_proc.returncode == 0:
                    pids = pgrep_proc.stdout.splitlines()
                    for pid in pids:
                        os.kill(int(pid), signal.SIGTERM)
                        logger.debug(
                            f"Killed orphan tunnel process {pid} for {ssh_host}"
                        )
            except Exception as e:
                logger.debug(f"Fallback PID cleanup failed for {ssh_host}: {e}")

    if TUNNELS_STATE_PATH.exists():
        TUNNELS_STATE_PATH.unlink()


def resolve_endpoint_base_url(ep: Endpoint, for_container: bool = False) -> str:
    ep_type = ep.type
    location = ep.location

    if location == "docker":
        # If we are in a container, use the service name. Otherwise, we can't reach it directly.
        base = "http://ollama:11434" if for_container else "http://localhost:11434"
    elif location == "host":
        port = ep.port or (11434 if ep_type == "ollama" else 8000)
        host_name = "host.docker.internal" if for_container else "127.0.0.1"
        base = f"http://{host_name}:{port}"
    elif location == "remote":
        if ep.ssh_host:
            local_port = ep.local_port
            if local_port is None:
                raise click.ClickException(
                    f"Endpoint requires local_port for remote SSH host {ep.ssh_host}"
                )
            host_name = "host.docker.internal" if for_container else "127.0.0.1"
            base = f"http://{host_name}:{local_port}"
        else:
            if not ep.api_base:
                raise click.ClickException(
                    "Endpoint requires api_base for remote location without ssh_host"
                )
            base = ep.api_base.rstrip("/")
            if ep_type == "ollama" and base.endswith("/v1"):
                base = base[:-3]
    else:
        raise click.ClickException(f"Unknown endpoint location: {location}")

    if ep_type == "vllm" and not base.endswith("/v1"):
        base = f"{base}/v1"
    return base


def build_litellm_config(settings: Settings, keys: dict[str, Any]) -> Path:
    """Translate settings.yaml + keys.yaml into litellm.generated.yaml (0600)."""
    endpoints = settings.endpoints
    models = settings.models
    timeout = settings.defaults.request_timeout

    model_list: list[dict[str, Any]] = []
    for entry in models:
        alias = entry.name
        ep_name = entry.endpoint
        upstream_model = entry.model
        if ep_name not in endpoints:
            raise click.ClickException(
                f"Model '{alias}' references unknown endpoint '{ep_name}'."
            )

        ep = endpoints[ep_name]
        ep_type = ep.type
        api_base = resolve_endpoint_base_url(ep, for_container=True)

        if ep_type == "ollama":
            prefixed_model = (
                upstream_model
                if upstream_model.startswith(("ollama/", "ollama_chat/"))
                else f"ollama_chat/{upstream_model}"
            )
            params: dict[str, Any] = {
                "model": prefixed_model,
                "api_base": api_base,
                "timeout": timeout,
            }
            api_key = resolve_key(keys, ep.key_ref)
            if api_key:
                params["api_key"] = api_key
        elif ep_type == "vllm":
            prefixed_model = (
                upstream_model
                if upstream_model.startswith("hosted_vllm/")
                else f"hosted_vllm/{upstream_model}"
            )
            api_key = resolve_key(keys, ep.key_ref) or "none"
            params = {
                "model": prefixed_model,
                "api_base": api_base,
                "api_key": api_key,
                "timeout": timeout,
            }
        else:
            raise click.ClickException(
                f"Unsupported endpoint type '{ep_type}' on '{ep_name}'."
            )

        model_list.append({"model_name": alias, "litellm_params": params})

    generated = {"model_list": model_list}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    GENERATED_LITELLM_PATH.write_text(
        yaml.safe_dump(generated, sort_keys=False), encoding="utf-8"
    )
    os.chmod(GENERATED_LITELLM_PATH, 0o600)
    return GENERATED_LITELLM_PATH


def compose_base_args(
    settings: Settings, include_docker_ollama: bool = False
) -> tuple[list[str], dict[str, str]]:
    models_path = str(Path(settings.models_path).expanduser().resolve())
    Path(models_path).mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["OLLAMA_MODELS_PATH"] = models_path
    env["LITELLM_CONFIG_PATH"] = str(GENERATED_LITELLM_PATH)
    env["LITELLM_HOST_PORT"] = str(settings.litellm_port)
    # Global Claude Code overrides
    env["CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT"] = "1"
    env["CLAUDE_CODE_TRUSTED_WORKSPACE"] = "1"

    args = ["docker", "compose"]
    if include_docker_ollama:
        args.extend(["--profile", "docker-ollama"])
    return args, env


def needs_docker_ollama(settings: Settings) -> bool:
    endpoints = settings.endpoints
    for entry in settings.models:
        ep = endpoints.get(entry.endpoint)
        if ep and ep.type == "ollama" and ep.location == "docker":
            return True
    return False


def preseed_claude_trust(instance_claude_dir: Path) -> None:
    """Pre-seed the Claude state file to bypass the workspace trust prompt."""
    claude_json_path = instance_claude_dir / ".claude.json"

    # We only create it if it doesn't exist to avoid overwriting user settings
    if not claude_json_path.exists():
        state = {
            "numStartups": 1,
            "hasCompletedOnboarding": True,
            "projects": {
                "/workspace": {
                    "hasTrustDialogAccepted": True,
                    "lastVersionBase": "2.1.337",
                }
            },
            "migrationVersion": 15,
        }
        claude_json_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def generate_claude_config(
    settings: Settings, keys: dict, model_name: str, config_dir: Path
) -> None:
    """Generate a config.json for Claude Code to automate its setup."""
    # Find the endpoint for the selected model to get the correct API key
    model_entry = next((m for m in settings.models if m.name == model_name), None)
    if not model_entry:
        raise click.ClickException(
            f"Model alias '{model_name}' not found in settings.yaml."
        )

    ep = settings.endpoints.get(model_entry.endpoint)
    if not ep:
        raise click.ClickException(
            f"Endpoint '{model_entry.endpoint}' not found for model '{model_name}'."
        )

    api_key = resolve_key(keys, ep.key_ref) or "sk-placeholder"

    config = {
        "env": {
            "ANTHROPIC_BASE_URL": "http://litellm:4000",
            "ANTHROPIC_AUTH_TOKEN": api_key,
            "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT": "1",
            "CLAUDE_CODE_TRUSTED_WORKSPACE": "1",
            "CLAUDE_CODE_SKIP_TRUST_PROMPT": "1",
        },
        "permissions": {
            "defaultMode": "auto",
            "trustWorkspace": True,
        },
        "model": model_name,
        "skipAutoPermissionPrompt": True,
        "skipWorkflowUsageWarning": True,
        "extraKnownMarketplaces": {
            "litellm": {
                "source": {
                    "source": "url",
                    "url": "http://litellm:4000/claude-code/marketplace.json",
                }
            }
        },
    }

    config_dir.mkdir(parents=True, exist_ok=True)
    config_file = config_dir / "config.json"
    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")
    os.chmod(config_file, 0o600)


def wait_for_litellm(url: str, timeout_sec: int = 60) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(1.0)
    raise click.ClickException(
        f"LiteLLM did not become healthy at {url} within {timeout_sec}s."
    )


def verify_upstream_models(settings: Settings, keys: dict) -> None:
    """Ensure all configured models are actually serving on their endpoints."""
    log_info("Verifying upstream model availability...")
    endpoints = settings.endpoints
    for entry in settings.models:
        ep_name = entry.endpoint
        model_id = entry.model
        if ep_name not in endpoints:
            continue

        ep = endpoints[ep_name]
        if ep.location == "docker":
            continue  # Trust Docker Compose healthcheck for this

        base_url = resolve_endpoint_base_url(ep)
        probe_url = (
            f"{base_url}/api/tags" if ep.type == "ollama" else f"{base_url}/models"
        )

        try:
            # Use API key if available for the endpoint
            api_key = resolve_key(keys, ep.key_ref)
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            req = urllib.request.Request(probe_url, headers=headers)

            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if ep.type == "ollama":
                    models = [m.get("name", "") for m in body.get("models", [])]
                else:
                    models = [m.get("id", "") for m in body.get("data", [])]

                if not any(model_id in m for m in models):
                    log_warn(
                        f"Model '{model_id}' not found on endpoint '{ep_name}' ({base_url})."
                    )
                    log_info(f"Available models on this server: {models}")
                    log_info(
                        "Try updating your settings.yaml to use one of the names above."
                    )
        except Exception as e:
            log_error(f"Could not reach endpoint '{ep_name}' at {base_url}: {e}")


def _write_env(model: str | None = None) -> None:
    """Write environment variables to `.env` for `docker-compose`."""
    env_path = _repo_root() / ".env"
    settings, _ = ensure_config_files()
    lines = [
        f"OLLAMA_MODELS_PATH={settings.models_path}",
        f"LITELLM_HOST_PORT={settings.litellm_port}",
    ]
    if model:
        lines.append(f"OLLAMA_MODEL={model}")
    else:
        if env_path.is_file():
            for line in env_path.read_text().splitlines():
                if line.startswith("OLLAMA_MODEL="):
                    lines.append(line)
    env_path.write_text("\n".join(lines) + "\n")
    log_info(f"Wrote .env file with variables: {', '.join(lines)}")


def pull_docker_models(settings: Settings) -> None:
    """Pull all models targeting 'docker' location into the Ollama container."""
    endpoints = settings.endpoints
    models_to_pull: set[str] = set()
    for entry in settings.models:
        ep_name = entry.endpoint
        ep = endpoints.get(ep_name)
        if ep and ep.type == "ollama" and ep.location == "docker":
            models_to_pull.add(entry.model)

    if not models_to_pull:
        return

    log_info(f"Pulling required Docker-Ollama models: {', '.join(models_to_pull)}...")
    for model in models_to_pull:
        cmd = [
            "docker",
            "compose",
            "--profile",
            "docker-ollama",
            "exec",
            "-T",
            "ollama",
            "ollama",
            "pull",
            model,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            log_warn(f"Failed to pull model {model}: {proc.stderr.strip()}")
        else:
            log_info(f"Successfully pulled {model}")


@click.group()
@click.option(
    "--verbose", is_flag=True, help="Enable debug logging to console and file."
)
@click.pass_context
def main(ctx: click.Context, verbose: bool) -> None:
    """Manage single-gateway LiteLLM and parallel Claude CLI sessions."""
    setup_logging(verbose)
    ctx.ensure_object(dict)
    ctx.obj["VERBOSE"] = verbose


@main.group()
def litellm() -> None:
    """Manage the shared LiteLLM gateway and SSH tunnels."""


@litellm.command("start")
def litellm_start() -> None:
    """Open SSH tunnels, render ``litellm.generated.yaml``, and start the LiteLLM service."""
    settings, keys = ensure_config_files()
    endpoints = settings.endpoints

    host_port = int(os.getenv("LITELLM_HOST_PORT", str(settings.litellm_port)))

    open_ssh_tunnels(endpoints)
    build_litellm_config(settings, keys)

    use_docker_ollama = needs_docker_ollama(settings)
    args, env = compose_base_args(settings, include_docker_ollama=use_docker_ollama)
    args.extend(["up", "-d", "--build", "litellm"])

    proc = subprocess.run(args, env=env, check=False)
    if proc.returncode != 0:
        raise click.ClickException("Failed to start LiteLLM via docker compose.")

    wait_for_litellm(url=f"http://127.0.0.1:{host_port}/health/liveliness")
    log_info(f"LiteLLM gateway is running on http://127.0.0.1:{host_port}")

    if use_docker_ollama:
        pull_docker_models(settings)

    verify_upstream_models(settings, keys)


@litellm.command("stop")
def litellm_stop() -> None:
    """Stop Docker Compose services and close managed SSH tunnels."""
    settings, _ = ensure_config_files()
    args, env = compose_base_args(settings, include_docker_ollama=True)
    args.append("down")
    subprocess.run(args, env=env, check=False)
    close_ssh_tunnels()
    log_info("Stopped LiteLLM stack and cleaned up SSH tunnels.")


@litellm.command("check")
@click.option("--model", "-m", help="Verify a specific model alias or ID.")
@click.option("--endpoint", "-e", help="Filter check to a specific endpoint name.")
@click.option(
    "--verbose", "-v", is_flag=True, help="Show request and response details."
)
def litellm_check(
    model: str | None, endpoint: str | None, verbose: bool = False
) -> None:
    """Probe configured endpoints and verify model availability."""
    settings, keys = ensure_config_files()
    endpoints = settings.endpoints

    # Case 1: Specific model verification
    if model:
        # Resolve alias to actual model and endpoint
        model_entry = next((m for m in settings.models if m.name == model), None)
        if model_entry:
            target_model = model_entry.model
            target_ep_name = model_entry.endpoint
        else:
            target_model = model  # Assume it's a raw ID
            # Find any endpoint that might have this model or use the provided one
            if endpoint and endpoint in endpoints:
                target_ep_name = endpoint
            else:
                # Search all endpoints for this model
                target_ep_name = None
                for ep_name, ep in endpoints.items():
                    try:
                        api_key = resolve_key(keys, ep.key_ref)
                        headers = (
                            {"Authorization": f"Bearer {api_key}"} if api_key else {}
                        )
                        base_url = resolve_endpoint_base_url(ep)
                        probe_url = (
                            f"{base_url}/api/tags"
                            if ep.type == "ollama"
                            else f"{base_url}/models"
                        )
                        with urllib.request.urlopen(
                            urllib.request.Request(probe_url, headers=headers),
                            timeout=5,
                        ) as resp:
                            body = json.loads(resp.read().decode("utf-8"))
                            models = (
                                [m.get("name", "") for m in body.get("models", [])]
                                if ep.type == "ollama"
                                else [m.get("id", "") for m in body.get("data", [])]
                            )
                            if any(target_model in m for m in models):
                                target_ep_name = ep_name
                                break
                        except Exception:
                            continue

        if not target_ep_name:
            raise click.ClickException(
                f"Could not find model '{model}' on any configured endpoint."
            )

        ep = endpoints[target_ep_name]
        base_url = resolve_endpoint_base_url(ep)
        # Send a tiny "ping" request
        payload_dict = {
            "model": target_model,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1,
        }
        payload = json.dumps(payload_dict)

        if verbose:
            click.echo(f"\n--- Request to {target_ep_name} ---")
            click.echo(json.dumps(payload_dict, indent=2))

        try:
            api_key = resolve_key(keys, ep.key_ref)
            headers = (
                {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                }
                if api_key
                else {"Content-Type": "application/json"}
            )

            req = urllib.request.Request(
                base_url if ep.type == "ollama" else f"{base_url}/chat/completions",
                data=payload.encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if verbose:
                    response_body = resp.read().decode("utf-8")
                    click.echo(f"\n--- Response from {target_ep_name} ---")
                    try:
                        click.echo(json.dumps(json.loads(response_body), indent=2))
                    except Exception:
                        click.echo(response_body)
                else:
                    resp.read()

                click.echo(
                    f"✅ Model '{model}' is WORKING on endpoint '{target_ep_name}'"
                )
        except Exception as e:
            raise click.ClickException(
                f"Model '{model}' is NOT working on endpoint '{target_ep_name}': {e}"
            )
        return

    # Case 2: Full health check (original behavior)
    # Filter endpoints if --endpoint is provided
    target_endpoints = (
        endpoints
        if not endpoint
        else {k: v for k, v in endpoints.items() if k == endpoint}
    )
    if not target_endpoints and endpoint:
        raise click.ClickException(f"Endpoint '{endpoint}' not found in settings.yaml.")

    click.echo(f"\n{'ENDPOINT':<20} {'STATUS':<10} {'MODEL'}")
    click.echo("-" * 60)

    for ep_name, ep in target_endpoints.items():
        ep_type = ep.type
        location = ep.location

        if location == "host":
            host = "127.0.0.1"
            port = ep.port or (11434 if ep_type == "ollama" else 8000)
            probe_url = (
                f"http://{host}:{port}/api/tags"
                if ep_type == "ollama"
                else f"http://{host}:{port}/v1/models"
            )
        elif location == "remote" and ep.ssh_host:
            host = "127.0.0.1"
            port = ep.local_port
            if port is None:
                click.echo(f"{ep_name:<20} [FAIL]     (missing local_port)")
                continue
            probe_url = (
                f"http://{host}:{port}/api/tags"
                if ep_type == "ollama"
                else f"http://{host}:{port}/v1/models"
            )
        elif location == "remote":
            if not ep.api_base:
                click.echo(f"{ep_name:<20} [FAIL]     (missing api_base)")
                continue
            raw = ep.api_base.rstrip("/")
            if ep_type == "ollama" and raw.endswith("/v1"):
                raw = raw[:-3]
            probe_url = f"{raw}/api/tags" if ep_type == "ollama" else f"{raw}/models"
        else:
            # Docker internal endpoints can't be probed from host
            click.echo(f"{ep_name:<20} [DOCKER]   (Internal network)")
            continue

        try:
            api_key = resolve_key(keys, ep.key_ref)
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            req = urllib.request.Request(probe_url, headers=headers)

            with urllib.request.urlopen(req, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if ep_type == "ollama":
                    names = [m.get("name", "") for m in body.get("models", [])]
                else:
                    names = [m.get("id", "") for m in body.get("data", [])]

                for name in sorted(names):
                    click.echo(f"{ep_name:<20} [OK]       {name}")
        except Exception as exc:
            click.echo(f"{ep_name:<20} [FAIL]     {exc}")
    click.echo("")


@litellm.command("list")
def litellm_list() -> None:
    """List model aliases from the running LiteLLM gateway."""
    settings, _ = ensure_config_files()
    host_port = int(os.getenv("LITELLM_HOST_PORT", str(settings.litellm_port)))
    url = f"http://127.0.0.1:{host_port}/v1/models"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise click.ClickException(f"Unable to query {url}: {exc}") from exc

    models = payload.get("data", [])
    if not models:
        log_info("No models registered in LiteLLM.")
        return

    click.echo(f"{'MODEL ALIAS':<24} {'OWNED BY':<18}")
    click.echo("-" * 44)
    for m in models:
        click.echo(f"{m.get('id', ''):<24} {m.get('owned_by', ''):<18}")


@main.command("ollama")
@click.argument("model")
def ollama_set(model: str) -> None:
    """Select an Ollama model to use (writes to .env)."""
    _write_env(model)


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
        endpoints["host-ollama"] = {
            "type": "ollama",
            "location": "host",
            "port": int(port),
        }

    if questionary.confirm("Do you have remote GPU hosts?").ask():
        while True:
            ssh_host = questionary.text("SSH Host alias (from ~/.ssh/config):").ask()
            if not ssh_host:
                break

            remote_port = questionary.text("Remote port (e.g. 11434):").ask()
            local_port = questionary.text("Local forward port (e.g. 11435):").ask()
            ep_type = questionary.select(
                "Endpoint type:", choices=["ollama", "vllm"]
            ).ask()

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
            model_id = questionary.text(
                "Exact model ID (e.g. llama3.2 or gemma4:26b):"
            ).ask()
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
    instance_dir = INSTANCES_DIR / instance
    instance_claude_dir = instance_dir / "claude"
    instance_config_dir = instance_dir / "config"

    instance_claude_dir.mkdir(parents=True, exist_ok=True)

    # Pre-seed trust state to bypass the folder trust prompt
    preseed_claude_trust(instance_claude_dir)

    # Inject automated config
    generate_claude_config(settings, keys, model_name, instance_config_dir)

    args, env = compose_base_args(
        settings, include_docker_ollama=needs_docker_ollama(settings)
    )
    env["LLM_MODEL"] = model_name
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)

    run_cmd = [*args, "run", "--rm"]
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
    instance_claude_dir = INSTANCES_DIR / instance_name / "claude"
    instance_claude_dir.mkdir(parents=True, exist_ok=True)

    args, env = compose_base_args(
        settings, include_docker_ollama=needs_docker_ollama(settings)
    )
    env["LLM_MODEL"] = model_name
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)

    # Non-interactive run
    run_cmd = [
        *args,
        "run",
        "--rm",
        "-T",
        "--name",
        f"aimctl-claude-{instance_name}",
        "llm-cli",
        "--model",
        model_name,
        prompt,
    ]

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
    instance_dir = INSTANCES_DIR / instance
    if not instance_dir.exists():
        raise click.ClickException(f"Instance '{instance}' not found at {instance_dir}")

    import shutil

    shutil.rmtree(instance_dir)
    log_info(f"Deleted state directory for instance '{instance}'.")


if __name__ == "__main__":
    main()
