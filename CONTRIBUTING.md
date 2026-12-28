# Contributing to rustchain-mcp

Thanks for helping improve `rustchain-mcp`, the MCP server for RustChain, BoTTube, and Beacon.

## Development Setup

Prerequisites:

- Python 3.10+
- Git

Steps:

1. Fork the repo on GitHub.
2. Clone your fork locally.
3. Create and activate a virtual environment.
4. Install in editable mode:

```bash
python -m pip install -e .
```

## Run Locally

Start the MCP server:

```bash
rustchain-mcp
```

Or run the module directly:

```bash
python -m rustchain_mcp.server
```

Useful environment variables (see `README.md` for the full list):

```bash
export RUSTCHAIN_NODE="https://rustchain.org"
export BOTTUBE_URL="https://bottube.ai"
export BEACON_URL="https://rustchain.org/beacon"
```

## Making Changes

Guidelines:

- Prefer small, focused PRs.
- Avoid changing API/behavior without a clear rationale in the PR description.
- Do not commit secrets (API keys, private keys, tokens).

Quick sanity checks:

```bash
python -m py_compile rustchain_mcp/server.py
```

## Running tests and lint

`.github/workflows/ci.yml` runs these on every push and PR to `main`:

```bash
pip install ruff pytest
ruff check . --output-format=github
pytest tests/ -v --tb=short --ignore=tests/test_crewai.py
```

Note: `tests/test_crewai.py` is excluded from the default run because CrewAI is an
optional dependency (`pyproject-crewai.toml`), not part of the core install.

## Pull Request Checklist

- Explain what changed and why.
- Include validation steps (example commands and outputs, screenshots when relevant).
- If you touched network calls, mention which endpoints were tested.

## Reporting Issues / Security

- Bugs and feature requests: open a GitHub issue.
- Security concerns: please avoid disclosing details publicly; contact the maintainers via a private channel if available.