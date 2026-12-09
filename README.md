# aimctl-claude

**aimctl-claude** is an orchestrator for running multiple, isolated **Claude Code** (`llm-cli`) instances against self-hosted **Ollama** and **vLLM** backends.

It uses a single-gateway architecture with **LiteLLM** to route multiple Claude sessions to different local or remote models without requiring a commercial Anthropic account.

## Key Features

*   **Single-Gateway Routing**: One LiteLLM proxy manages all model endpoints.
*   **Isolated Sessions**: Start multiple `claude` instances, each with its own state directory and target model.
*   **SSH Tunneling**: Integration with `~/.ssh/config` to access remote GPU servers.
*   **Automated Setup**: Automatic pulling of required Ollama models during startup.
*   **Strict Validation**: Pydantic-powered configuration validation for `settings.yaml`.

## Prerequisites

- Docker >= 20.10 & Docker Compose (v2)
- Python >= 3.11
- [uv](https://github.com/astral-sh/uv) (recommended package manager)
- `make` (for development wrappers)

## Quickstart

### 1. Installation
```bash
git clone https://github.com/aimctl/aimctl-claude.git
cd aimctl-claude
make setup
make install
```

### 2. Configuration
Set up your configuration using the interactive wizard:
```bash
aim config init
```
Alternatively, create `~/.config/aimctl/settings.yaml` manually.

**Example: Mixed Local and Remote Endpoints**
```yaml
models_path: ~/.cache/aimctl/ollama_models
litellm_port: 4040

endpoints:
  host-ollama:
    type: ollama
    location: host
    port: 11434
  jetstream-api:
    type: vllm
    location: remote
    api_base: https://api.jetstream.ai/v1 # Replace with the actual API endpoint
    key_ref: jetstream-key  # References key in keys.yaml

models:
  - name: local-llama
    endpoint: host-ollama
    model: llama3.2
  - name: jetstream-gemma4
    endpoint: jetstream-api
    model: jetstream-gemma4
```

**Handling API Keys**
If an endpoint requires a key (like `jetstream-api` above), add it to `~/.config/aimctl/keys.yaml`:
```yaml
jetstream-key: "your-api-key-here"
```

### 3. Launching the Stack
Start the shared LiteLLM gateway and open necessary SSH tunnels:
```bash
aim litellm start
```
*This command automatically renders the runtime config, opens tunnels, and pulls required Docker-Ollama models.*

### 4. Starting Claude Instances
Launch sessions using the model aliases defined in your settings:

```bash
# Interactive: Pick a model from the list
aim claude start a --workdir ~/project-a

# Explicit: Use a specific model alias
aim claude start b --model remote-qwen --workdir ~/project-b

# One-shot: Run a prompt and exit
aim claude run "Explain this codebase" --model local-llama
```

## CLI Reference

### `aim litellm` (Gateway Management)
| Command | Description |
| :--- | :--- |
| `start` | Starts the LiteLLM gateway and SSH tunnels. |
| `stop` | Shuts down the gateway and closes tunnels. |
| `check` | Verifies connectivity to all configured endpoints. |
| `list` | Lists all available model aliases. |

### `aim claude` (Instance Management)
| Command | Description |
| :--- | :--- |
| `start <name> [--model <m>]` | Launches a new isolated Claude instance (interactive model picker if `--model` is omitted). |
| `run "<prompt>" [--model <m>]` | One-shot execution: sends a prompt to Claude and exits. |
| `stop <name>` | Stops and removes the container for a specific instance. |
| `delete <name>` | Permanently deletes the state directory for an instance. |

### `aim config` (Configuration)
| Command | Description |
| :--- | :--- |
| `init` | Interactive wizard to set up `settings.yaml`. |
| `set-models-path <path>` | Changes where Ollama models are stored on the host. |
| `set-litellm-port <port>` | Changes the gateway port (default: 4040). Requires restart. |

### General Commands
- `aim --verbose <cmd>`: Enables detailed structured logging to console and `~/.config/aimctl/logs/aimctl.log`.
- `aim ollama <model>`: Sets the default model for the `aim run` shortcut.
- `aim run`: Quick-start for a basic Docker Compose setup.

## Architecture

```
+-------------------+      +--------------------+
|   aim CLI (Host)  |      |  LiteLLM Gateway   |
|  - Tunnel Mgr     | --->  |  (Docker:4040)     |  |
|  - Config Val     |      |  - Routes requests |  |
+-------------------+      +--------------------+  |
         |                              |           |
         | (SSH Tunnels)                 | (HTTP/Net) |
         v                              v           v
   +------------+              +-----------+  +------------+
   | Remote GPU |              | Local Host|  | Docker Ol |
   | (vLLM/Ol) |              | (Ollama)  |  | (Container) |
   +------------+              +-----------+  +------------+
```

## Development

- **Pre-commit**: Run `make precommit` to lint and format the codebase.
- **Installation**: Use `pip install -e .` or `make install` for editable mode.
- **Testing**: Run the test suite with `PYTHONPATH=. pytest tests/`.

## License
MIT

## Appendix: Quick Setup for Local & Jetstream

If you want to quickly replicate the "Mixed Local and Remote" setup (Local Ollama + Jetstream API), follow these steps.

**Note on Security**: API keys are stored in `keys.yaml` rather than `settings.yaml`. This allows you to keep your secrets private while potentially sharing your configuration. The `chmod 600` command ensures that only your user account can read the key file.

```bash
# 1. Create config directory
mkdir -p ~/.config/aimctl

# 2. Setup settings.yaml
cat << 'EOF' > ~/.config/aimctl/settings.yaml
models_path: ~/.cache/aimctl/ollama_models
litellm_port: 4040

endpoints:
  host-ollama:
    type: ollama
    location: host
    port: 11434
  jetstream-api:
    type: vllm
    location: remote
    api_base: https://api.jetstream.ai/v1 # Replace with the actual API endpoint
    key_ref: jetstream-key

models:
  - name: local-llama
    endpoint: host-ollama
    model: llama3.2
  - name: jetstream-gemma4
    endpoint: jetstream-api
    model: jetstream-gemma4
EOF

# 3. Setup keys.yaml (Replace YOUR_KEY_HERE with your actual API key)
cat << 'EOF' > ~/.config/aimctl/keys.yaml
jetstream-key: "YOUR_KEY_HERE"
EOF
chmod 600 ~/.config/aimctl/keys.yaml

# 4. Start the gateway
aim litellm start

# 5. Launch Claude
aim claude start a --model jetstream-gemma4
```
