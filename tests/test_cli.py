from src.aimctl.cli import ensure_config_files, resolve_endpoint_base_url
from src.aimctl.models import Endpoint


def test_ensure_config_files(tmp_path, monkeypatch):
    # Mock CONFIG_DIR to use tmp_path
    monkeypatch.setattr("src.aimctl.cli.CONFIG_DIR", tmp_path)
    monkeypatch.setattr("src.aimctl.cli.SETTINGS_PATH", tmp_path / "settings.yaml")
    monkeypatch.setattr("src.aimctl.cli.KEYS_PATH", tmp_path / "keys.yaml")

    settings, keys = ensure_config_files()

    assert (tmp_path / "settings.yaml").exists()
    assert (tmp_path / "keys.yaml").exists()
    assert settings.litellm_port == 4040


def test_resolve_endpoint_base_url():
    # Host Ollama
    ep_host_ollama = Endpoint(type="ollama", location="host", port=11434)
    assert (
        resolve_endpoint_base_url(ep_host_ollama) == "http://host.docker.internal:11434"
    )

    # Host vLLM
    ep_host_vllm = Endpoint(type="vllm", location="host", port=8000)
    assert (
        resolve_endpoint_base_url(ep_host_vllm) == "http://host.docker.internal:8000/v1"
    )

    # Remote SSH
    ep_remote_ssh = Endpoint(
        type="ollama",
        location="remote",
        ssh_host="my-gpu",
        local_port=11435,
        remote_port=11434,
    )
    assert (
        resolve_endpoint_base_url(ep_remote_ssh) == "http://host.docker.internal:11435"
    )

    # Remote API
    ep_remote_api = Endpoint(
        type="vllm", location="remote", api_base="https://api.example.com"
    )
    assert resolve_endpoint_base_url(ep_remote_api) == "https://api.example.com/v1"
