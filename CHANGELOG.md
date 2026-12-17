# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-17

### Added
- `.env` parser with support for comments, `export`, quoted and multi-line values,
  escape sequences, inline comments, duplicate detection and schema annotations
  (`@type`, `@required`, `@optional`, `@choices`, `@pattern`).
- `envguard check`: compare `.env` against `.env.example` (`--strict`, `--allow-empty`, `--json`).
- `envguard diff`: compare two env files with values masked by default (`--show-values`, `--json`).
- `envguard sync`: generate or update `.env.example` with safe placeholders (`--dry-run`, `--output`, `--prune`).
- `envguard scan`: detect leaked secrets in files, directories or `--staged` git changes,
  honouring `.gitignore` and `# envguard:ignore` suppressions.
- pre-commit hooks `envguard-check` and `envguard-scan`.

[Unreleased]: https://github.com/Mahoro-Kano/envguard/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Mahoro-Kano/envguard/releases/tag/v0.1.0
