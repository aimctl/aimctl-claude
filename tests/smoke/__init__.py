"""Runtime integration tests for the ``aimctl`` command line interface.

These tests invoke the *installed* console script ``aimctl`` via a subprocess,
so they exercise the full entry‑point chain (module import, click registration,
environment handling, etc.). They live in a separate ``tests/runtime`` package
to keep them distinct from the fast unit / smoke tests.
"""
