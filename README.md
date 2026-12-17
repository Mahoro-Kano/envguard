# envguard

**Keep your `.env` files in sync and your secrets out of git.**

[![CI](https://github.com/Mahoro-Kano/envguard/actions/workflows/ci.yml/badge.svg)](https://github.com/Mahoro-Kano/envguard/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://pre-commit.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

English | [简体中文](README_ZH.md)

Every team has the same `.env` problems: a teammate adds `REDIS_URL` and forgets to update
`.env.example`, `PORT=abc` crashes the app at boot, `.env.staging` and `.env.production`
drift apart, and someone pastes a real API key into a config file or a commit.
**envguard** catches all of these with four small commands — as a CLI, a pre-commit hook, or a CI step.

| Command | What it does |
| --- | --- |
| `envguard check` | Compare `.env` with `.env.example`: missing / empty / duplicate / undocumented keys and type mismatches |
| `envguard diff` | Diff two env files (e.g. staging vs production) with **values masked by default** |
| `envguard sync` | Generate or update `.env.example` from `.env`, replacing real secrets with safe placeholders |
| `envguard scan` | Find leaked secrets: AWS, GitHub, OpenAI, Anthropic, Stripe, Slack, private keys, DB passwords, high-entropy tokens |

- **Zero dependencies** — pure Python standard library, Python 3.9+.
- **Safe to share** — diffs and scan results never print full secret values unless you opt in.
- **CI friendly** — `--json` output and meaningful exit codes.
- **pre-commit ready** — ships `envguard-check` and `envguard-scan` hooks.

## Installation

```bash
pip install envguard          # once published on PyPI
# or straight from GitHub
pip install git+https://github.com/Mahoro-Kano/envguard.git
# or with pipx / uv for an isolated CLI
pipx install git+https://github.com/Mahoro-Kano/envguard.git
```

Or run it without installing:

```bash
git clone https://github.com/Mahoro-Kano/envguard.git
cd envguard
PYTHONPATH=src python -m envguard --help
```

## Quick start

The repository ships sample files in [`examples/`](examples/) so you can try everything right away:

```bash
cd examples
envguard check --env .env.sample --example .env.example
envguard diff .env.staging.sample .env.production.sample
envguard sync --env .env.production.sample --output .env.example.generated --dry-run
envguard scan .
```

## Usage

### `envguard check`

Compares your real `.env` against `.env.example`.

```console
$ envguard check --env .env.sample --example .env.example
envguard check  .env.sample vs .env.example
  error DB_POOL_SIZE: expected an integer (@type=int), got 'five'  (.env.sample:7)
  error STRIPE_SECRET_KEY is required but empty  (.env.sample:9)
  error PORT is defined 2 times (lines 4, 13)  (.env.sample:13)
  warn  LEGACY_FEATURE_FLAG is not documented in .env.example  (.env.sample:12)
FAILED 3 error(s), 1 warning(s)
$ echo $?
1
```

Detected problems:

| Code | Level | Meaning |
| --- | --- | --- |
| `missing-key` | error | Key documented in `.env.example` is absent from `.env` |
| `empty-value` | error | Required key is present but empty (disable with `--allow-empty`) |
| `duplicate-key` | error | Same key defined more than once in `.env` |
| `type-mismatch` | error | Value does not match the `@type` annotation |
| `invalid-choice` / `pattern-mismatch` | error | Value violates `@choices` / `@pattern` |
| `extra-key` | warning (error with `--strict`) | Key in `.env` is not documented in `.env.example` |
| `parse-issue` | error | Malformed line in `.env` |

Options: `--env PATH`, `--example PATH`, `--strict`, `--allow-empty`, `--json`, `-q/--quiet`.

#### Schema annotations in `.env.example`

Add annotations in the comment line directly above a key, or as an inline comment:

```dotenv
# @type=int @required
PORT=8000
# @type=url
DATABASE_URL=postgres://user:password@localhost:5432/app
# @type=bool @optional
DEBUG=false
ADMIN_EMAIL=  # @type=email @optional
# @choices=development|staging|production
APP_ENV=development
```

Supported `@type` values: `str`, `int`, `float`, `bool`, `port`, `url`, `email`, `json`, `list`, `path`.
Keys are **required by default**; mark optional ones with `@optional`.

### `envguard diff`

```console
$ envguard diff .env.staging.sample .env.production.sample
envguard diff  .env.staging.sample -> .env.production.sample  (values masked)
  ~ APP_ENV                       *** -> pr****on
  ~ PORT                          *** -> ***
  ~ DATABASE_URL                  post****/app -> post****/app
  ~ STRIPE_SECRET_KEY             sk_t****UMMY -> sk_l****UMMY
  ~ LOG_LEVEL                     *** -> ***
  + REDIS_URL                     redi****79/0
1 added, 0 removed, 5 changed, 1 unchanged
```

- `+` added (only in the right file), `-` removed (only in the left file), `~` changed.
- Values are masked (`sk_t****UMMY`, or `***` for short values) so the output is safe to paste into Slack, issues or pull requests.
- `--show-values` reveals raw values, `--show-unchanged` lists identical keys, `--exit-code` exits 1 if the files differ, `--json` for machines.

### `envguard sync`

```console
$ envguard sync --env .env.production.sample --output .env.example.generated --dry-run
--- /dev/null
+++ .env.example.generated
@@ -0,0 +1,7 @@
+APP_ENV=production
+DEBUG=false
+PORT=8080
+DATABASE_URL=postgres://prod_user:password@db.prod.internal:5432/app
+STRIPE_SECRET_KEY=
+REDIS_URL=redis://user:password@localhost:6379/0
+LOG_LEVEL=warning
  added:   APP_ENV, DEBUG, PORT, DATABASE_URL, STRIPE_SECRET_KEY, REDIS_URL, LOG_LEVEL
would create .env.example.generated  (dry run, nothing written)
```

- Preserves comments, annotations, blank lines and section ordering.
- When `.env.example` already exists, existing placeholders are kept and new keys are appended
  together with the comments that precede them in `.env`. Existing values that look like real
  secrets are replaced with safe placeholders.
- Smart placeholders: ports and booleans are kept, numbers are kept, URL credentials are replaced
  with `password`, public URLs become `https://example.com`, emails become `user@example.com`,
  and secrets (keys matching `SECRET`, `TOKEN`, `PASSWORD`, `API_KEY`, …) become empty.
- `--dry-run` / `-n` shows the diff without writing, `-o/--output` chooses the target,
  `--prune` removes keys that no longer exist in `.env`.

> Always review the generated `.env.example` before committing it — placeholder heuristics are
> helpful but cannot know your intent for every value.

### `envguard scan`

```console
$ envguard scan .
envguard scan  .
  HIGH   .env.production.sample:4:14  Database connection string with embedded password  [post...****]
         rule: database-url-password
  HIGH   .env.staging.sample:4:14  Database connection string with embedded password  [post...****]
         rule: database-url-password
FAILED 2 potential secret(s) found in 4 file(s)
If a finding is a false positive, add '# envguard:ignore' on the same or previous line.
$ echo $?
1
```

`envguard scan [PATHS...]` scans files or directories. `envguard scan --staged` scans the
**staged** content of files in git (what would actually be committed).

Built-in rules include:

- AWS access key IDs and secret access keys
- GitHub personal access tokens (classic and fine-grained), GitLab PATs
- OpenAI and Anthropic API keys
- Stripe secret / restricted keys
- Slack tokens and webhook URLs
- Google API keys, npm, PyPI, SendGrid and Twilio tokens
- Private key blocks (`-----BEGIN … PRIVATE KEY-----`)
- Database / broker URLs with embedded passwords (Postgres, MySQL, MongoDB, Redis, AMQP, …)
- High-entropy values assigned to secret-looking names (`api_key`, `token`, `password`, …)

Behaviour:

- Skips `.git`, `node_modules`, `__pycache__`, `.venv`, build output and binary files.
- Honours `.gitignore` (disable with `--no-gitignore`); `--exclude GLOB` skips extra paths.
- Suppress a false positive with `# envguard:ignore` on the same line or the line above.
- `--no-entropy` disables the entropy heuristic, `--entropy-threshold N` tunes it.
- Exit code `1` when findings exist, `0` otherwise; `--json` for CI.

## pre-commit

Add to your `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/Mahoro-Kano/envguard
    rev: v0.1.0
    hooks:
      - id: envguard-scan        # block commits that contain secrets
      - id: envguard-check       # make sure .env matches .env.example
        # .env is usually git-ignored, so run this hook manually or always:
        always_run: true
        stages: [manual, pre-commit]
```

Then `pre-commit install`.

## GitHub Actions

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- run: pip install git+https://github.com/Mahoro-Kano/envguard.git
- run: envguard scan .
- run: cp .env.example .env && envguard check   # example: validate the documented schema
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success / no problems |
| 1 | Problems found (`check` errors, `scan` findings, `diff --exit-code` differences) |
| 2 | Usage error or missing file |

Coloured output is enabled only on a TTY and is disabled by `NO_COLOR`, `TERM=dumb` or `--no-color`.

## Development

```bash
pip install -e ".[dev]"
python -m unittest discover -s tests -v
python -m pytest -q
```

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) © 2026 envguard contributors
