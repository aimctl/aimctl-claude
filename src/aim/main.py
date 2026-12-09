"""Entry point for the `aim` command.

When the `aim` console script is executed (installed via the ``[project.scripts]``
entry in ``pyproject.toml``), this module's :func:`main` function will be called.
It simply prints ``Hello world``.
"""

def main() -> None:
    """Print a friendly greeting.

    This is a placeholder implementation. In a real project you would replace
    this with the actual CLI logic.
    """
    print("Hello world")


if __name__ == "__main__":
    # Allow execution via ``python -m aim.main`` for convenience.
    main()
