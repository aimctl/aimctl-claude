.PHONY: install check list install-precommit precommit uv-venv direnv setup install-py pipx-deploy pipx-reinstall deploy clean test

install:
	# Install the package in editable mode using uv. This works both in a uv
	# virtual environment (if one is active) and in the system environment.
	uv pip install --break-system-packages -e .

# ---------------------------------------------------------------------------
# Local developer installer – installs aimctl into $HOME/AIMCTL and provides a
# wrapper script. Useful for re‑using the CLI across unrelated directories.
# ---------------------------------------------------------------------------
install-local:
	@bash ./install_local.sh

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

# Define target Python version for development and deployment
PYTHON_VERSION := 3.15.3
# Resolve interpreter path using uv if available, otherwise fallback to a known system interpreter.
# The system installation `/usr/local/bin/python3.15` provides Python 3.15.3 on this host.
PYTHON_INTERPRETER := $(shell uv python find $(PYTHON_VERSION) 2>/dev/null || echo /usr/local/bin/python$(PYTHON_VERSION))

# Create a uv-managed virtual environment using Python $(PYTHON_VERSION) in the current
# directory. The environment will be placed in a standard `.venv` directory so
# that tools like `direnv` and `uv run` can locate it automatically.
uv-venv:
	@echo "Creating uv virtual environment with Python $(PYTHON_VERSION) (including seed packages)..."
	uv venv .venv --python=$(PYTHON_INTERPRETER) --seed --allow-existing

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

# Install the specified Python version via uv (if not already installed)
install-py:
	@echo "Installing Python $(PYTHON_VERSION) via uv..."
	uv python install $(PYTHON_VERSION)

# Deploy the CLI using pipx with the defined Python interpreter
pipx-deploy:
	@echo "Deploying aimctl-claude via pipx using Python $(PYTHON_VERSION)..."
	# Ensure interpreter path is resolved (in case uv environment changed)
	$(eval PYTHON_INTERPRETER := $(shell uv python find $(PYTHON_VERSION) 2>/dev/null || echo /usr/local/bin/python$(PYTHON_VERSION)))
	pipx install --python "$(PYTHON_INTERPRETER)" .
pipx-reinstall:
	@echo "Reinstalling aimctl-claude via pipx using Python $(PYTHON_VERSION)..."
	$(eval PYTHON_INTERPRETER := $(shell uv python find $(PYTHON_VERSION) 2>/dev/null || echo /usr/local/bin/python$(PYTHON_VERSION)))
	# Uninstall the existing pipx installation (if any). The --quiet flag suppresses error output when the package is not installed.
	-pipx uninstall aimctl-claude --quiet || true
	# Reinstall the CLI using pipx with the resolved interpreter. The --force flag ensures a fresh install.
	pipx install --force --python "$(PYTHON_INTERPRETER)" .

# ---------------------------------------------------------------------------
# Deploy the CLI globally via pipx. If already installed, reinstall it.
# ---------------------------------------------------------------------------
deploy:
	@# Detect an existing installation by checking for the pipx virtual environment
	@# directory. This avoids relying on `pipx list`, which can exit with a non‑zero
	@# status when metadata is missing.
	@if [ -d "$(HOME)/.local/pipx/venvs/aimctl-claude" ]; then \
		$(MAKE) pipx-reinstall; \
	else \
		$(MAKE) pipx-deploy; \
	fi


check:
	aimctl litellm check

list:
	aimctl litellm list

# ---------------------------------------------------------------------------
# Run the test suite using pytest. The target ensures a virtual environment
# exists (via ``uv-venv``) before executing the tests. ``.venv/bin/pytest`` is
# used to guarantee that the test run uses the project's isolated environment.
# ---------------------------------------------------------------------------
test: uv-venv
	# Run pytest in quiet mode, exiting with the appropriate status code.
	.venv/bin/pytest -q

# ---------------------------------------------------------------------------
# Clean up development artefacts and build output
# ---------------------------------------------------------------------------
clean:
	@echo "Removing virtual environment, build artefacts, and caches..."
	# Remove the uv-managed virtual environment (if you want to keep it, just delete this line)
	rm -rf .venv
	# Remove build artefacts generated by setuptools / build
	rm -rf build dist *.egg-info
	# Remove pytest caches
	rm -rf .pytest_cache .pytest_cache/*
	# Remove ruff cache
	rm -rf .ruff_cache .ruff_cache/*
	# Remove mypy cache
	rm -rf .mypy_cache .mypy_cache/*
	# Remove coverage files
	rm -f .coverage .coverage.*
	# Remove html coverage reports
	rm -rf htmlcov
	# Remove tox / nox artefacts
	rm -rf .tox .nox
	# Remove generic caches and temporary files
	rm -rf .cache __pycache__ */__pycache__ *.pyc
