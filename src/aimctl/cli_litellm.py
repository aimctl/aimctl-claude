"""LiteLLM command group for aimctl.

This module defines the ``litellm`` Click group and its associated commands.
It has been extracted from ``cli.py`` to keep the main CLI file concise.
"""

import click
import json
import os
import subprocess
from pathlib import Path
import urllib.request
import urllib.error

# Import shared utilities and constants explicitly to provide clear symbols for
# static analysis and to avoid the ``*`` import which caused undefined‑name
# errors.
from .cli_base import (
    CONFIG_DIR,
    _write_env,
    save_env_var,
    log_info,
    log_error,
    log_warn,
    ensure_config_files,
    open_ssh_tunnels,
    close_ssh_tunnels,
    build_litellm_config,
    needs_docker_ollama,
    compose_base_args,
    wait_for_litellm,
    pull_docker_models,
    verify_upstream_models,
    resolve_endpoint_base_url,
    resolve_key,
    SETTINGS_PATH,
    KEYS_PATH,
    GENERATED_LITELLM_PATH,
    _repo_root,
)

# ---------------------------------------------------------------------------
# Helper: print which configuration files exist and which are missing.
# ---------------------------------------------------------------------------
def _print_config_status() -> None:
    """Emit a short report of the key Aimctl configuration files.

    This is useful when running ``aim litellm start`` – the LiteLLM gateway
    requires ``settings.yaml``, ``keys.yaml``, an optional ``env`` file that
    holds the LiteLLM master key, and the generated ``litellm.generated.yaml``.
    The function prints a table showing each file and whether it is present.
    """
    files = {
        "settings.yaml": SETTINGS_PATH,
        "keys.yaml": KEYS_PATH,
        "env (master key)": CONFIG_DIR / "env",
        "litellm.generated.yaml": GENERATED_LITELLM_PATH,
    }
    click.echo("\nConfiguration files status:")
    for name, path in files.items():
        status = click.style("found", fg="green") if path.exists() else click.style("missing", fg="red")
        click.echo(f"  {name}: {path} -> {status}")


@click.group()
def litellm() -> None:
    """Manage the shared LiteLLM gateway and SSH tunnels."""
    pass


@litellm.command("export")
@click.argument("target")
@click.argument("model_alias")
def litellm_export(target: str, model_alias: str) -> None:
    """Export LiteLLM gateway configuration for a specific model and target."""
    settings, keys = ensure_config_files()

    # Verify model exists
    if not any(m.name == model_alias for m in settings.models):
        click.echo(f"Error: Model alias '{model_alias}' not found in configuration.", err=True)
        raise click.ClickException(f"Model alias '{model_alias}' not found.")

    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"

    if target == "opencode":
        # OpenCode typically uses these env vars or a config file
        # We provide it as a .env style export for convenience
        click.echo(f"# OpenCode Configuration for {model_alias}")
        click.echo("OPENCODE_API_BASE=http://localhost:4040/v1")
        click.echo(f"OPENCODE_API_KEY={master_key}")
        click.echo(f"OPENCODE_MODEL=openai/{model_alias}")
        click.echo("\n# To use this in your shell:")
        click.echo(f"export OPENCODE_API_BASE=http://localhost:4040/v1 OPENCODE_API_KEY={master_key} OPENCODE_MODEL=openai/{model_alias}")
    else:
        click.echo(f"Unsupported export target '{target}'. Currently only 'opencode' is supported.", err=True)
        raise click.ClickException(f"Unsupported target '{target}'.")

    click.echo("\n")


@litellm.command("test")
def litellm_test() -> None:
    """Test connectivity to each configured model via the LiteLLM gateway."""
    settings, keys = ensure_config_files()
    # Try several possible keys for master key
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY") or "sk-default-key"

    if not settings.models:
        click.echo("No models configured to test.")
        return

    click.echo(f"\nTesting connectivity to {len(settings.models)} models... (Timeout: 60s)\n")
    click.echo(f"{'Alias':<25} {'Status':<10} {'Response/Error'}")
    click.echo("-" * 60)

    for m in settings.models:
        alias = m.name
        try:
            # Mimic a simple chat completion request
            data = json.dumps({
                "model": f"openai/{alias}",
                "messages": [{"role": "user", "content": "hello"}]
            }).encode("utf-8")

            req = urllib.request.Request(
                "http://localhost:4040/v1/chat/completions",
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {master_key}"
                }
            )

            with urllib.request.urlopen(req, timeout=60) as response:
                res_data = json.loads(response.read().decode("utf-8"))
                # If we get here, the model responded
                content = res_data.get("choices", [{}])[0].get("message", {}).get("content", "No content").strip()
                click.echo(f"{alias:<25} \x1b[32m✔ SUCCESS\x1b[0m  {content[:50]}...")

        except urllib.error.HTTPError as e:
            click.echo(f"{alias:<25} \x1b[31m✘ FAILED\x1b[0m   HTTP {e.code}: {e.reason}")
        except urllib.error.URLError as e:
            click.echo(f"{alias:<25} \x1b[31m✘ FAILED\x1b[0m   URL Error: {e.reason}")
        except Exception as e:
            click.echo(f"{alias:<25} \x1b[31m✘ FAILED\x1b[0m   Error: {str(e)}")

    click.echo("\n")


@litellm.command("models")
def litellm_models() -> None:
    """List all configured models and their endpoints."""
    settings, _ = ensure_config_files()
    endpoints = settings.endpoints

    if not settings.models:
        click.echo("No models configured.")
        return

    click.echo(f"\n{'Alias':<25} {'Model ID':<30} {'Endpoint':<20} {'Type':<10} {'Location':<10}")
    click.echo("-" * 95)

    for m in settings.models:
        ep = endpoints.get(m.endpoint)
        if ep:
            click.echo(
                f"{m.name:<25} {m.model:<30} {m.endpoint:<20} {ep.type:<10} {ep.location:<10}"
            )
        else:
            click.echo(f"{m.name:<25} {m.model:<30} {'Unknown':<20} {'-':<10} {'-':<10}")
    click.echo("\n")


@litellm.command("init")
def litellm_init() -> None:
    """Generate and save a random master key for LiteLLM."""
    import secrets
    import string

    alphabet = string.ascii_letters + string.digits
    key = "sk-" + "".join(secrets.choice(alphabet) for _ in range(32))

    save_env_var(CONFIG_DIR / "env", "AIMCTL_LITELLM_KEY", key)
    log_info(f"Initialized LiteLLM master key in {CONFIG_DIR / 'env'}")
    click.echo(f"LiteLLM master key has been generated and saved to {CONFIG_DIR / 'env'}")


@litellm.command("start")
@click.option(
    "--compose-file",
    type=click.Path(exists=True, dir_okay=False, readable=True),
    help="Path to a custom docker‑compose.yml file. If omitted the CLI will locate the bundled file automatically.",
)
def litellm_start(compose_file: str | None = None) -> None:
    """Open SSH tunnels, render ``litellm.generated.yaml``, and start the LiteLLM service.

    The command automatically discovers the project's ``docker-compose.yml``. If you
    run the CLI from a directory that does not contain the file, either provide the
    location via ``--compose-file`` or set the ``AIMCTL_COMPOSE_FILE`` environment
    variable.
    """
    settings, keys = ensure_config_files()
    endpoints = settings.endpoints

    host_port = int(os.getenv("LITELLM_HOST_PORT", str(settings.litellm_port)))

    open_ssh_tunnels(endpoints)
    build_litellm_config(settings, keys)
    # Show the status of configuration files (present / missing) to aid debugging.
    _print_config_status()

    use_docker_ollama = needs_docker_ollama(settings)
    # Pass the optional compose file path (or let compose_base_args discover it).
    args, env = compose_base_args(
        settings,
        include_docker_ollama=use_docker_ollama,
        compose_file=compose_file,
    )
    # Bring up the required services. If an Ollama container is required we start it
    # alongside LiteLLM so that the model‑pull step can interact with a running
    # service. Otherwise we only start the LiteLLM service.
    services = ["litellm"]
    if use_docker_ollama:
        # ``ollama`` is defined in the ``docker-ollama`` profile.
        services.insert(0, "ollama")
    # Add the ``up`` subcommand with the selected services.
    args.extend(["up", "-d", "--build"] + services)
    # Run the compose command from the repository root, passing the prepared ``env``
    # mapping directly. Docker Compose substitutes variables from the process
    # environment, so an external ``.env`` file is unnecessary.
    # Determine the appropriate working directory for `docker compose`.
    # If an explicit `-f <compose-file>` flag was added by `compose_base_args`,
    # run the command from the directory that contains that compose file so that
    # relative paths inside the compose file (build contexts, volumes, etc.) are
    # resolved correctly even when the user invokes `aimctl` from an unrelated
    # directory.
    try:
        f_index = args.index("-f")
        compose_path = Path(args[f_index + 1])
        compose_cwd = str(compose_path.parent)
    except ValueError:
        # No explicit compose file was supplied – use the repository root as before.
        compose_cwd = str(_repo_root())

    # Log the exact docker compose command and its working directory for debugging.
    log_info(f"Running docker compose command: {' '.join(args)} (cwd={compose_cwd})")
    proc = subprocess.run(args, env=env, cwd=compose_cwd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        # Include stdout/stderr in the log to aid investigation.
        log_error(
            f"Docker compose failed with exit code {proc.returncode}.\n"
            f"stdout: {proc.stdout}\n"
            f"stderr: {proc.stderr}"
        )
        raise click.ClickException("Failed to start LiteLLM via docker compose.")

    wait_for_litellm(url=f"http://127.0.0.1:{host_port}/health/liveliness")
    log_info(f"LiteLLM gateway is running on http://127.0.0.1:{host_port}")

    if use_docker_ollama:
        pull_docker_models(settings)

    verify_upstream_models(settings, keys)


@litellm.command("query")
@click.option("--model", "-m", required=True, help="Model alias or ID to query.")
@click.option("--endpoint", "-e", help="Optional endpoint to override (not used if using local gateway).")
@click.argument("query")
def litellm_query(model: str, endpoint: str | None, query: str) -> None:
    """Send a quick query to the LiteLLM gateway to test a model."""
    settings, keys = ensure_config_files()
    host_port = settings.litellm_port
    url = f"http://127.0.0.1:{host_port}/chat/completions"

    # Get the master key to authenticate with our own gateway
    master_key = keys.get("AIMCTL_LITELLM_KEY") or keys.get("LITELLM_MASTER_KEY")

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": query}],
        "max_tokens": 100,
    }

    headers = {"Content-Type": "application/json"}
    if master_key:
        headers["Authorization"] = f"Bearer {master_key}"

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            content = result["choices"][0]["message"]["content"]
            click.echo(f"\n\033[1;32mModel ({model}) response:\033[0m\n{content}")
    except Exception as e:
        log_error(f"Query failed: {e}")
        click.echo("Make sure the LiteLLM gateway is running (aim litellm start).")


@litellm.command("stop")
def litellm_stop() -> None:
    """Stop Docker Compose services and close managed SSH tunnels."""
    settings, _ = ensure_config_files()
    args, env = compose_base_args(settings, include_docker_ollama=True)
    args.append("down")
    # As with ``litellm start``, the Docker Compose plugin may ignore arbitrary
    # environment variables. We therefore write a temporary ``.env`` file
    # with the required values and pass it via ``--env-file``.
    from pathlib import Path as _Path
    _project_root = _Path(__file__).resolve().parents[2]
    # Write a temporary ``.env`` file so Docker Compose sees the required
    # environment variables. This mirrors a user‑provided ``.env`` file but is
    # automatically cleaned up after the command runs.
    _env_file = _project_root / ".env"
    _env_file.write_text(
        f"OLLAMA_MODELS_PATH={env.get('OLLAMA_MODELS_PATH', '')}\n"
        f"LITELLM_CONFIG_PATH={env.get('LITELLM_CONFIG_PATH', '')}\n",
        encoding="utf-8",
    )
    args = args[:2] + ["--env-file", str(_env_file)] + args[2:]
    # Execute the docker‑compose ``down`` command from the repository root so the
    # compose file is correctly discovered regardless of the current working
    # directory.
    subprocess.run(args, env=env, cwd=str(_repo_root()), check=False)
    # Clean up the temporary file.
    try:
        _env_file.unlink()
    except FileNotFoundError:
        pass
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

    if model:
        model_entry = next((m for m in settings.models if m.name == model), None)
        if model_entry:
            model_id = model_entry.model
            ep_name = model_entry.endpoint
        else:
            model_id = model
            ep_name = None
    else:
        model_id = None
        ep_name = None

    if endpoint:
        ep_name = endpoint

    if not model_id and not ep_name:
        click.echo("Please provide a --model or --endpoint to check.")
        return

    log_info(f"Checking model {model_id} on endpoint {ep_name}...")

    try:
        if ep_name and ep_name in endpoints:
            ep = endpoints[ep_name]
            base_url = resolve_endpoint_base_url(ep)
            probe_url = (
                f"{base_url}/api/tags" if ep.type == "ollama" else f"{base_url}/models"
            )
            api_key = resolve_key(keys, ep.key_ref)
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

            with urllib.request.urlopen(urllib.request.Request(probe_url, headers=headers), timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                models = [m.get("name", "") for m in body.get("models", [])] if ep.type == "ollama" else [m.get("id", "") for m in body.get("data", [])]

                if model_id and not any(model_id in m for m in models):
                    log_warn(f"Model {model_id} not found on {ep_name}. Available: {models}")
                else:
                    click.echo(f"Successfully verified {model_id or 'endpoint'} on {ep_name}")
        else:
            click.echo(f"Endpoint {ep_name} not found in configuration.")
    except Exception as e:
        log_error(f"Verification failed: {e}")

    _write_env(model)
