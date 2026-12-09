# aimctl-claude

Welcome to **aimctl-claude**!

This repository is a Python development starter for the `aimctl-claude` project. It contains a minimal project structure with a `README.md` that explains the purpose of the repository and a `.gitignore` file tuned for typical Python development.

## Getting Started

1. **Clone the repository**:

   ```bash
   git clone https://github.com/aimctl/aimctl-claude.git
   cd aimctl-claude
   ```

2. **Create a virtual environment** (optional but recommended):

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate   # On Windows use `.venv\Scripts\activate`
   ```

3. **Install dependencies** (if any):

   ```bash
   pip install -r requirements.txt   # create this file when you have dependencies
   ```

4. **Start coding** – add your Python modules and scripts under this directory.

## Project Structure

```
aimctl-claude/
├── README.md          # This file
└── .gitignore         # Git ignore rules for Python development
```

## Development tools

The repository includes a `Makefile` that simplifies common development tasks.

### Available make targets

| Target | Description |
|--------|-------------|
| `install-precommit` | Installs the `pre-commit` Python package (via `pip`) and sets up the git hook scripts. |
| `precommit` | Runs all configured pre‑commit hooks (`black`, `isort`, `flake8`, `mypy`, …) on the entire code base. |
| `scan-secrets` | Executes only the secret‑scanning hooks (AWS credentials, private keys, high‑entropy strings) to quickly audit the repository for accidental secret exposure. |

**Typical workflow**

```bash
# Install pre‑commit tools (run once per environment)
make install-precommit

# Run the full suite of linters/formatters before committing changes
make precommit

# Run a quick secret scan (useful before pushes or releases)
make scan-secrets
```

You can also invoke the underlying commands directly (`pre-commit run --all-files`) if you prefer.

Feel free to expand this structure with additional directories such as `src/`, `tests/`, etc., as your project evolves.

## Running the CLI

Once the project is installed (for example, in editable mode):

```bash
pip install -e .
```

the console script **`aim`** becomes available. Running it simply prints a greeting:

```bash
aim
Hello world
```

This serves as a minimal placeholder for future functionality.

## Docker‑Compose deployment (Ollama model integration)

The repository now includes a **Docker Compose** setup that runs two services:

1. **Ollama** – a lightweight AI inference server that can serve a variety of
   locally hosted models (e.g., `llama2`, `phi`, etc.).
2. **aimctl‑claude** – the Python package you are developing, exposing the
   `aim` console script.

### Choose a model

Use the CLI to store the desired Ollama model name in a `.env` file:

```bash
aim ollama llama2   # replace "llama2" with the model you want
```

This creates a file `/.env` at the repository root containing:

```
OLLAMA_MODEL=llama2
```

### Start the containers

Run the Docker‑Compose stack (the `aim` service will wait for Ollama to become
healthy before starting):

```bash
aim run
```

The command internally invokes:

```bash
docker-compose up --build
```

You will see the Ollama service start on port **11434** and the `aim`
container print the placeholder greeting. In a real implementation you could
extend the `aim` CLI to call the Ollama HTTP API (e.g., `POST /api/chat`) using
the model name from the `OLLAMA_MODEL` environment variable.

### Stopping the stack

When you are finished, stop and remove the containers with:

```bash
docker-compose down
```

### Configuring the models storage location

The directory where Ollama stores downloaded models can be customized. By default
it uses `./ollama_models` relative to the repository root, but you can point it to
any location on your host filesystem. Set the desired path in `settings.yaml`
or use the CLI helper:

```bash
aim config set-models-path /absolute/or/relative/path/to/models
```

The command updates `settings.yaml` and writes the `OLLAMA_MODELS_PATH` variable
to the generated `.env` file. Docker‑Compose then mounts that host directory into
the Ollama container, allowing multiple `aimctl-claude` containers to share the
same model cache without re‑downloading models.

### Customising the behaviour

The `docker-compose.yml` file defines the services but does not automatically
pull the selected model. After the containers are up you can pull the model
inside the Ollama container (or from the host) with:

```bash
docker exec -it ollama ollama pull $OLLAMA_MODEL
```

Replace `$OLLAMA_MODEL` with the model you stored earlier (e.g., `llama2`).

Future enhancements could automate this step in the `aim run` command.

## Advanced Usage

### Running the `aim` CLI inside the Docker container

The `aim` console script is the entry‑point for the container built from the
local `Dockerfile`. If you need to execute a sub‑command directly inside the
container (for example, to test the model integration without starting the full
stack), you can use `docker-compose run`:

```bash
docker-compose run aim ollama llama2   # stores the model name and exits
docker-compose run aim config set-models-path /path/to/shared/models
```

These commands behave exactly as the local CLI equivalents because the container
shares the same source code via the image build.

### Model management

* **Pull a model** – after the stack is up, download the selected model into the
  shared cache:
  ```bash
  docker exec -it ollama ollama pull $OLLAMA_MODEL
  ```
* **Change the storage location** – update the path via the CLI (as described
  earlier) or edit `settings.yaml` manually. The new location will be mounted into
  the Ollama container on the next `aim run`.
* **Multiple containers** – because the model directory is mounted as a volume,
  you can start several `aimctl-claude` services that all reuse the same cached
  models without re‑downloading.

## Architecture Overview

```
+-------------------+      +--------------------+
|  aimctl‑claude    |      |  Ollama Service    |
|  (Python CLI)    |<---->|  (Model Server)    |
|  - `aim` entry   |  env |  - Serves models   |
|    script        | var  |  - Stores cache    |
|  - Config via    |      |  - Exposes 11434   |
|    `settings.yaml`|      +--------------------+
+-------------------+        ^          ^
           ^                 |          |
           |                 |          |
   Docker‑Compose orchestrates both services, sharing the model cache via a
   bind‑mount (`OLLAMA_MODELS_PATH`).
```

The CLI writes the selected model name (`OLLAMA_MODEL`) and the model cache path
(`OLLAMA_MODELS_PATH`) to a `.env` file which Docker‑Compose reads. This keeps the
configuration source‑controlled while allowing runtime overrides.

## Development & Testing

* **Pre‑commit hooks** – run `make install-precommit` once, then use `make
  precommit` to format, sort imports, lint, and type‑check the code.
* **Running tests** – if you add a test suite (e.g., using `pytest`), you can
  execute it inside the container to ensure the same environment:
  ```bash
  docker-compose run aim pytest
  ```
* **Contributing** – fork the repository, create a feature branch, and submit a
  pull request. The CI pipeline (when added) will run the pre‑commit checks
  automatically.

## License

Specify your project's license here (e.g., MIT, Apache 2.0).
