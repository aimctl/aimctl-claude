"""Very basic runtime sanity check for the ``aimctl`` console script.

The test spawns the installed entry point (``aimctl``) as a separate process
and verifies that it prints its help message without error. Running the CLI
as a subprocess ensures that the command‑line integration – entry‑point loading,
environment handling, click registration – works in the same way a user would
experience it.
"""

import subprocess


def test_aimctl_help_exits_successfully():
    """Invoke ``aimctl --help`` via a subprocess and check the output.

    The console script should be available on ``PATH`` because the project is
    installed in the virtual‑env used by the test runner. The test asserts that
    the command exits with code 0 and that the word ``aimctl`` appears in the
    printed usage text.
    """
    result = subprocess.run(["aimctl", "--help"], capture_output=True, text=True)
    # Print the CompletedProcess representation so the caller can inspect stdout,
    # stderr and the return code when the test runs (useful for debugging).
    print(result)
    # The command must succeed.
    assert result.returncode == 0, f"aimctl exited with {result.returncode}: {result.stderr}"
    # The help text should contain the project name.
    assert "aimctl" in result.stdout.lower()
