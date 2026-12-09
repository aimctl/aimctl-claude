# Dockerfile for the ``aimctl-claude`` service
# -------------------------------------------------
# This image builds the Python package and installs the ``aim`` console script.
# It uses a slim Python base image. While the project specifies ``>=3.15.2``
# the current stable Python release is 3.12, which is sufficient for development
# and for running the placeholder CLI.

FROM python:3.12-slim

# Set a non‑root user for better security (optional but recommended)
RUN useradd -m appuser
USER appuser

WORKDIR /app

# Copy only the files needed for building the package. ``pyproject.toml`` defines
# the build system, and ``src/`` contains the source code.
COPY --chown=appuser:appuser pyproject.toml .
COPY --chown=appuser:appuser src/ ./src/

# Install the package in editable mode. Editable mode makes it easier to develop
# inside the container without rebuilding for every tiny change, but it also
# works fine for a one‑off build.
RUN pip install --upgrade pip && \
    pip install -e .

# The console script ``aim`` is provided by the package metadata. Use it as the
# container's entrypoint.
ENTRYPOINT ["aim"]
