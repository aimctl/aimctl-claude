# Development Test for `aimctl litellm start`

## Overview

This document provides a **hand‑on test** to verify that the `aimctl litellm`
commands work correctly regardless of the current working directory.  The
  9 | original bug caused the LiteLLM container to fail its health‑check when the
 10 | CLI was invoked from a path that did not contain the project source (e.g. a
 11 | global `pipx` install).  The fix makes Docker Compose run from the directory
 12 | that contains the discovered `docker‑compose.yml`, ensuring that relative
 13 | paths (volumes, build contexts, etc.) resolve correctly.
 14 | The CLI now determines the appropriate working directory for Docker Compose,
 15 | guaranteeing that the correct compose file is used even when a stray
 16 | `docker-compose.yml` exists elsewhere in the filesystem hierarchy.

The test confirms:

* The CLI can be run from any location – repository root, a sub‑directory, or a
  temporary folder such as `/tmp/aimctl-test`.
* The LiteLLM gateway starts, becomes healthy, and returns the expected
  `"I'm alive!"` response.
* The generated configuration file is correctly mounted inside the container.
* The environment variables `LITELLM_CONFIG_PATH`, `OLLAMA_MODELS_PATH` and
  `LITELLM_HOST_PORT` are automatically provided to Docker Compose.

## Purpose

The purpose of this test is to reproduce the original `LiteLLM did not become
healthy` error and verify that the applied fix resolves it.  After the fix the
test should pass **without any manual environment tweaks**.

## Prerequisites

* Docker >= 20.10 with Docker Compose v2 installed and running.
* The `aimctl` CLI installed either
  - from the current source checkout (`make install`), **or**
  - globally via `pipx` (see `make pipx-deploy`).
* The configuration files in `$HOME/.config/aimctl/` (`settings.yaml`,
  `keys.yaml`, `env`, `litellm.generated.yaml`). They can be created using
  `aimctl config init` or by copying the examples from `config.examples/`.
* **Optional** – environment variable overrides:
  | Variable               | Meaning                                            |
  |------------------------|----------------------------------------------------|
  | `AIMCTL_COMPOSE_FILE`  | Path to a custom `docker‑compose.yml` (overrides auto‑discovery). |
  | `LITELLM_HOST_PORT`    | Port on which the LiteLLM gateway should listen (default 4040). |
  | `OLLAMA_MODELS_PATH`   | Location of local Ollama model cache. |


## Test Steps

1. **Make sure any existing LiteLLM stack is stopped**

   ```bash
   aimctl litellm stop
   ```

2. **Create a temporary working directory** that is *outside* the project
   source tree and `cd` into it:

   ```bash
   mkdir -p /tmp/aimctl-test && cd /tmp/aimctl-test
   ```
64 | 3. **Run the start command** using the appropriate binary.  The command prints
65 |    the full `docker compose` invocation and the working directory it uses.  To
66 |    see the exact `docker compose` command and the cwd, enable Docker Compose
67 |    debug output by setting the environment variable `COMPOSE_DEBUG=1` before invoking:
68 |
69 |    ```bash
70 |    COMPOSE_DEBUG=1 aimctl litellm start
71 |    ```

   - If you are using the development install (the binary is located at
     `./.venv/bin/aimctl`):

     ```bash
      . .venv/bin/activate && aimctl litellm start
     ```

   - If you installed via **pipx** (binary is often in `~/.local/pipx/venvs/.../bin/aimctl`):

     ```bash
      ~/.local/pipx/venvs/aimctl-claude/bin/aimctl litellm start
     ```

   The command should print the configuration‑file status, build the
   `aimctl-litellm` image (or reuse the cached one) and finally output:

   ```
   LiteLLM gateway is running on http://127.0.0.1:4040
   ```

4. **Verify that the container started correctly**

   ```bash
   docker ps -a | grep aimctl-litellm-1
   ```

   The status should be `Up … (healthy)`.  If the container shows `Exited`
   or `Unhealthy`, stop the stack (step 7) and inspect the logs for further
   clues.

5. **Check the health endpoint** (the CLI waits for this, but we verify
   manually as well):

   ```bash
   curl -s http://127.0.0.1:4040/health/liveliness
   ```

   Expected output:

   ```json
   "I'm alive!"
   ```

6. **Inspect the container mounts** to ensure the generated config file is
   correctly bound.  The output must contain a bind mount with the source path
   pointing to `$HOME/.config/aimctl/litellm.generated.yaml`.

   ```bash
   docker inspect aimctl-litellm-1 \
       --format '{{json .Mounts}}' | jq
   ```

   Example of the expected JSON fragment:

   ```json
   [{
     "Type": "bind",
     "Source": "/Users/grey/.config/aimctl/litellm.generated.yaml",
     "Destination": "/config/litellm.generated.yaml",
     "Mode": "ro",
     "RW": false,
     "Propagation": "rprivate"
   }]
   ```

7. **Cleanup** – stop the LiteLLM stack and remove the temporary network:

   ```bash
   aimctl litellm stop
   ```

   This step is optional if you intend to keep the stack running for further
   manual testing, but it ensures a clean environment for CI runs.

## Expected Result

* The `aimctl litellm start` command exits with status `0`.
* Docker reports the container as **healthy**.
* The health check returns `"I'm alive!"`.
* The bind mount for `litellm.generated.yaml` is present.

If any of the above checks fail, the issue is not resolved.  Typical reasons
for a failure after the fix are:
149 | * The environment variable `LITELLM_CONFIG_PATH` is not set – this should be
150 |   automatically injected by `compose_base_args`.
151 | * Docker Compose was run from the wrong working directory, causing relative
152 |   paths in `docker-compose.yml` to be mis‑resolved.  The fix ensures that the
160 |   cwd is the directory that contains the discovered compose file (either the bundled file inside the package or a custom one supplied via `--compose‑file`).

## When it works

The command runs successfully from **any** directory – for example:

* The repository root `~/work/aimctl/aimctl-claude` (git branch `v5-claude`).
* A temporary folder such as `/tmp/aimctl-test`.
* Your home directory.

Below is a typical output when the fix is applied (truncated for brevity):


    ```text
Configuration files status:
  settings.yaml: /Users/grey/.config/aimctl/settings.yaml -> found
  keys.yaml: /Users/grey/.config/aimctl/keys.yaml -> found
  env (master key): /Users/grey/.config/aimctl/env -> found
  litellm.generated.yaml: /Users/grey/.config/aimctl/litellm.generated.yaml -> found
[+] Building 0.5s (9/9) FINISHED
 => [internal] load local bake definitions
 => => reading from stdin 578B
 => [internal] load build definition from Dockerfile.litellm
 => => transferring dockerfile: 322B
 => [internal] load metadata for docker.io/library/python:3.12-slim
 => [internal] load .dockerignore
 => => transferring context: 2B
 => [1/3] FROM docker.io/library/python:3.12-slim@sha256:5b6... (truncated)
 => CACHED [2/3] WORKDIR /app
 => CACHED [3/3] RUN pip install --no-cache-dir "litellm[proxy]>=1.50.0"
 => exporting to image
 => => exporting layers
 => => exporting manifest sha256:f59b4568dad8ae...
 => => exporting config sha256:0aebd53acbaec4c...
 => => naming to docker.io/library/aimctl-litellm:latest
 => => unpacking to docker.io/library/aimctl-litellm:latest
  [+] up 2/2
  ✔ Image aimctl-litellm       Built
  ✔ Container aimctl-litellm-1 Started
 LiteLLM gateway is running on http://127.0.0.1:4040
 Verifying upstream model availability...
 aimctl litellm start  0.45s user 0.23s system 10% cpu 6.561 total
 ```

The final line shows the overall execution time (`6.561` seconds) and confirms
that the process exited with status 0.  The same output is observed when the
command is executed from a completely unrelated directory (e.g.
`/tmp/aimctl-test`).

## Automating the Test (Optional)

The steps above can be wrapped in a small Bash script for CI purposes:

```bash
#!/usr/bin/env bash
set -euo pipefail

# Clean any previous stack
aimctl litellm stop || true

TMPDIR=$(mktemp -d)
cd "$TMPDIR"

# Start LiteLLM (adjust binary path if using pipx)
aimctl litellm start

# Verify health endpoint
if ! curl -s http://127.0.0.1:4040/health/liveliness | grep -q "I'm alive"; then
  echo "Health check failed"
  exit 1
fi

echo "✅ Test passed"
```

Running this script should complete without errors, confirming that the
`compose_cwd` fix works correctly.

### CI Integration Example (GitHub Actions)

```yaml
name: Verify aimctl litellm start
on: [push, pull_request]
jobs:
  litellm-test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Set up Python 3.15
        uses: actions/setup-python@v5
        with:
          python-version: '3.15'
      - name: Install dependencies
        run: |
          python -m venv .venv
          . .venv/bin/activate
          pip install -e .
      - name: Run lintellem start test
        env:
          HOME: ${{ runner.temp }}
        run: |
          . .venv/bin/activate
          ./tests/smoke/test_litellm_test_shell.py  # or use the script above
```

