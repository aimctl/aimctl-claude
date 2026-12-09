# Design Document – LLM Integration for **aimctl-claude**

## 1. Purpose

This document defines the architecture, configuration schema, and CLI orchestration strategy for running multiple parallel **Claude Code** (`llm-cli`) instances strictly against self-hosted **Ollama** and **vLLM** backends—without requiring any Anthropic account, cloud subscription, or external commercial API calls.

Specifically, the system is designed around three core operational goals:

* **Single shared `litellm` service:** Run **only one** `litellm` proxy service (`127.0.0.1:4000`) as the central routing gateway across all local and remote `ollama` and `vllm` endpoints.
* **Multiple independent `aimctl` invocations starting separate `claude` instances:** Allow you to run `aimctl claude start <instance> --model <model>` multiple times—in separate terminals, scripts, or workflows—so each invocation starts an isolated `claude` session with its own target model, state directory, and optional workspace while sharing the single `litellm` service.
* **First-class `~/.ssh/config` integration:** Reference remote hosts by their `~/.ssh/config` `Host` aliases (`ssh_host`) so connection parameters (`HostName`, `User`, `IdentityFile`, `ProxyJump`, `ControlMaster`) remain centralized in SSH configuration and `aimctl` can establish local port forwards automatically on the host.

---

## 2. System Architecture

The architecture keeps **one `litellm` gateway** running inside Docker while **host-managed SSH tunnels** (driven by `~/.ssh/config`) expose remote Ollama and vLLM services on `127.0.0.1:<local_port>`, reachable from `litellm` via `host.docker.internal`:

```mermaid
flowchart TD
    subgraph Host["Host System"]
        Repo["Git Repository\n(docker-compose.yml, .env)"]
        SSHConfig["~/.ssh/config + ssh-agent\n(Host aliases, IdentityFile, ControlMaster)"]
        subgraph UserConfig["~/.config/aimctl/"]
            Settings["settings.yaml\n(Endpoints with ssh_host & Model Catalog)"]
            Keys["keys.yaml (chmod 600)\n(Optional remote bearer tokens)"]
            GenConfig["litellm.generated.yaml\n(Runtime LiteLLM model_list)"]
            InstState["instances/<name>/claude/\n(Isolated per-instance Claude state)"]
        end
        AimctlA["aimctl claude start a --model host-gemma"]
        AimctlB["aimctl claude start b --model remote-vllm"]
        HostEngine["Host-Local Engine\n(e.g., Ollama :11434 or vLLM :8000)"]
        SSHTunnel["Host SSH Local Port Forward\n(127.0.0.1:local_port -> remote:remote_port)"]
    end

    subgraph Docker["Docker Compose Network (Single Shared Gateway)"]
        Ollama["ollama (optional profile)\n(Containerized local engine)"]
        LiteLLM["litellm (SINGLE shared service :4000)\n(Anthropic /v1/messages -> OpenAI/Ollama)"]
        CLI_A["aimctl-claude-a\nANTHROPIC_MODEL=host-gemma\nMounted: instances/a/claude"]
        CLI_B["aimctl-claude-b\nANTHROPIC_MODEL=remote-vllm\nMounted: instances/b/claude"]
    end

    subgraph Remote["Remote Infrastructure (Defined in ~/.ssh/config)"]
        RemoteVLLM["Remote vLLM Server\n(127.0.0.1:8000 on remote host)"]
        RemoteOllama["Remote Ollama Server\n(127.0.0.1:11434 on remote host)"]
    end

    Settings --> AimctlA
    Settings --> AimctlB
    SSHConfig -->|ssh -G & multiplexed tunnel| SSHTunnel
    Keys --> AimctlA
    AimctlA -->|Renders config & opens tunnels| GenConfig
    GenConfig -->|Mounted read-only| LiteLLM
    InstState -->|Mounted per instance| CLI_A
    InstState -->|Mounted per instance| CLI_B
    Repo --> Docker

    AimctlA -->|Spawns container 'a'| CLI_A
    AimctlB -->|Spawns container 'b'| CLI_B

    CLI_A -->|ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN| LiteLLM
    CLI_B -->|ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN| LiteLLM

    LiteLLM <-->|docker network| Ollama
    LiteLLM <-->|host.docker.internal:port| HostEngine
    LiteLLM <-->|host.docker.internal:local_port| SSHTunnel
    SSHTunnel <-->|Encrypted SSH tunnel| RemoteVLLM
    SSHTunnel <-->|Encrypted SSH tunnel| RemoteOllama

```

### Core Components

* **`ollama` (Optional Docker Profile):** Runs a containerized Ollama server only when at least one configured model targets `location: docker`. Automatically skipped when all models run natively on the host or on remote servers.
* **`litellm` (Single Shared Gateway):** Bound to `127.0.0.1:4000`. Serves an Anthropic-compatible `/v1/messages` endpoint and translates requests into `ollama_chat/<model>` or `hosted_vllm/<model>` upstream calls. Only one `litellm` service runs for the stack.
* **`llm-cli` (Separate Container per `aimctl` Invocation):** Stateless container image packaging the Claude Code CLI (`claude`). Each separate `aimctl claude start <instance>` invocation launches a distinct container (`aimctl-claude-<instance>`) with its own model environment variables, mounted `~/.claude` directory, and optional workspace path.
* **Host SSH Tunnel Manager (`aimctl`):** Resolves `ssh_host` aliases via `ssh -G <ssh_host>` on the host and opens local port forwards (`127.0.0.1:<local_port> -> 127.0.0.1:<remote_port>`) so remote services bound strictly to loopback (`127.0.0.1`) on remote servers remain unreachable over raw LAN/WAN ports while accessible to `litellm` via `host.docker.internal:<local_port>`.

---

## 3. Docker Compose Specification

The stack uses **Docker Compose V2** (`docker compose`). `litellm` maps `host.docker.internal` to the host gateway so it can reach both native host daemons and host-side SSH tunnel ports across Linux and macOS. `~/.ssh` is never mounted into any container.

```yaml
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

  llm-cli:
    build:
      context: .
      dockerfile: Dockerfile.llm-cli
    environment:
      # Route Claude Code strictly to the single shared LiteLLM proxy (no trailing /v1)
      - ANTHROPIC_BASE_URL=http://litellm:4000
      # Authenticate via Bearer token to bypass claude.ai OAuth login prompts
      - ANTHROPIC_AUTH_TOKEN=sk-aimctl-local-proxy
      # Override primary model AND internal background/subagent model tiers per instance
      - ANTHROPIC_MODEL=${LLM_MODEL}
      - CLAUDE_CODE_SUBAGENT_MODEL=${LLM_MODEL}
      - ANTHROPIC_DEFAULT_HAIKU_MODEL=${LLM_MODEL}
      - ANTHROPIC_DEFAULT_SONNET_MODEL=${LLM_MODEL}
      - ANTHROPIC_DEFAULT_OPUS_MODEL=${LLM_MODEL}
      # Disable external telemetry and non-essential network traffic
      - CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
    volumes:
      - ${INSTANCE_WORKDIR:-.}:/workspace
      - ${INSTANCE_CLAUDE_DIR}:/root/.claude
    working_dir: /workspace
    depends_on:
      - litellm
    entrypoint: ["claude"]

```

### Container Build Specifications

* **`Dockerfile.litellm`:** Installs `litellm[proxy]` and required runtime dependencies.
* **`Dockerfile.llm-cli`:** Installs `@anthropic-ai/claude-code` on a slim Node.js base image and pre-seeds `/root/.claude.json` with `{"hasCompletedOnboarding": true}` so each spawned `claude` instance starts directly without interactive onboarding prompts:

```dockerfile
FROM node:22-slim

RUN npm install -g @anthropic-ai/claude-code

RUN mkdir -p /root/.claude && \
    echo '{"hasCompletedOnboarding": true}' > /root/.claude.json

WORKDIR /workspace
ENTRYPOINT ["claude"]

```

---

## 4. Configuration Files & Translation

### 4.1 `~/.ssh/config` (Remote Host Definitions)

Remote inference hosts are defined once in `~/.ssh/config` using standard SSH aliases, passphrase-protected keys managed by `ssh-agent`, and `ControlMaster` multiplexing:

```ssh-config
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

```

### 4.2 `~/.config/aimctl/settings.yaml` (Endpoints + Models)

Remote endpoints reference `ssh_host` (matching a `Host` alias in `~/.ssh/config`) along with `remote_port` and `local_port`. Direct HTTP/HTTPS endpoints without SSH tunneling remain supported via `api_base`:

```yaml
models_path: ~/.cache/aimctl/ollama_models

endpoints:
  # 1. Containerized Ollama managed by Docker Compose
  docker-ollama:
    type: ollama
    location: docker          # Resolves to http://ollama:11434

  # 2. Native Ollama running directly on the local host
  host-ollama:
    type: ollama
    location: host            # Resolves to http://host.docker.internal:11434
    port: 11434

  # 3. Remote Ollama instance accessed via ~/.ssh/config alias 'gpu-box'
  gpu-box-ollama:
    type: ollama
    location: remote
    ssh_host: gpu-box         # Must exist in ~/.ssh/config
    remote_port: 11434
    local_port: 11435         # Forwarded to 127.0.0.1:11435 on host

  # 4. Local vLLM server running directly on the host
  host-vllm:
    type: vllm
    location: host            # Resolves to http://host.docker.internal:8000/v1
    port: 8000

  # 5. Remote vLLM server accessed via ~/.ssh/config alias 'hpc-vllm'
  hpc-vllm:
    type: vllm
    location: remote
    ssh_host: hpc-vllm        # Must exist in ~/.ssh/config
    remote_port: 8000
    local_port: 18000         # Forwarded to 127.0.0.1:18000 on host
    key_ref: hpc_vllm         # Optional reference into keys.yaml

  # 6. Direct remote HTTP/HTTPS endpoint without SSH tunnel (optional)
  direct-vllm:
    type: vllm
    location: remote
    api_base: https://vllm.example.org/v1
    key_ref: hpc_vllm

models:
  - name: local-llama
    endpoint: docker-ollama
    model: llama3.2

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

```

### 4.3 `~/.config/aimctl/keys.yaml` (Optional Secrets — `chmod 600`)

Contains only optional bearer tokens for protected remote vLLM or reverse-proxied Ollama endpoints. No commercial API keys or SSH passwords are stored here:

```yaml
# Leave empty if all Ollama/vLLM endpoints are unauthenticated on localhost/SSH tunnels
hpc_vllm:
  api_key: "YOUR_REMOTE_VLLM_BEARER_TOKEN" # pragma: allowlist secret

```

### 4.4 Translation Rules (`settings.yaml` + `~/.ssh/config` → `litellm.generated.yaml`)

When `aimctl litellm start` generates `~/.config/aimctl/litellm.generated.yaml` (`chmod 600`), it validates each `ssh_host` via `ssh -G <ssh_host>`, opens any required local SSH port forwards on `127.0.0.1:<local_port>`, resolves `~` paths via `Path.expanduser().resolve()`, and applies the following mapping rules:

| Endpoint `type` | Endpoint `location` | Transport | Resolved `api_base` | LiteLLM `model` Prefix | `api_key` Behavior |
| --- | --- | --- | --- | --- | --- |
| `ollama` | `docker` | Docker network | `http://ollama:11434` | `ollama_chat/<model>` | Omitted unless `key_ref` is set |
| `ollama` | `host` | Host gateway | `[http://host.docker.internal](http://host.docker.internal):<port>` | `ollama_chat/<model>` | Omitted unless `key_ref` is set |
| `ollama` | `remote` (`ssh_host`) | Host SSH tunnel | `[http://host.docker.internal](http://host.docker.internal):<local_port>` | `ollama_chat/<model>` | Resolved from `key_ref` if present |
| `ollama` | `remote` (`api_base`) | Direct HTTP(S) | `<api_base>` (without `/v1`) | `ollama_chat/<model>` | Resolved from `key_ref` if present |
| `vllm` | `host` | Host gateway | `[http://host.docker.internal](http://host.docker.internal):<port>/v1` | `hosted_vllm/<model>` | `"none"` (or resolved from `key_ref`) |
| `vllm` | `remote` (`ssh_host`) | Host SSH tunnel | `[http://host.docker.internal](http://host.docker.internal):<local_port>/v1` | `hosted_vllm/<model>` | Resolved from `key_ref` (defaults to `"none"`) |
| `vllm` | `remote` (`api_base`) | Direct HTTP(S) | `<api_base>` (ensuring `/v1`) | `hosted_vllm/<model>` | Resolved from `key_ref` (defaults to `"none"`) |

#### Example Generated `litellm.generated.yaml`

```yaml
model_list:
  - model_name: host-gemma
    litellm_params:
      model: ollama_chat/gemma4:26b
      api_base: http://host.docker.internal:11434
      timeout: 300

  - model_name: lan-qwen
    litellm_params:
      model: ollama_chat/qwen2.5-coder:32b
      api_base: http://host.docker.internal:11435
      timeout: 300

  - model_name: remote-vllm
    litellm_params:
      model: hosted_vllm/google/gemma-4-31B-it
      api_base: http://host.docker.internal:18000/v1
      api_key: "YOUR_REMOTE_VLLM_BEARER_TOKEN" # pragma: allowlist secret
      timeout: 300

```

---

## 5. CLI Interface & Parallel Execution Flow

### 5.1 `aimctl` Command Reference

| Command | Underlying Action | Description |
| --- | --- | --- |
| `aimctl litellm start` | Validates `~/.ssh/config` aliases, opens SSH tunnels, renders `litellm.generated.yaml` (`0600`), and runs `docker compose [--profile docker-ollama] up -d --build litellm` | Starts the **single** `litellm` gateway (and optional `docker-ollama`) and waits for `/health/liveliness`. |
| `aimctl litellm stop` | Stops Compose services and closes managed SSH ControlMaster tunnels (`ssh -O exit <ssh_host>`) | Cleanly shuts down the shared gateway and background SSH port forwards. |
| `aimctl litellm check` | Verifies SSH tunnel sockets plus `<api_base>/api/tags` (Ollama) and `<api_base>/models` (vLLM) | Confirms every local and SSH-tunneled endpoint is reachable and serving its declared model before launching workers. |
| `aimctl litellm list` | `GET [http://127.0.0.1:4000/v1/models](http://127.0.0.1:4000/v1/models)` | Displays registered model aliases alongside endpoint `type` (`ollama`/`vllm`), `location`, and `ssh_host`. |
| `aimctl litellm pull <model>` | `docker compose --profile docker-ollama exec ollama ollama pull <model>` | Pre-fetches model weights into `OLLAMA_MODELS_PATH` for `docker-ollama` deployments. |
| `aimctl claude start <instance> --model <model> [--workdir <dir>]` | `docker compose run --rm [-T] --name aimctl-claude-<instance> ... llm-cli` | Starts a separate, isolated `claude` container bound to `<model>` against the single running `litellm` service. |

*Note:* Both `--model` and `-model` are accepted as flags for `aimctl claude start`.

### 5.2 Host SSH Tunnel Lifecycle

1. **Alias validation:** Before opening a tunnel, `aimctl` executes `ssh -G <ssh_host>` to verify that `<ssh_host>` resolves to an explicit `Host` entry in `~/.ssh/config` (failing fast if `hostname` falls back unresolved).
2. **Non-interactive tunnel creation:** `aimctl` opens each port forward on the host loopback interface using `ssh-agent` credentials (`BatchMode=yes` so background commands never hang on passphrase prompts):
```bash
ssh -f -N -o BatchMode=yes -o ExitOnForwardFailure=yes \
    -L 127.0.0.1:<local_port>:127.0.0.1:<remote_port> <ssh_host>

```


3. **Container bridging:** Because the tunnel binds to `127.0.0.1:<local_port>` on the host (or `0.0.0.0:<local_port>` on Docker bridge interfaces when required by Linux rootless/firewall rules), `litellm` inside Docker reaches it at `[http://host.docker.internal](http://host.docker.internal):<local_port>` without exposing the port to external network interfaces.

### 5.3 Multiple `aimctl` Invocations & Per-Instance Isolation

Each separate `aimctl claude start <instance> --model <model>` call targets the **same** running `litellm` service while isolating the `claude` container itself across four dimensions:

1. **Unique container name:** `--name aimctl-claude-<instance>` prevents Docker naming conflicts when multiple `aimctl` processes run simultaneously.
2. **Dedicated Claude config directory:** Creates `~/.config/aimctl/instances/<instance>/claude` and mounts it to `/root/.claude`, isolating session history, locks, and cache per instance.
3. **Complete subagent model binding:** Sets `ANTHROPIC_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL`, and `ANTHROPIC_DEFAULT_{HAIKU,SONNET,OPUS}_MODEL` all to `<model>` so background indexing and subagents never request unconfigured Anthropic model IDs.
4. **Optional workspace isolation:** Accepts `--workdir <path>` (such as separate repositories or Git worktrees) so concurrent agents do not overwrite each other's file edits.

#### Parallel Usage Example

```bash
# 1. Start the single shared LiteLLM gateway and open ~/.ssh/config tunnels once
aimctl litellm start
aimctl litellm check

# 2. Separate invocation #1: starts 'claude' for instance 'a' using local Ollama
aimctl claude start a --model host-gemma --workdir ~/repo-a

# 3. Separate invocation #2: starts 'claude' for instance 'b' using SSH-tunneled remote vLLM
aimctl claude start b --model remote-vllm --workdir ~/repo-b

# 4. Separate invocation #3: starts 'claude' for instance 'c' in headless mode
aimctl claude start c --model lan-qwen -p "Summarize src/main.py"

```

---

## 6. Backend Tuning & Security Considerations

### 6.1 Ollama & vLLM Requirements for Claude Code

* **Minimum context window (32k+ tokens):** Claude Code sends large system prompts and tool schemas on every turn. Configure Ollama (`num_ctx >= 32768`) and vLLM (`--max-model-len >= 32768`) accordingly; default 4k–8k context windows truncate tool definitions.
* **Tool-calling capable models:** Select instruction-tuned models with strong native function/tool-calling support (e.g., `gemma4`, `qwen2.5-coder`, `qwen3-coder`, `gpt-oss-120b`).
* **Parallel request handling:** Because all `claude` instances route through the single `litellm` proxy to your Ollama/vLLM backends, set `OLLAMA_NUM_PARALLEL=2` (or higher) and `OLLAMA_MAX_LOADED_MODELS=2` on local Ollama hosts so concurrent turns queue cleanly without thrashing model weights. vLLM handles concurrent sessions natively via continuous batching.

### 6.2 Security Posture

* **SSH key hygiene & container isolation:** Private SSH keys (`~/.ssh`) are never mounted into Docker containers. All SSH tunnels run on the host using passphrase-protected keys loaded into `ssh-agent` (`BatchMode=yes`).
* **Loopback-only remote service binding:** Because `aimctl` tunnels to `127.0.0.1:<remote_port>` over SSH, remote Ollama (`11434`) and vLLM (`8000`) servers can bind strictly to `127.0.0.1` on the remote host without exposing unauthenticated inference ports to the network.
* **Zero external cloud dependency:** With `ANTHROPIC_BASE_URL=http://litellm:4000`, `ANTHROPIC_AUTH_TOKEN` set, and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, all prompts, code context, and tool outputs remain strictly within your controlled infrastructure.
* **Zero secrets in Git or `.env`:** Optional remote bearer tokens reside exclusively in `~/.config/aimctl/keys.yaml` and `~/.config/aimctl/litellm.generated.yaml` (`chmod 600`). The repository `.env` holds only non-sensitive resolved paths (`OLLAMA_MODELS_PATH`, `LITELLM_CONFIG_PATH`).
* **Localhost-only proxy binding:** LiteLLM binds strictly to `127.0.0.1:4000:4000`.

---

*Document version:* 1.6

*Last reviewed:* 2026-12-09
