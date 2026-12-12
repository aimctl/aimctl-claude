"""Shared utilities and constants for the aimctl CLI.

This module contains configuration constants, helper functions, and utilities
that are used by the various Click command groups (`litellm`, `opencode`,
`claude`, etc.). It is deliberately independent of any specific command group
to avoid circular import problems.
"""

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
import ssl
# ``certifi`` provides a curated collection of root certificates that works across platforms.
# It is optional – if it is not installed we simply fall back to the default SSL context.
try:
    import certifi  # type: ignore
except ImportError:  # pragma: no cover
    certifi = None
from pathlib import Path
from typing import Any

import click
import yaml
from pydantic import ValidationError

from .models import Endpoint, Settings

# ---------------------------------------------------------------------------
# Configuration constants – these are used throughout the CLI implementation.
# ---------------------------------------------------------------------------
CONFIG_DIR = Path.home() / ".config" / "aimctl"
SETTINGS_PATH = CONFIG_DIR / "settings.yaml"
KEYS_PATH = CONFIG_DIR / "keys.yaml"
GENERATED_LITELLM_PATH = CONFIG_DIR / "litellm.generated.yaml"
TUNNELS_STATE_PATH = CONFIG_DIR / "tunnels.json"
LOG_FILE = CONFIG_DIR / "logs" / "aimctl.log"

DEFAULT_SETTINGS = {
    "models_path": "~/.cache/aimctl/ollama_models",
    "litellm_port": 4040,
    "endpoints": {
        "host-ollama": {"type": "ollama", "location": "host", "port": 11434},
        "host-vllm": {"type": "vllm", "location": "host", "port": 8000},
    },
    "models": [
        {"name": "host-gemma", "endpoint": "host-ollama", "model": "gemma4:26b"},
        {"name": "local-vllm", "endpoint": "host-vllm", "model": "Qwen/Qwen2.5-Coder-32B-Instruct"},
    ],
    "defaults": {"temperature": 0.7, "max_tokens": 4096, "request_timeout": 300},
}

DEFAULT_KEYS: dict[str, Any] = {}

# ---------------------------------------------------------------------------
# Logging utilities – thin wrappers around a module‑level logger that also echo
# messages to the console using Click for a consistent CLI experience.
# ---------------------------------------------------------------------------
logger = logging.getLogger("aimctl")


def setup_logging(verbose: bool) -> None:
    """Configure structured logging to a file and to stdout.

    The logging format now includes the source ``filename`` and ``lineno`` where
    the logging call originated. This aids debugging by pinpointing the exact
    location (file and line number) of each log statement, especially when the
    ``aimctl litellm start`` command hangs and we need to trace the execution
    flow.

    Args:
        verbose: If ``True`` set log level to ``DEBUG``; otherwise ``INFO``.
    """
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    level = logging.DEBUG if verbose else logging.INFO
    # %(filename)s and %(lineno)d add the file name and line number of the log
    # call. ``%(asctime)s`` provides a timestamp, ``%(levelname)s`` the log level,
    # and ``%(name)s`` the logger name (``aimctl``). This format is used both for
    # the file handler and the console handler.
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s %(filename)s:%(lineno)d: %(message)s",
        handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)],
    )
    # Silence noisy third‑party libraries.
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
    """Create default ``settings.yaml`` and ``keys.yaml`` (0600) if missing.

    Returns a tuple of the validated ``Settings`` model and a dictionary of
    merged key values.
    """
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not SETTINGS_PATH.exists():
        SETTINGS_PATH.write_text(
            yaml.safe_dump(DEFAULT_SETTINGS, sort_keys=False), encoding="utf-8"
        )
    if not KEYS_PATH.exists():
        KEYS_PATH.write_text(yaml.safe_dump(DEFAULT_KEYS, sort_keys=False), encoding="utf-8")
        os.chmod(KEYS_PATH, 0o600)

    # Load and merge settings – support additional ``settings/**/*.yaml`` files.
    try:
        settings_data = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) or {}
        extra_settings_dir = CONFIG_DIR / "settings"
        if extra_settings_dir.exists():
            for path in extra_settings_dir.rglob("*.yaml"):
                try:
                    extra_data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                    if "endpoints" in extra_data:
                        settings_data.setdefault("endpoints", {}).update(extra_data["endpoints"])
                    if "models" in extra_data:
                        models_map = {m["name"]: m for m in settings_data.setdefault("models", [])}
                        for m in extra_data["models"]:
                            models_map[m["name"]] = m
                        settings_data["models"] = list(models_map.values())
                except Exception as e:
                    log_warn(f"Could not load extra settings from {path}: {e}")
        settings = Settings.model_validate(settings_data)
    except ValidationError as exc:
        raise click.ClickException(f"Invalid settings configuration:\n{exc}")
    except Exception as exc:
        raise click.ClickException(f"Error reading settings: {exc}")

    # Load keys – try YAML first, then fallback to simple KEY=VALUE env format.
    keys: dict[str, Any] = {}
    if KEYS_PATH.exists():
        content = KEYS_PATH.read_text(encoding="utf-8")
        try:
            parsed = yaml.safe_load(content)
            if isinstance(parsed, dict):
                keys = parsed
            else:
                keys = load_env_file(KEYS_PATH)
        except Exception:
            keys = load_env_file(KEYS_PATH)

    # Merge in keys from ``~/.config/aimctl/env``.
    env_keys = load_env_file(CONFIG_DIR / "env")
    for k, v in env_keys.items():
        normalized = k.lower().replace("_", "-")
        keys[normalized] = v
        keys[k] = v

    # Normalise all keys for ``key_ref`` handling.
    final_keys: dict[str, Any] = {}
    for k, v in keys.items():
        normalized = k.lower().replace("_", "-")
        final_keys[normalized] = v
        final_keys[k] = v

    return settings, final_keys


def _repo_root() -> Path:
    """Return the absolute path to the repository root (two levels up)."""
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
    """Run ``ssh -G <ssh_host>`` and verify the alias resolves to a hostname."""
    proc = subprocess.run(["ssh", "-G", ssh_host], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise click.ClickException(f"Failed `ssh -G {ssh_host}`: {proc.stderr.strip()}")
    parsed: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            parsed[parts[0].lower()] = parts[1]
    if "hostname" not in parsed or not parsed["hostname"]:
        raise click.ClickException(f"SSH alias '{ssh_host}' did not resolve a hostname in ~/.ssh/config.")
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
    """Open local port forwards for remote endpoints that define ``ssh_host``."""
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
            log_info(f"Tunnel already listening on 127.0.0.1:{local_port} for '{ep_name}' ({ssh_host}).")
            state[ep_name] = {"ssh_host": ssh_host, "local_port": local_port, "remote_port": remote_port, "pid": None}
            continue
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
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise click.ClickException(
                f"Failed to open SSH tunnel for '{ep_name}' ({ssh_host} 127.0.0.1:{local_port} -> 127.0.0.1:{remote_port}): {proc.stderr.strip()}"
            )
        for _ in range(20):
            if is_port_open("127.0.0.1", local_port):
                break
            time.sleep(0.1)
        else:
            raise click.ClickException(f"SSH tunnel port 127.0.0.1:{local_port} did not open in time.")
        state[ep_name] = {"ssh_host": ssh_host, "local_port": local_port, "remote_port": remote_port}
        log_info(f"Opened SSH tunnel: 127.0.0.1:{local_port} -> {ssh_host}:127.0.0.1:{remote_port}")
    save_tunnels_state(state)


def close_ssh_tunnels() -> None:
    """Close multiplexed SSH ``ControlMaster`` sessions for tracked SSH hosts."""
    state = load_tunnels_state()
    seen_hosts: set[str] = set()
    for info in state.values():
        ssh_host = info.get("ssh_host")
        if ssh_host and ssh_host not in seen_hosts:
            seen_hosts.add(ssh_host)
            # Attempt graceful ControlMaster exit.
            subprocess.run(["ssh", "-O", "exit", ssh_host], capture_output=True, text=True, check=False)
            # Fallback: kill any lingering SSH processes.
            try:
                pgrep_proc = subprocess.run(
                    ["pgrep", "-f", f"ssh.*-L.*{ssh_host}"], capture_output=True, text=True, check=False
                )
                if pgrep_proc.returncode == 0:
                    for pid in pgrep_proc.stdout.splitlines():
                        os.kill(int(pid), signal.SIGTERM)
                        logger.debug(f"Killed orphan tunnel process {pid} for {ssh_host}")
            except Exception as e:
                logger.debug(f"Fallback PID cleanup failed for {ssh_host}: {e}")
    if TUNNELS_STATE_PATH.exists():
        TUNNELS_STATE_PATH.unlink()


def resolve_endpoint_base_url(ep: Endpoint, for_container: bool = False) -> str:
    ep_type = ep.type
    location = ep.location
    if location == "docker":
        base = "http://ollama:11434" if for_container else "http://localhost:11434"
    elif location == "host":
        # For host endpoints we always return the Docker internal hostname.
        port = ep.port or (11434 if ep_type == "ollama" else 8000)
        host_name = "host.docker.internal"
        base = f"http://{host_name}:{port}"
    elif location == "remote":
        # Remote endpoints may be accessed via an SSH tunnel or a direct API base URL.
        if ep.ssh_host:
            local_port = ep.local_port
            if local_port is None:
                raise click.ClickException(
                    f"Endpoint requires local_port for remote SSH host {ep.ssh_host}"
                )
            host_name = "host.docker.internal"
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
    """Generate ``litellm.generated.yaml`` from ``settings`` and ``keys``.

    The file is written with mode ``0600`` to protect any master keys.
    """
    endpoints = settings.endpoints
    models = settings.models
    timeout = settings.defaults.request_timeout
    model_map: dict[str, dict[str, Any]] = {}
    for entry in models:
        alias = entry.name
        ep_name = entry.endpoint
        upstream_model = entry.model
        if ep_name not in endpoints:
            raise click.ClickException(f"Model '{alias}' references unknown endpoint '{ep_name}'.")
        ep = endpoints[ep_name]
        ep_type = ep.type
        api_base = resolve_endpoint_base_url(ep, for_container=True)
        if ep_type == "ollama":
            prefixed_model = (
                upstream_model
                if upstream_model.startswith(("ollama/", "ollama_chat/"))
                else f"ollama_chat/{upstream_model}"
            )
            params: dict[str, Any] = {"model": prefixed_model, "api_base": api_base, "timeout": timeout}
            api_key = resolve_key(keys, ep.key_ref)
            if api_key:
                params["api_key"] = api_key
        elif ep_type == "vllm":
            prefixed_model = upstream_model if upstream_model.startswith("openai/") else f"openai/{upstream_model}"
            api_key = resolve_key(keys, ep.key_ref) or "none"
            params = {"model": prefixed_model, "api_base": api_base, "api_key": api_key, "timeout": timeout}
        else:
            raise click.ClickException(f"Unsupported endpoint type '{ep_type}' on '{ep_name}'.")
        model_map[f"openai/{alias}"] = params
    model_list = [{"model_name": k, "litellm_params": v} for k, v in model_map.items()]
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"
    generated = {
        "model_list": model_list,
        "general_settings": {"master_key": master_key, "disable_env_credential_login": False},
        # Additional Litellm settings can be added here. The following flag enables
        # the use‑of the chat‑completion endpoint URL for Anthropic messages, which is
        # required by some Anthropic‑based models when they are served through the LiteLLM
        # gateway. Existing settings are preserved.
        "litellm_settings": {
            "drop_params": True,
            "cache": False,
            "use_chat_completions_url_for_anthropic_messages": True,
        },
    }
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    GENERATED_LITELLM_PATH.write_text(yaml.safe_dump(generated, sort_keys=False), encoding="utf-8")
    os.chmod(GENERATED_LITELLM_PATH, 0o600)
    return GENERATED_LITELLM_PATH


def compose_base_args(
    settings: Settings,
    include_docker_ollama: bool = False,
    compose_file: Path | str | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Return the base ``docker compose`` command line and environment.

    Parameters
    ----------
    settings: Settings
        The parsed ``settings.yaml`` configuration.
    include_docker_ollama: bool
        Whether to include the ``docker-ollama`` profile (required when any model
        endpoint uses a Docker‑based Ollama instance).
    compose_file: Path | str | None, optional
        Path to a ``docker-compose.yml`` file. If omitted the function attempts to
        locate the file in the repository root (two levels up from this module).
        When the CLI is installed via ``pipx`` the repository root does not exist,
        so the function falls back to the current working directory. If the file
        cannot be found a warning is logged and ``docker compose`` will rely on its
        default search behaviour (which may still fail, but the user receives a
        clearer error message).
    """
    models_path = str(Path(settings.models_path).expanduser().resolve())
    Path(models_path).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["OLLAMA_MODELS_PATH"] = models_path
    # Path to the generated LiteLLM configuration file that Docker Compose will
    # mount into the container. This must be present for the ``litellm`` service
    # to start.
    env["LITELLM_CONFIG_PATH"] = str(GENERATED_LITELLM_PATH)
    # Inform the LiteLLM container which host port it should listen on.
    env["LITELLM_HOST_PORT"] = str(settings.litellm_port)
    args = ["docker", "compose"]

    # Resolve the compose file location. ``_repo_root`` points to the source
    # repository when running from a checkout, but it may not exist for a pipx
    # installation. Users can also supply a path via the ``--compose-file`` CLI
    # option or the ``AIMCTL_COMPOSE_FILE`` environment variable.
    if compose_file is None:
        # Environment variable override takes precedence.
        compose_file = os.getenv("AIMCTL_COMPOSE_FILE")

    compose_path: Path | None = None

    if compose_file is not None:
        # Explicit path – use it verbatim.
        compose_path = Path(compose_file)
    else:
        # New strategy – prefer the compose file that ships with Aimctl.  The order
        # is now:
        #   1️⃣ Repository root (``_repo_root() / "docker-compose.yml"``) – the
        #       canonical file for a source checkout.
        #   2️⃣ Packaged location (``Path(__file__).resolve().parent / "docker-compose.yml"``) – for
        #       pipx or other installed distributions.
        #   3️⃣ Upward search (≤5 levels) – retains compatibility for developers who
        #       keep a copy of the file in a sub‑directory of the repo.
        #   4️⃣ Current directory as a final fallback (rare).

        # 1️⃣ Check repository root (two levels up from this file).
        candidate = _repo_root() / "docker-compose.yml"
        if candidate.is_file():
            compose_path = candidate

        # 2️⃣ If not found, check the packaged location (used by pipx installs).
        if compose_path is None:
            candidate = Path(__file__).resolve().parent / "docker-compose.yml"
            if candidate.is_file():
                compose_path = candidate

        # 3️⃣ If still not found, search upward from the CWD (up to 5 levels).
        if compose_path is None:
            cwd = Path.cwd()
            for _ in range(5):
                candidate = cwd / "docker-compose.yml"
                if candidate.is_file():
                    compose_path = candidate
                    break
                if cwd.parent == cwd:
                    break
                cwd = cwd.parent

        # 4️⃣ Final fallback – current directory.
        if compose_path is None:
            candidate = Path.cwd() / "docker-compose.yml"
            if candidate.is_file():
                compose_path = candidate

    # If we still haven't located a compose file, warn the user. Docker Compose
    # will then rely on its own default discovery mechanism, which typically ends
    # with the ``no configuration file provided`` error you saw.
    if compose_path is None:
        log_warn(
            "docker-compose.yml not found in repository root, current directory, or AIMCTL_COMPOSE_FILE; Docker Compose will use its default file discovery which may fail."
        )
    else:
        # Only add ``-f`` if the file actually exists. This avoids Docker Compose
        # errors like "no configuration file provided: not found".
        args.extend(["-f", str(compose_path)])

    if include_docker_ollama:
        args.extend(["--profile", "docker-ollama"])
    return args, env


def needs_docker_ollama(settings: Settings) -> bool:
    for entry in settings.models:
        ep = settings.endpoints.get(entry.endpoint)
        if ep and ep.type == "ollama" and ep.location == "docker":
            return True
    return False


def preseed_claude_trust(instance_claude_dir: Path) -> None:
    """Create a ``.claude.json`` file pre‑seeded to bypass the trust prompt."""
    claude_json_path = instance_claude_dir / ".claude.json"
    if not claude_json_path.exists():
        state = {
            "numStartups": 1,
            "hasCompletedOnboarding": True,
            "projects": {"/workspace": {"hasTrustDialogAccepted": True, "lastVersionBase": "2.1.337"}},
            "migrationVersion": 15,
        }
        claude_json_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def generate_claude_config(settings: Settings, keys: dict, model_name: str, config_dir: Path) -> None:
    """Generate a ``config.json`` for Claude Code for a specific model."""
    model_entry = next((m for m in settings.models if m.name == model_name), None)
    if not model_entry:
        raise click.ClickException(f"Model alias '{model_name}' not found in settings.yaml.")
    ep = settings.endpoints.get(model_entry.endpoint)
    if not ep:
        raise click.ClickException(f"Endpoint '{model_entry.endpoint}' not found for model '{model_name}'.")
    # Use the LiteLLM master key for gateway authentication, as Claude talks to the proxy, not the provider.
    api_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"
    config = {
        "env": {
            "ANTHROPIC_BASE_URL": "http://litellm:4000",
            "ANTHROPIC_API_KEY": api_key,
            "ANTHROPIC_AUTH_TOKEN": api_key,
            "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT": "1",
            "CLAUDE_CODE_TRUSTED_WORKSPACE": "1",
            "CLAUDE_CODE_SKIP_TRUST_PROMPT": "1",
        },
        "permissions": {"defaultMode": "auto", "trustWorkspace": True},
        "model": model_name,
        "skipAutoPermissionPrompt": True,
        "skipWorkflowUsageWarning": True,
        "extraKnownMarketplaces": {"litellm": {"source": {"source": "url", "url": "http://litellm:4000/claude-code/marketplace.json"}}},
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
        except (urllib.error.URLError, OSError):
            time.sleep(1.0)
    raise click.ClickException(f"LiteLLM did not become healthy at {url} within {timeout_sec}s.")


def verify_upstream_models(settings: Settings, keys: dict) -> None:
    """Verify that all configured remote models are reachable.

    The original implementation probed each model entry individually. This caused
    duplicate error messages when multiple models shared an endpoint (e.g. four
    models pointing at ``host-ollama`` produced four identical "Could not reach"
    lines). It also used ``resolve_endpoint_base_url`` which returns
    ``host.docker.internal`` for host endpoints – correct when running inside a
    container but incorrect when the verification runs on the host machine. The
    function now groups model entries per endpoint, probes each endpoint only
    once, and uses ``127.0.0.1`` for host‑based endpoints when checking from the
    CLI. Errors now surface the actual exception details to aid debugging.
    """

    # Allow users to skip the verification step (useful in CI environments where
    # networking or certificate validation may be problematic).
    if os.getenv("AIMCTL_SKIP_UPSTREAM_VERIFY") == "1":
        log_info("Skipping upstream model verification (AIMCTL_SKIP_UPSTREAM_VERIFY=1)")
        return

    log_info("Verifying upstream model availability...")
    endpoints = settings.endpoints

    # Group model IDs by endpoint name for deduplication.
    models_by_endpoint: dict[str, list[str]] = {}
    for entry in settings.models:
        ep_name = entry.endpoint
        if ep_name not in endpoints:
            # Skip unknown endpoints – they will be reported elsewhere.
            continue
        ep = endpoints[ep_name]
        # Skip Docker-local endpoints – they are handled by Docker compose.
        if ep.location == "docker":
            continue
        models_by_endpoint.setdefault(ep_name, []).append(entry.model)

    for ep_name, model_ids in models_by_endpoint.items():
        ep = endpoints[ep_name]
        # Determine the appropriate base URL for host‑side probing.
        if ep.location == "host":
            # Use localhost when probing from the host machine.
            port = ep.port or (11434 if ep.type == "ollama" else 8000)
            base_url = f"http://127.0.0.1:{port}"
        elif ep.location == "remote" and ep.ssh_host:
            # For SSH‑tunneled remote endpoints we also reach the local forward.
            local_port = ep.local_port
            if local_port is None:
                log_error(f"Endpoint '{ep_name}' missing local_port for SSH tunnel.")
                continue
            base_url = f"http://127.0.0.1:{local_port}"
        else:
            # For other remote endpoints (direct API) we can use the original URL.
            base_url = resolve_endpoint_base_url(ep)

        probe_url = f"{base_url}/api/tags" if ep.type == "ollama" else f"{base_url}/models"
        try:
            api_key = resolve_key(keys, ep.key_ref)
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            req = urllib.request.Request(probe_url, headers=headers)
            # Use a robust SSL context that includes the ``certifi`` bundle when
            # available. This mitigates ``SSL: CERTIFICATE_VERIFY_FAILED`` errors
            # on macOS where the system Python may lack the required root CA.
            _ctx = ssl.create_default_context()
            if certifi is not None:
                _ctx = ssl.create_default_context(cafile=certifi.where())
            with urllib.request.urlopen(req, timeout=5, context=_ctx) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if ep.type == "ollama":
                    available = [m.get("name", "") for m in body.get("models", [])]
                else:
                    available = [m.get("id", "") for m in body.get("data", [])]
                # Check each model ID for this endpoint.
                for model_id in model_ids:
                    if not any(model_id in name for name in available):
                        log_warn(
                            f"Model '{model_id}' not found on endpoint '{ep_name}' ({base_url})."
                        )
                        log_info(f"Available models on this server: {available}")
                        log_info("Try updating your settings.yaml to use one of the names above.")
        except Exception as exc:
            # Surface the real exception for easier debugging.
            log_error(
                f"Could not reach endpoint '{ep_name}' at {base_url}: {type(exc).__name__}: {exc}"
            )


def load_env_file(path: Path) -> dict[str, str]:
    env_vars: dict[str, str] = {}
    if not path.exists():
        return env_vars
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        if "=" in line:
            k, v = line.split("=", 1)
            v = v.strip().strip("'\"")
            env_vars[k.strip()] = v
    return env_vars


def save_env_var(path: Path, key: str, value: str) -> None:
    env_vars = load_env_file(path)
    env_vars[key] = value
    lines = [f"{k}={v}" for k, v in env_vars.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _write_env(model: str | None = None) -> None:
    env_path = _repo_root() / ".env"
    settings, _ = ensure_config_files()
    external_env = load_env_file(CONFIG_DIR / "env")
    master_key = external_env.get("AIMCTL_LITELLM_KEY")
    lines = [f"OLLAMA_MODELS_PATH={settings.models_path}", f"LITELLM_HOST_PORT={settings.litellm_port}"]
    if master_key:
        lines.append(f"LITELLM_MASTER_KEY={master_key}")
    if model:
        lines.append(f"OLLAMA_MODEL={model}")
    else:
        if env_path.is_file():
            for line in env_path.read_text().splitlines():
                if line.startswith("OLLAMA_MODEL="):
                    lines.append(line)
    env_path.write_text("\n".join(lines) + "\n")
    log_info(f"Wrote .env file to {env_path}")


def pull_docker_models(settings: Settings) -> None:
    endpoints = settings.endpoints
    models_to_pull: set[str] = set()
    for entry in settings.models:
        ep = endpoints.get(entry.endpoint)
        if ep and ep.type == "ollama" and ep.location == "docker":
            models_to_pull.add(entry.model)
    if not models_to_pull:
        return
    log_info(f"Pulling required Docker-Ollama models: {', '.join(models_to_pull)}...")
    for model in models_to_pull:
        cmd = ["docker", "compose", "--profile", "docker-ollama", "exec", "-T", "ollama", "ollama", "pull", model]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            log_warn(f"Failed to pull model {model}: {proc.stderr.strip()}")
        else:

            log_info(f"Successfully pulled {model}")

# Exported symbols for external modules (used in CLI and tests)
__all__ = [
    "CONFIG_DIR",
    "SETTINGS_PATH",
    "KEYS_PATH",
    "DEFAULT_SETTINGS",
    "Settings",
    "log_info",
    "log_warn",
    "log_error",
    "ensure_config_files",
    "save_env_var",
    "resolve_key",
    "resolve_endpoint_base_url",
    "compose_base_args",
    "needs_docker_ollama",
    "generate_claude_config",
    "preseed_claude_trust",
    "build_litellm_config",
    "open_ssh_tunnels",
    "close_ssh_tunnels",
    "wait_for_litellm",
    "pull_docker_models",
    "verify_upstream_models",
    "_write_env",
    "_repo_root",
 ]
