"""Runtime integration test for ``aimctl litellm test``.

This test starts a minimal HTTP server that pretends to be a LiteLLM gateway on
``localhost:4040``. It then runs the installed ``aimctl`` console script as a
subprocess, pointing the CLI at a temporary configuration directory via the
``HOME`` environment variable. The command should report a successful response
for each model alias.

If port 4040 is already in use on the host machine the test is skipped – the
stub server would otherwise fail to bind and cause a flaky failure.
"""

import os
import socket
import threading
import subprocess
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml


def _port_in_use(port: int) -> bool:
    """Return ``True`` if ``localhost:port`` cannot be bound (i.e. already used)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


@pytest.mark.skipif(_port_in_use(4040), reason="Port 4040 already in use – cannot run stub server")
def test_litellm_test_runtime(tmp_path):
    """Run ``aimctl litellm test`` against a stubbed LiteLLM endpoint.

    The stub server returns a minimal successful JSON payload for any POST to
    ``/v1/chat/completions`` (or ``/chat/completions``). The CLI should then
    print a green ``✔ SUCCESS`` line for each of the six configured model
    aliases.
    """
    stub_port = 4040

    # ---------------------------------------------------------------------
    # Helper: tiny HTTP stub that mimics the LiteLLM ``/chat/completions`` API.
    # ---------------------------------------------------------------------
    class _StubLiteLLMHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # pragma: no cover – exercised by the subprocess
            if self.path not in ("/v1/chat/completions", "/chat/completions"):
                self.send_response(404)
                self.end_headers()
                return
            # Consume request body (the CLI sends JSON).
            length = int(self.headers.get("Content-Length", 0))
            if length:
                self.rfile.read(length)
            payload = {"choices": [{"message": {"content": "ok"}}]}
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_, **__):  # pragma: no cover
            pass

    def _run_stub_server(port: int, stop_event: threading.Event) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", port), _StubLiteLLMHandler)
        while not stop_event.is_set():
            server.handle_request()
        server.server_close()

    # ---------------------------------------------------------------------
    # Write a temporary configuration under ``$HOME/.config/aimctl``.
    # ---------------------------------------------------------------------
    def _write_test_settings(config_root: Path) -> None:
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

    config_dir = tmp_path / ".config" / "aimctl"
    config_dir.mkdir(parents=True, exist_ok=True)
    _write_test_settings(config_dir)

    # ---------------------------------------------------------------------
    # Start the stub server in a background thread.
    # ---------------------------------------------------------------------
    stop_event = threading.Event()
    server_thread = threading.Thread(target=_run_stub_server, args=(stub_port, stop_event), daemon=True)
    server_thread.start()

    # ---------------------------------------------------------------------
    # Execute the CLI as a subprocess with a temporary HOME.
    # ---------------------------------------------------------------------
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)  # point CLI to the temporary config directory
    try:
        result = subprocess.run(["aimctl", "litellm", "test"], env=env, capture_output=True, text=True)
        # Debug print – expose the CompletedProcess for inspection.
        print(result)
        assert result.returncode == 0, f"aimctl litellm test failed: {result.stderr}"
        output = result.stdout
        for alias in [
            "qwen3",
            "phi3",
            "jetstream-gpt-oss",
            "jetstream-muse",
            "jetstream-qwen",
            "jetstream-gemma4",
        ]:
            assert alias in output and "✔ SUCCESS" in output, f"Alias '{alias}' missing success marker"
    finally:
        # Shut down the stub server cleanly.
        stop_event.set()
        try:
            # Unblock a waiting ``handle_request`` by making a dummy connection.
            with socket.create_connection(("127.0.0.1", stub_port), timeout=1):
                pass
        except OSError:
            pass
        server_thread.join(timeout=5)
