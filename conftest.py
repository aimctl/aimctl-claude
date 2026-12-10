"""Test configuration for the aimctl project.

This file ensures that the repository root (which contains the ``src``
directory) is added to ``sys.path`` before any test modules are imported.
It mitigates issues where the ``src`` package cannot be found when the test
runner changes the import search order.
"""

import os
import sys

# Determine the absolute path to the repository root (the directory containing
# this ``conftest.py``). Adding it to ``sys.path`` guarantees that imports such
# as ``src.aimctl.cli`` resolve correctly regardless of the working directory
# that pytest uses during collection.
REPO_ROOT = os.path.abspath(os.path.dirname(__file__))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
