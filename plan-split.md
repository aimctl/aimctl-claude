# Plan: Splitting `src/aimctl/cli.py` into Modular Command Packages

## 1. Background & Motivation

The current `src/aimctl/cli.py` file holds **all** Click command definitions,
helper utilities, and logic for the `aimctl` command‑line interface. Over time it
has grown to several hundred lines, making it difficult to reason about, test,
and extend. A monolithic CLI also hinders parallel development – contributors
must touch the same file for unrelated commands, leading to merge conflicts.

Splitting the CLI into logical modules will:

* **Improve readability** – each module will focus on a single feature set.
* **Encourage separation of concerns** – shared utilities live in a common
  module, while command‑specific code stays close to the command definition.
* **Facilitate testing** – unit tests can import the sub‑module directly without
  pulling in unrelated parts of the CLI.
* **Simplify future extensions** – adding a new top‑level command will be a
  matter of creating a new file and registering it.

## 2. Current State Overview

`cli.py` contains:

* Top‑level Click group (`@click.group()` and `main`).
* Sub‑groups: `opencode`, `litellm` (with further sub‑commands like `models`,
  `test`, `export`, `init`, `start`, `stop`, `chat`, `parallel`).
* Utility functions: `ensure_config_files`, `resolve_endpoint_base_url`,
  logging helpers (`log_info`, `log_error`), and other small helpers.
* Direct imports of `json`, `urllib`, `subprocess`, `yaml`, `pydantic`
  models, etc.

## 3. Proposed New Structure

```
src/aimctl/
├─ __init__.py
├─ cli.py                # thin entry point that registers sub‑commands
├─ cli_base.py           # shared utilities (logging, config loading, etc.)
├─ cli_opencode.py       # commands under the `opencode` group
├─ cli_litellm.py        # commands under the `litellm` group
├─ cli_common.py         # common Click decorators/helpers (if needed)
└─ models.py             # unchanged – data models
```

### 3.1 `cli_base.py`
* Functions that are **common to multiple command groups**: `ensure_config_files`,
  `resolve_endpoint_base_url`, logging helpers, environment handling, etc.
* May also expose a Click `@click.group()` (the root group) that other modules
  can import and add sub‑commands to via `group.add_command`.

### 3.2 `cli_opencode.py`
* Contains the `opencode` Click group and all its commands (`list`, `run`,
  `stop`, `connect`, etc.).
* Imports utilities from `cli_base.py`.
* Ends with `opencode = click.group()(…)` and `opencode.add_command(... )`
  for each function, or declares the commands under `@opencode.command`.

### 3.3 `cli_litellm.py`
* Mirrors the `litellm` group and its sub‑commands (`models`, `test`, `export`,
  `init`, `start`, `stop`, `chat`, `parallel`).
* Uses the same utilities from `cli_base.py`.
* Will also expose a module‑level `litellm = click.group()` object.

### 3.4 `cli.py`
* Very small – imports the root group from `cli_base.py` and registers the two
  top‑level groups:

  ```python
  import click
  from .cli_base import cli_root
  from .cli_opencode import opencode
  from .cli_litellm import litellm

  @cli_root.command()
  def version():
      click.echo("aimctl version X.Y.Z")

  cli_root.add_command(opencode)
  cli_root.add_command(litellm)

  def main():
      cli_root()
  ```

* The entry point defined in `pyproject.toml` (`aimctl = "aimctl.cli:main"`) stays the
  same, so no downstream changes are required.

## 4. Implementation Steps

1. **Create `cli_base.py**
   * Move `ensure_config_files`, `resolve_endpoint_base_url`, `log_info`,
     `log_error`, and any other shared helpers.
   * Keep the top‑level `@click.group()` declaration – call it `cli_root`.
   * **Important:** `cli_base.py` must **not** import any of the sub‑modules
     (`cli_opencode.py`, `cli_litellm.py`). This prevents circular imports where
     the sub‑module imports helpers from `cli_base` while `cli_base` simultaneously
     imports the sub‑module. Restrict imports here to the standard library, pydantic
     models, and other core project modules only.
2. **Create `cli_opencode.py`**
   * Copy the `opencode` group definition and all its commands from the original
     file.
   * Adjust imports to reference utilities from `cli_base` (e.g., `from .cli_base
     import log_info`).
3. **Create `cli_litellm.py`**
   * Same as step 2 but for the `litellm` group and its sub‑commands.
   * Ensure the environment‑override (`AIMCTL_LITELLM_TEST_URL`) logic stays.
4. **Update `cli.py`**
   * Replace the large bulk of code with the thin orchestration described above.
   * Remove now‑redundant imports and keep only what is needed for registration.
5. **Update imports across the codebase**
   * Any module that imported `ensure_config_files` directly from
     `aimctl.cli` must be updated to import from `aimctl.cli_base`.
   * Verify that the tests import the public CLI entry point (`aimctl.cli`),
     which remains unchanged.
6. **Adjust `__all__` (optional)**
   * In `__init__.py` expose `main` only, or optionally expose the groups for
     external usage.
7. **Run the test suite**
   * `pytest -q` – all existing tests must pass.
   * Run MyPy (`mypy .`) – ensure no missing imports.
   * Run lint (`ruff .`) – fix any style issues introduced by the split.
8. **Update documentation**
   * README section that describes the CLI hierarchy should reference the new
     module organization (e.g., “Commands are defined in `cli_opencode.py` and
     `cli_litellm.py`)."
9. **Commit & push**
   * One commit per logical step is ideal, but for the purpose of this plan a
     single commit titled *"Split CLI into modular files"* will be created on
     branch `v4-split`.
10. **Open a Pull Request**
    * Target `main` from `v4-split` and request review.

## 9. Checklist (for developers staying on track)

Use the checkboxes below while working on the split.  Check a box when the
corresponding task is completed.  If you get stuck, the checklist makes it
easy to see exactly which step needs attention.

### Core refactor tasks
- [ ] **Create `cli_core.py`** (or keep the existing `cli_base.py`) and move all
  shared helpers (`ensure_config_files`, `resolve_endpoint_base_url`, logging
  helpers, constants, etc.).  Verify *no* import of `cli_opencode.py` or
  `cli_litellm.py` exists in this file.
- [ ] **Create `cli_opencode.py`** and migrate the entire `opencode` command group
  (including sub‑commands) into it.  Update imports to use the helpers from
  `cli_core.py`.
- [ ] **Create `cli_litellm.py`** and migrate the `litellm` command group and all
  its sub‑commands.  Keep the `AIMCTL_LITELLM_TEST_URL` environment‑override
  logic.
- [ ] **Update `cli.py`** to be a thin orchestration layer that imports the root
  group (or defines it locally) and registers `opencode` and `litellm`.
- [ ] **Update all internal imports** that previously pointed to
  `aimctl.cli` for helper functions.  They should now import from
  `aimctl.cli_core` (or `cli_base`).

### Verification & cleanup
- [ ] **Run the full test suite** (`pytest -q`) and confirm *all* tests pass.
- [ ] **Run MyPy** (`mypy src/aimctl`) and fix any missing‑import or type
  errors introduced by the split.
- [ ] **Run ruff** (`ruff src/aimctl`) and address any style warnings.
- [ ] **Update documentation** (README, any developer docs) to reflect the new
  module layout.

### Finalisation
- [ ] **Commit the changes** with a clear message (e.g., "Split CLI into modular
  files").
- [ ] **Push the branch** and open a Pull Request targeting `main`.


## 5. Testing Strategy

* **Unit tests** – existing tests already invoke the commands via click's
  `CliRunner`. They will continue to work because the entry point is unchanged.
* **Integration smoke tests** – the newly added `tests/smoke/*` files will still
  call the CLI via `python -m aimctl.cli`. No changes required.
* **Additional tests** – optional new tests that import `cli_opencode` and
  `cli_litellm` directly to ensure the groups register correctly.

## 6. Timeline (Estimated)

| Phase                     | Time |
|---------------------------|------|
| Create base module        | 0.5 h |
| Split `opencode` commands | 1 h   |
| Split `litellm` commands  | 1 h   |
| Adjust imports & docs      | 0.5 h |
| Run test suite & fix regressions | 0.5 h |
| Commit, push, PR          | 0.25 h |

*Total ≈ 4 hours* – well within a typical development session.

## 7. Risks & Mitigations

| Risk                               | Impact | Mitigation |
|------------------------------------|--------|------------|
| Forgetting to update a relative import in some module. | Test failures | Run the full test suite after each move; use `git grep` to locate old imports. |
| Name collision between utility functions and command names. | Runtime error | Keep utilities in `cli_base.py` and expose only intended symbols via `__all__`. |
| Circular import between `cli_base` and sub‑modules. | ImportError | Ensure `cli_base` does **not** import any of the sub‑modules; only the opposite direction. |

## 8. References

* Click documentation – *Creating groups and registering commands*: https://click.palletsprojects.com/en/8.1.x/advanced/#creating-command-groups
* PEP 8 – *Package and module design*: https://peps.python.org/pep-0008/#package-and-module-names
* Existing project structure for reference: the `src/aimctl` layout.

---

*Prepared for implementation on the `v4‑split` branch.*
