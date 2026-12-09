#!/usr/bin/env bash
set -euo pipefail

# Extracts the aimctl-claude implementation files into the current directory.
# Usage: bash extract-aimctl-claude.sh

TARGET_DIR="${PWD}"
mkdir -p "${TARGET_DIR}/src/aimctl" "${TARGET_DIR}/config.examples"

cat <<'EOF' > "${TARGET_DIR}/docker-compose.yml"
services:
  ollama:
    image: ollama/ollama:latest
    profiles: ["docker-ollama"]
    volumes:
      - ${OLLAMA_MODELS_PATH}:/root/.ollama
    healthcheck:
      test: ["CMD", "ollama", "list"]
      interval: 10s
      timeout: 5s
      retries: 5

  litellm:
    build:
      context: .
      dockerfile: Dockerfile.litellm
    ports:
      - "127.0.0.1:4000:4000"
    extra_hosts:
      - "host.docker.internal:host-gateway"
    command: ["--config", "/config/litellm.generated.yaml", "--port", "4000"]
    volumes:
      - ${LITELLM_CONFIG_PATH}:/config/litellm.generated.yaml:ro
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/health/liveliness', timeout=3)"]
      interval: 5s
      timeout: 5s
      retries: 15

  llm-cli:
    build:
      context: .
      dockerfile: Dockerfile.llm-cli
    environment:
      - ANTHROPIC_BASE_URL=http://litellm:4000
      - ANTHROPIC_AUTH_TOKEN=sk-aimctl-local-proxy
      - ANTHROPIC_MODEL=${LLM_MODEL}
      - CLAUDE_CODE_SUBAGENT_MODEL=${LLM_MODEL}
      - ANTHROPIC_DEFAULT_HAIKU_MODEL=${LLM_MODEL}
      - ANTHROPIC_DEFAULT_SONNET_MODEL=${LLM_MODEL}
      - ANTHROPIC_DEFAULT_OPUS_MODEL=${LLM_MODEL}
      - CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
    volumes:
      - ${INSTANCE_WORKDIR:-.}:/workspace
      - ${INSTANCE_CLAUDE_DIR}:/root/.claude
    working_dir: /workspace
    depends_on:
      litellm:
        condition: service_healthy
    entrypoint: ["claude"]
EOF

cat <<'EOF' > "${TARGET_DIR}/Dockerfile.litellm"
FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir "litellm[proxy]>=1.50.0"

EXPOSE 4000

ENTRYPOINT ["litellm"]
CMD ["--config", "/config/litellm.generated.yaml", "--port", "4000"]
EOF

cat <<'EOF' > "${TARGET_DIR}/Dockerfile.llm-cli"
FROM node:22-slim

RUN npm install -g @anthropic-ai/claude-code

RUN mkdir -p /root/.claude && \
    echo '{"hasCompletedOnboarding": true}' > /root/.claude.json

WORKDIR /workspace
ENTRYPOINT ["claude"]
EOF

cat <<'EOF' > "${TARGET_DIR}/src/aimctl/__init__.py"
"""aimctl: Orchestrator for single-gateway LiteLLM and parallel Claude CLI sessions."""

__version__ = "1.6.0"
EOF

cat <<'EOF' > "${TARGET_DIR}/src/aimctl/cli.py"
"""CLI implementation for aimctl (DESIGN.md v1.6)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import click
import yaml


CONFIG_DIR = Path.home() / ".config" / "aimctl"
SETTINGS_PATH = CONFIG_DIR / "settings.yaml"
KEYS_PATH = CONFIG_DIR / "keys.yaml"
GENERATED_LITELLM_PATH = CONFIG_DIR / "litellm.generated.yaml"
INSTANCES_DIR = CONFIG_DIR / "instances"
TUNNELS_STATE_PATH = CONFIG_DIR / "tunnels.json"


DEFAULT_SETTINGS = {
    "models_path": "~/.cache/aimctl/ollama_models",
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


def ensure_config_files() -> tuple[dict[str, Any], dict[str, Any]]:
    """Create default settings.yaml and keys.yaml (0600) if missing."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not SETTINGS_PATH.exists():
        SETTINGS_PATH.write_text(yaml.safe_dump(DEFAULT_SETTINGS, sort_keys=False), encoding="utf-8")
    if not KEYS_PATH.exists():
        KEYS_PATH.write_text(yaml.safe_dump(DEFAULT_KEYS, sort_keys=False), encoding="utf-8")
        os.chmod(KEYS_PATH, 0o600)

    settings = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) or {}
    keys = yaml.safe_load(KEYS_PATH.read_text(encoding="utf-8")) or {}
    return settings, keys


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


def open_ssh_tunnels(endpoints: dict[str, Any]) -> None:
    """Open local port forwards for remote endpoints specifying ssh_host."""
    state = load_tunnels_state()

    for ep_name, ep in endpoints.items():
        if ep.get("location") != "remote" or not ep.get("ssh_host"):
            continue

        ssh_host = ep["ssh_host"]
        remote_port = int(ep["remote_port"])
        local_port = int(ep["local_port"])
        validate_ssh_host(ssh_host)

        if is_port_open("127.0.0.1", local_port):
            click.echo(f"Tunnel already listening on 127.0.0.1:{local_port} for '{ep_name}' ({ssh_host}).")
            state[ep_name] = {
                "ssh_host": ssh_host,
                "local_port": local_port,
                "remote_port": remote_port,
            }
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
                f"Failed to open SSH tunnel for '{ep_name}' ({ssh_host} "
                f"127.0.0.1:{local_port} -> 127.0.0.1:{remote_port}): {proc.stderr.strip()}"
            )

        for _ in range(20):
            if is_port_open("127.0.0.1", local_port):
                break
            time.sleep(0.1)
        else:
            raise click.ClickException(f"SSH tunnel port 127.0.0.1:{local_port} did not open in time.")

        state[ep_name] = {
            "ssh_host": ssh_host,
            "local_port": local_port,
            "remote_port": remote_port,
        }
        click.echo(f"Opened SSH tunnel: 127.0.0.1:{local_port} -> {ssh_host}:127.0.0.1:{remote_port}")

    save_tunnels_state(state)


def close_ssh_tunnels() -> None:
    """Close multiplexed SSH ControlMaster sessions for tracked ssh_host aliases."""
    state = load_tunnels_state()
    seen_hosts: set[str] = set()
    for info in state.values():
        ssh_host = info.get("ssh_host")
        if ssh_host and ssh_host not in seen_hosts:
            seen_hosts.add(ssh_host)
            subprocess.run(
                ["ssh", "-O", "exit", ssh_host],
                capture_output=True,
                text=True,
                check=False,
            )
    if TUNNELS_STATE_PATH.exists():
        TUNNELS_STATE_PATH.unlink()


def resolve_endpoint_base_url(ep: dict[str, Any]) -> str:
    ep_type = ep["type"]
    location = ep["location"]

    if location == "docker":
        base = "http://ollama:11434"
    elif location == "host":
        port = int(ep.get("port", 11434 if ep_type == "ollama" else 8000))
        base = f"http://host.docker.internal:{port}"
    elif location == "remote":
        if ep.get("ssh_host"):
            local_port = int(ep["local_port"])
            base = f"http://host.docker.internal:{local_port}"
        else:
            raw_base = ep["api_base"].rstrip("/")
            if ep_type == "ollama" and raw_base.endswith("/v1"):
                raw_base = raw_base[:-3]
            base = raw_base
    else:
        raise click.ClickException(f"Unsupported endpoint location: {location}")

    if ep_type == "vllm" and not base.endswith("/v1"):
        base = f"{base}/v1"
    return base


def build_litellm_config(settings: dict[str, Any], keys: dict[str, Any]) -> Path:
    """Translate settings.yaml + keys.yaml into litellm.generated.yaml (0600)."""
    endpoints = settings.get("endpoints", {})
    models = settings.get("models", [])
    defaults = settings.get("defaults", {})
    timeout = int(defaults.get("request_timeout", 300))

    model_list: list[dict[str, Any]] = []
    for entry in models:
        alias = entry["name"]
        ep_name = entry["endpoint"]
        upstream_model = entry["model"]
        if ep_name not in endpoints:
            raise click.ClickException(f"Model '{alias}' references unknown endpoint '{ep_name}'.")

        ep = endpoints[ep_name]
        ep_type = ep["type"]
        api_base = resolve_endpoint_base_url(ep)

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
            api_key = resolve_key(keys, ep.get("key_ref"))
            if api_key:
                params["api_key"] = api_key
        elif ep_type == "vllm":
            prefixed_model = (
                upstream_model
                if upstream_model.startswith("hosted_vllm/")
                else f"hosted_vllm/{upstream_model}"
            )
            api_key = resolve_key(keys, ep.get("key_ref")) or "none"
            params = {
                "model": prefixed_model,
                "api_base": api_base,
                "api_key": api_key,
                "timeout": timeout,
            }
        else:
            raise click.ClickException(f"Unsupported endpoint type '{ep_type}' on '{ep_name}'.")

        model_list.append({"model_name": alias, "litellm_params": params})

    generated = {"model_list": model_list}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    GENERATED_LITELLM_PATH.write_text(yaml.safe_dump(generated, sort_keys=False), encoding="utf-8")
    os.chmod(GENERATED_LITELLM_PATH, 0o600)
    return GENERATED_LITELLM_PATH


def compose_base_args(settings: dict[str, Any], include_docker_ollama: bool = False) -> tuple[list[str], dict[str, str]]:
    models_path = str(Path(settings.get("models_path", "~/.cache/aimctl/ollama_models")).expanduser().resolve())
    Path(models_path).mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["OLLAMA_MODELS_PATH"] = models_path
    env["LITELLM_CONFIG_PATH"] = str(GENERATED_LITELLM_PATH)

    args = ["docker", "compose"]
    if include_docker_ollama:
        args.extend(["--profile", "docker-ollama"])
    return args, env


def needs_docker_ollama(settings: dict[str, Any]) -> bool:
    endpoints = settings.get("endpoints", {})
    for entry in settings.get("models", []):
        ep = endpoints.get(entry.get("endpoint", ""), {})
        if ep.get("type") == "ollama" and ep.get("location") == "docker":
            return True
    return False


def wait_for_litellm(url: str = "http://127.0.0.1:4000/health/liveliness", timeout_sec: int = 60) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(1.0)
    raise click.ClickException(f"LiteLLM did not become healthy at {url} within {timeout_sec}s.")


@click.group()
def main() -> None:
    """Manage single-gateway LiteLLM and parallel Claude CLI sessions."""


@main.group()
def litellm() -> None:
    """Manage the shared LiteLLM gateway and SSH tunnels."""


@litellm.command("start")
def litellm_start() -> None:
    """Open SSH tunnels, render litellm.generated.yaml, and start the single LiteLLM service."""
    settings, keys = ensure_config_files()
    endpoints = settings.get("endpoints", {})

    open_ssh_tunnels(endpoints)
    build_litellm_config(settings, keys)

    use_docker_ollama = needs_docker_ollama(settings)
    args, env = compose_base_args(settings, include_docker_ollama=use_docker_ollama)
    args.extend(["up", "-d", "--build", "litellm"])

    proc = subprocess.run(args, env=env, check=False)
    if proc.returncode != 0:
        raise click.ClickException("Failed to start LiteLLM via docker compose.")

    wait_for_litellm()
    click.echo("LiteLLM gateway is running on http://127.0.0.1:4000")


@litellm.command("stop")
def litellm_stop() -> None:
    """Stop Docker Compose services and close managed SSH tunnels."""
    settings, _ = ensure_config_files()
    args, env = compose_base_args(settings, include_docker_ollama=True)
    args.append("down")
    subprocess.run(args, env=env, check=False)
    close_ssh_tunnels()
    click.echo("Stopped LiteLLM stack and cleaned up SSH tunnels.")


@litellm.command("check")
def litellm_check() -> None:
    """Probe configured endpoints and verify model availability."""
    settings, _ = ensure_config_files()
    endpoints = settings.get("endpoints", {})

    for ep_name, ep in endpoints.items():
        ep_type = ep["type"]
        location = ep["location"]

        if location == "host":
            host = "127.0.0.1"
            port = int(ep.get("port", 11434 if ep_type == "ollama" else 8000))
            probe_url = f"http://{host}:{port}/api/tags" if ep_type == "ollama" else f"http://{host}:{port}/v1/models"
        elif location == "remote" and ep.get("ssh_host"):
            host = "127.0.0.1"
            port = int(ep["local_port"])
            probe_url = f"http://{host}:{port}/api/tags" if ep_type == "ollama" else f"http://{host}:{port}/v1/models"
        elif location == "remote":
            raw = ep["api_base"].rstrip("/")
            if ep_type == "ollama" and raw.endswith("/v1"):
                raw = raw[:-3]
            probe_url = f"{raw}/api/tags" if ep_type == "ollama" else f"{raw}/models"
        else:
            click.echo(f"[docker] {ep_name} ({ep_type}): managed inside Compose network")
            continue

        try:
            with urllib.request.urlopen(probe_url, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if ep_type == "ollama":
                    names = [m.get("name", "") for m in body.get("models", [])]
                else:
                    names = [m.get("id", "") for m in body.get("data", [])]
                click.echo(f"[OK] {ep_name} ({ep_type}, {location}) -> {len(names)} model(s) visible")
        except Exception as exc:  # noqa: BLE001
            click.echo(f"[FAIL] {ep_name} ({ep_type}, {location}) via {probe_url}: {exc}")


@litellm.command("list")
def litellm_list() -> None:
    """List model aliases from the running LiteLLM gateway."""
    url = "http://127.0.0.1:4000/v1/models"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise click.ClickException(f"Unable to query {url}: {exc}") from exc

    models = payload.get("data", [])
    if not models:
        click.echo("No models registered in LiteLLM.")
        return

    click.echo(f"{'MODEL ALIAS':<24} {'OWNED BY':<18}")
    click.echo("-" * 44)
    for m in models:
        click.echo(f"{m.get('id', ''):<24} {m.get('owned_by', ''):<18}")


@main.group()
def claude() -> None:
    """Launch isolated Claude CLI instances against the shared LiteLLM gateway."""


@claude.command(
    "start",
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("instance")
@click.option("--model", "-model", "model_name", required=True, help="Model alias from settings.yaml")
@click.option("--workdir", default=".", type=click.Path(file_okay=False, path_type=Path), help="Host workspace directory")
@click.pass_context
def claude_start(ctx: click.Context, instance: str, model_name: str, workdir: Path) -> None:
    """Start a separate, isolated Claude CLI container bound to MODEL_NAME."""
    settings, _ = ensure_config_files()
    resolved_workdir = str(workdir.expanduser().resolve())
    instance_claude_dir = INSTANCES_DIR / instance / "claude"
    instance_claude_dir.mkdir(parents=True, exist_ok=True)

    args, env = compose_base_args(settings, include_docker_ollama=needs_docker_ollama(settings))
    env["LLM_MODEL"] = model_name
    env["INSTANCE_WORKDIR"] = resolved_workdir
    env["INSTANCE_CLAUDE_DIR"] = str(instance_claude_dir)

    run_cmd = [*args, "run", "--rm"]
    if not sys.stdin.isatty():
        run_cmd.append("-T")
    run_cmd.extend(["--name", f"aimctl-claude-{instance}", "llm-cli", "--model", model_name])
    run_cmd.extend(ctx.args)

    proc = subprocess.run(run_cmd, env=env, check=False)
    sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
EOF

cat <<'EOF' > "${TARGET_DIR}/pyproject.toml"
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "aimctl-claude"
version = "1.6.0"
description = "Single-gateway LiteLLM and parallel Claude CLI orchestrator for Ollama and vLLM"
requires-python = ">=3.11"
dependencies = [
    "click>=8.1",
    "PyYAML>=6.0",
]

[project.scripts]
aimctl = "aimctl.cli:main"

[tool.setuptools.packages.find]
where = ["src"]
EOF

cat <<'EOF' > "${TARGET_DIR}/Makefile"
.PHONY: install check list

install:
	pip install -e .

check:
	aimctl litellm check

list:
	aimctl litellm list
EOF

cat <<'EOF' > "${TARGET_DIR}/config.examples/ssh_config.example"
Host gpu-box
    HostName 192.168.50.10
    User gregor
    IdentityFile ~/.ssh/id_ed25519
    ControlMaster auto
    ControlPath ~/.ssh/cm-%r@%h:%p
    ControlPersist 10m

Host hpc-vllm
    HostName login.hpc.example.org
    User gregor
    IdentityFile ~/.ssh/id_ed25519
    ControlMaster auto
    ControlPath ~/.ssh/cm-%r@%h:%p
    ControlPersist 10m
EOF

cat <<'EOF' > "${TARGET_DIR}/config.examples/settings.yaml"
models_path: ~/.cache/aimctl/ollama_models

endpoints:
  host-ollama:
    type: ollama
    location: host
    port: 11434

  gpu-box-ollama:
    type: ollama
    location: remote
    ssh_host: gpu-box
    remote_port: 11434
    local_port: 11435

  host-vllm:
    type: vllm
    location: host
    port: 8000

  hpc-vllm:
    type: vllm
    location: remote
    ssh_host: hpc-vllm
    remote_port: 8000
    local_port: 18000
    key_ref: hpc_vllm

models:
  - name: host-gemma
    endpoint: host-ollama
    model: gemma4:26b

  - name: lan-qwen
    endpoint: gpu-box-ollama
    model: qwen2.5-coder:32b

  - name: local-vllm
    endpoint: host-vllm
    model: Qwen/Qwen2.5-Coder-32B-Instruct

  - name: remote-vllm
    endpoint: hpc-vllm
    model: google/gemma-4-31B-it

defaults:
  temperature: 0.7
  max_tokens: 4096
  request_timeout: 300
EOF

cat <<'EOF' > "${TARGET_DIR}/config.examples/keys.yaml"
# Optional bearer tokens for authenticated remote vLLM/Ollama endpoints
hpc_vllm:
  api_key: "YOUR_REMOTE_VLLM_BEARER_TOKEN"
EOF

echo "Extracted aimctl-claude files into ${TARGET_DIR}"


#* `docker-compose.yml` — Defines `litellm` (`127.0.0.1:4000:4000` with `host.docker.internal:host-gateway`), optional `ollama` profile, and stateless `llm-cli` service with per-instance mounts and `ANTHROPIC_DEFAULT_*_MODEL` overrides.
#* `Dockerfile.litellm` & `Dockerfile.llm-cli` — Container builds for LiteLLM proxy and Claude Code (`@anthropic-ai/claude-code`) with onboarding pre-seeded.
#* `src/aimctl/cli.py` — Implements `aimctl litellm start`, `stop`, `check`, `list`, and `aimctl claude start <instance> --model <model>` with `ssh -G` validation, `BatchMode=yes` SSH port forwarding, and per-instance `~/.config/aimctl/instances/<instance>/claude` state isolation.
#* `pyproject.toml`, `Makefile`, & `config.examples/` — Packaging metadata and sample `~/.ssh/config`, `settings.yaml`, and `keys.yaml` templates.