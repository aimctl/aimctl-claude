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

## License

Specify your project's license here (e.g., MIT, Apache 2.0).
