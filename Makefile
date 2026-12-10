.PHONY: install check list install-precommit precommit uv-venv direnv setup

install:
	# Install the package in editable mode using uv. This works both in a uv
	# virtual environment (if one is active) and in the system environment.
	uv pip install --break-system-packages -e .

# Install pre-commit hooks for the repository.
# This installs the `pre-commit` Python package (if not already installed) and
# configures the git hooks defined in `.pre-commit-config.yaml`.
install-precommit: uv-venv
	# Install `pre-commit` into the uv-managed virtual environment.
	# The `--python` flag points uv to the interpreter from the `.venv` we just created.
	uv pip install pre-commit --python .venv/bin/python3
	# Install the git hooks using the pre‑commit binary from the virtual environment.
	.venv/bin/pre-commit install

# Run all configured pre-commit hooks on the entire code base.
precommit: uv-venv
	# Run all pre‑commit hooks using the binary from the uv virtual environment.
	.venv/bin/pre-commit run --all-files

# ---------------------------------------------------------------------------
# Development environment helpers (uv + direnv)
# ---------------------------------------------------------------------------

# Create a uv-managed virtual environment using Python 3.15.2 in the current
# directory. The environment will be placed in a standard `.venv` directory so
# that tools like `direnv` and `uv run` can locate it automatically.
uv-venv:
	@echo "Creating uv virtual environment with Python 3.15.2 (including seed packages)..."
	uv venv .venv --python=python3.15 --seed --allow-existing

# Generate a `.envrc` that activates the newly created `.venv` by sourcing its
# activation script. This provides a zero‑maintenance, cd‑auto‑load experience
# using Direnv.
direnv:
	@echo "source .venv/bin/activate" > .envrc
	direnv allow

# Convenience target that creates the venv, writes the direnv configuration,
# and installs pre‑commit hooks. After running, simply `direnv allow` (which is
# also executed here) and the environment will be ready.
setup: uv-venv direnv install-precommit install
	@echo "Development environment ready. Use 'direnv allow' (already run) to load,"
	@echo "or source .venv/bin/activate manually."

check:
	aimctl litellm check

list:
	aimctl litellm list
