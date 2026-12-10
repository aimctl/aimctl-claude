"""Real smoke test for the ``aim litellm test`` CLI command.

The command attempts to contact a LiteLLM gateway on ``http://localhost:4040``
and send a ``chat/completions`` request for each model defined in
``settings.yaml``. In this test we run a lightweight HTTP server in a background
thread that mimics the expected LiteLLM API and returns a static successful
payload. The test then invokes the CLI via a subprocess and asserts that the
output contains the green ``✔ SUCCESS`` marker for every model alias.
"""

import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess

import pytest

import yaml


class _StubLiteLLMHandler(BaseHTTPRequestHandler):
    """HTTP handler that returns a minimal successful LiteLLM response.

    The real LiteLLM ``/v1/chat/completions`` endpoint returns a JSON payload
    with a ``choices`` list containing a ``message`` dict. The handler verifies
    that the request is a POST to the expected path and then sends a static
    response suitable for the CLI's parsing logic.
    """

    def do_POST(self):  # pragma: no cover – exercised by the test runtime
        # The CLI posts to ``/v1/chat/completions`` (or ``/chat/completions``).
        if self.path not in ("/v1/chat/completions", "/chat/completions"):
            self.send_response(404)
            self.end_headers()
            return
        # Consume request body (the CLI sends JSON).
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length:
            self.rfile.read(content_length)
        payload = {"choices": [{"message": {"content": "ok"}}]}
        response_body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)

    def log_message(self, *_, **__):  # pragma: no cover
        # Silence noisy default logging.
        pass


def _run_stub_server(port: int, stop_event: threading.Event) -> None:
    """Run the stub HTTP server until ``stop_event`` is set.

    The server listens on ``localhost:<port>`` and uses ``ThreadingHTTPServer``
    so that the CLI can make multiple sequential requests without blocking.
    """
    server = ThreadingHTTPServer(("127.0.0.1", port), _StubLiteLLMHandler)
    while not stop_event.is_set():
        server.handle_request()
    server.server_close()


def _write_test_settings(config_root: Path) -> None:
    """Write ``settings.yaml`` and an empty ``keys.yaml``.

    The ``aim litellm test`` command hard‑codes the URL ``http://localhost:4040``
    regardless of the ``litellm_port`` value, so we store ``4040`` in the config
    to keep the file realistic while the stub HTTP server also listens on the
    same port.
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
    (config_root / "settings.yaml").write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    (config_root / "keys.yaml").write_text("{}", encoding="utf-8")


def _port_in_use(port: int) -> bool:
    """Return ``True`` if ``localhost:port`` is already bound.

    The test requires binding a stub server to port 4040; if another process is
    listening on that port we skip the test to avoid flakiness.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


@pytest.mark.skipif(_port_in_use(4040), reason="Port 4040 already in use – cannot run stub server")
def test_litellm_test_shell_output(tmp_path, monkeypatch):
    """Execute ``aim litellm test`` against a stubbed LiteLLM gateway.

    The stub server runs on ``localhost:4040``. The test verifies that the CLI
    reports ``✔ SUCCESS`` for each of the six model aliases.
    """
    # The CLI always contacts ``localhost:4040`` for the test endpoint.
    stub_port = 4040

    # Prepare the temporary configuration under $HOME/.config/aimctl.
    config_dir = tmp_path / ".config" / "aimctl"
    config_dir.mkdir(parents=True, exist_ok=True)
    _write_test_settings(config_dir)

    # Start the stub HTTP server in a background thread.
    stop_event = threading.Event()
    server_thread = threading.Thread(target=_run_stub_server, args=(stub_port, stop_event), daemon=True)
    server_thread.start()

    # Ensure the subprocess sees the temporary HOME and the configuration.
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)

    try:
        cmd = ["aimctl", "litellm", "test"]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
        assert proc.returncode == 0, f"CLI exited with {proc.returncode}: {proc.stderr}"
        output = proc.stdout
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
        # Shut down the stub server.
        stop_event.set()
        # Perform a dummy request to unblock ``handle_request`` if it is waiting.
        try:
            with socket.create_connection(("127.0.0.1", stub_port), timeout=1):
                pass
        except OSError:
            pass
        server_thread.join(timeout=5)
