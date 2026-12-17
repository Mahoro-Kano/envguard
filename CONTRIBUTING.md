# Contributing to envguard

Thanks for your interest in contributing! Bug reports, feature requests, docs and code are all welcome.

## Development setup

```bash
git clone https://github.com/Mahoro-Kano/envguard.git
cd envguard
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

envguard has **zero runtime dependencies** and supports Python 3.9+. Please do not add
third-party runtime dependencies.

## Running tests

```bash
python -m unittest discover -s tests -v
# or
python -m pytest -q
```

Try the CLI against the bundled fixtures:

```bash
cd examples
envguard check --env .env.sample --example .env.example
envguard diff .env.staging.sample .env.production.sample
envguard sync --env .env.production.sample --dry-run
envguard scan .
```

## Guidelines

- Add or update tests for every behaviour change.
- Keep output stable and machine-readable `--json` output backwards compatible within a minor version.
- When adding a secret-detection rule, include tests with **fake** credentials assembled at runtime
  (e.g. `"AKIA" + "..."`) so the repository itself never contains token-shaped strings.
- Update `CHANGELOG.md` under *Unreleased*.

## Pull requests

1. Fork the repo and create a branch: `git checkout -b fix/my-change`.
2. Make your change, run the tests.
3. Open a pull request describing the motivation and the change.
