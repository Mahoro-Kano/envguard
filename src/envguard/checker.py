"""Compare a `.env` file against `.env.example`."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional
from urllib.parse import urlparse

from .parser import SUPPORTED_TYPES, EnvFile, parse_file

ERROR = "error"
WARNING = "warning"

_TRUE = {"true", "1", "yes", "y", "on"}
_FALSE = {"false", "0", "no", "n", "off"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class Finding:
    level: str
    code: str
    key: Optional[str]
    message: str
    line: Optional[int] = None
    file: Optional[str] = None


@dataclass
class CheckResult:
    env_path: str
    example_path: str
    findings: List[Finding] = field(default_factory=list)
    keys_checked: int = 0

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.level == ERROR]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.level == WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": self.ok,
            "env": self.env_path,
            "example": self.example_path,
            "keys_checked": self.keys_checked,
            "summary": {"errors": len(self.errors), "warnings": len(self.warnings)},
            "findings": [asdict(f) for f in self.findings],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)


def validate_type(value: str, type_name: str) -> Optional[str]:
    """Return an error message if `value` does not match `type_name`, else None."""

    t = type_name.lower()
    v = value.strip()
    if t in ("str", "string", "path"):
        return None
    if t in ("int", "integer"):
        try:
            int(v, 10)
        except ValueError:
            return "expected an integer"
        return None
    if t in ("float", "number"):
        try:
            float(v)
        except ValueError:
            return "expected a number"
        return None
    if t in ("bool", "boolean"):
        if v.lower() not in _TRUE | _FALSE:
            return "expected a boolean (true/false/1/0/yes/no/on/off)"
        return None
    if t == "port":
        try:
            port = int(v, 10)
        except ValueError:
            return "expected a port number"
        if not 1 <= port <= 65535:
            return "port must be between 1 and 65535"
        return None
    if t == "url":
        parsed = urlparse(v)
        if not parsed.scheme or not (parsed.netloc or parsed.path):
            return "expected a URL with a scheme (e.g. https://example.com)"
        if " " in v:
            return "expected a URL without spaces"
        return None
    if t == "email":
        if not _EMAIL_RE.match(v):
            return "expected an email address"
        return None
    if t == "json":
        try:
            json.loads(v)
        except ValueError:
            return "expected valid JSON"
        return None
    if t == "list":
        return None
    return None


def check(
    env_path: str = ".env",
    example_path: str = ".env.example",
    strict: bool = False,
    allow_empty: bool = False,
) -> CheckResult:
    """Check `env_path` against the schema described by `example_path`."""

    result = CheckResult(env_path=env_path, example_path=example_path)
    env = parse_file(env_path)
    example = parse_file(example_path)

    for issue in example.issues:
        result.findings.append(
            Finding(WARNING, "parse-issue", None, issue.message, issue.line, example_path)
        )
    for issue in env.issues:
        result.findings.append(Finding(ERROR, "parse-issue", None, issue.message, issue.line, env_path))

    for key, lines in env.duplicates.items():
        result.findings.append(
            Finding(
                ERROR,
                "duplicate-key",
                key,
                "%s is defined %d times (lines %s)" % (key, len(lines), ", ".join(map(str, lines))),
                lines[-1],
                env_path,
            )
        )
    for key, lines in example.duplicates.items():
        result.findings.append(
            Finding(
                WARNING,
                "duplicate-key-example",
                key,
                "%s is defined %d times in %s (lines %s)"
                % (key, len(lines), example_path, ", ".join(map(str, lines))),
                lines[-1],
                example_path,
            )
        )

    env_values = env.values
    env_entries = env.first_entries
    example_entries = example.first_entries
    result.keys_checked = len(example_entries)

    for key, ex in example_entries.items():
        ann = ex.annotation
        required = True if ann.required is None else ann.required
        if ann.type and ann.type not in SUPPORTED_TYPES:
            result.findings.append(
                Finding(
                    WARNING,
                    "unknown-type",
                    key,
                    "unknown @type=%s for %s (known: %s)" % (ann.type, key, ", ".join(SUPPORTED_TYPES)),
                    ex.line,
                    example_path,
                )
            )
        if key not in env_values:
            if required:
                result.findings.append(
                    Finding(ERROR, "missing-key", key, "%s is required but missing from %s" % (key, env_path), ex.line, example_path)
                )
            continue
        value = env_values[key]
        line = env_entries[key].line
        if value.strip() == "":
            if required and not allow_empty:
                result.findings.append(
                    Finding(ERROR, "empty-value", key, "%s is required but empty" % key, line, env_path)
                )
            continue
        if ann.type:
            problem = validate_type(value, ann.type)
            if problem:
                result.findings.append(
                    Finding(
                        ERROR,
                        "type-mismatch",
                        key,
                        "%s: %s (@type=%s), got %r" % (key, problem, ann.type, value),
                        line,
                        env_path,
                    )
                )
        if ann.choices and value not in ann.choices:
            result.findings.append(
                Finding(
                    ERROR,
                    "invalid-choice",
                    key,
                    "%s must be one of %s, got %r" % (key, ", ".join(ann.choices), value),
                    line,
                    env_path,
                )
            )
        if ann.pattern:
            try:
                if re.search(ann.pattern, value) is None:
                    result.findings.append(
                        Finding(
                            ERROR,
                            "pattern-mismatch",
                            key,
                            "%s does not match @pattern=%s" % (key, ann.pattern),
                            line,
                            env_path,
                        )
                    )
            except re.error as exc:
                result.findings.append(
                    Finding(WARNING, "invalid-pattern", key, "invalid @pattern for %s: %s" % (key, exc), ex.line, example_path)
                )

    extra_level = ERROR if strict else WARNING
    for key, entry in env_entries.items():
        if key not in example_entries:
            result.findings.append(
                Finding(
                    extra_level,
                    "extra-key",
                    key,
                    "%s is not documented in %s" % (key, example_path),
                    entry.line,
                    env_path,
                )
            )

    order = {ERROR: 0, WARNING: 1}
    result.findings.sort(key=lambda f: (order[f.level], f.file or "", f.line or 0))
    return result
