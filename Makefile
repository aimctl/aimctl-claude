# Makefile for aimctl-claude project
# -------------------------------------------------
# This Makefile provides a convenient shortcut for running the pre‑commit
# checks defined in `.pre-commit-config.yaml`.
#
# Usage:
#   make precommit         # runs all configured pre‑commit hooks on the
#                            # repository's files (equivalent to
#                            # `pre-commit run --all-files`).
#   make install-precommit # installs the pre‑commit package via pip and
#                            # installs the git hook scripts.
#
# The `install-precommit` target is optional; you can also install the
# package manually (`pip install pre-commit`).

# Ensure that Make treats these targets as phony (not actual files).
.PHONY: precommit install-precommit scan-secrets

# Install the pre‑commit tool (via pip) and the local git hooks.
install-precommit:
	@echo "Installing pre‑commit..."
	@pip install pre-commit
	@pre-commit install

# Run the pre‑commit hooks against all files in the repository.
precommit: install-precommit
	@echo "Running pre‑commit hooks on all files..."
	@pre-commit run --all-files

# Run only the secret‑scanning pre‑commit hooks. This is useful for a quick
# audit without running the full suite of formatters/lintters.
scan-secrets: install-precommit
	@echo "Scanning for secrets..."
	@pre-commit run detect-aws-credentials --all-files
	@pre-commit run detect-private-key --all-files
	@pre-commit run detect-secrets --all-files
