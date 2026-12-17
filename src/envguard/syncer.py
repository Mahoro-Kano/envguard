"""Generate or update `.env.example` from `.env` without leaking secrets."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from .checker import validate_type
from .parser import EnvEntry, EnvFile, parse_file, parse_text

SECRET_NAME_RE = re.compile(
    r"(SECRET|TOKEN|PASSW|PASSWD|PWD|PRIVATE|CREDENTIAL|API_?KEY|ACCESS_?KEY|AUTH|"
    r"SIGNING|SALT|CERT|SESSION|COOKIE|DSN|_KEY$|^KEY$|LICENSE)",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(
    r"^(your[-_ ].*|<.*>|\$\{.*\}|\{\{.*\}\}|changeme|change[-_ ]me|placeholder|"
    r"example|xxx+|todo|replace[-_ ]?me|dummy|\*+|)$",
    re.IGNORECASE,
)
_BOOL = {"true", "false", "1", "0", "yes", "no", "on", "off"}
_SAFE_WORDS = {
    "development",
    "production",
    "staging",
    "test",
    "testing",
    "local",
    "localhost",
    "debug",
    "info",
    "warn",
    "warning",
    "error",
    "utf-8",
    "utf8",
    "en",
    "zh",
    "us-east-1",
}


def _looks_secret_value(value: str) -> bool:
    if len(value) < 16:
        return False
    classes = sum(
        bool(re.search(p, value)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]")
    )
    return classes >= 2 and " " not in value


def _existing_value_is_secret(entry: EnvEntry) -> bool:
    """Decide whether a value already present in .env.example looks like a real secret."""

    value = entry.value.strip()
    if not value or is_placeholder(value):
        return False
    if "://" in value:
        try:
            parts = urlsplit(value)
        except ValueError:
            return False
        pw = parts.password
        return bool(pw) and pw.lower() not in ("password", "pass", "pwd") and not is_placeholder(pw)
    if SECRET_NAME_RE.search(entry.key):
        return True
    if re.search(r"(?i)(secret|passw|token)", value):
        return True
    if "," in value:
        return placeholder_for(entry) == "" and not all(
            i.strip().lower() in _SAFE_WORDS or i.strip() in ("127.0.0.1", "*") for i in value.split(",")
        )
    return _looks_secret_value(value)


def is_placeholder(value: str) -> bool:
    return bool(PLACEHOLDER_RE.match(value.strip()))


def placeholder_for(entry: EnvEntry) -> str:
    """Choose a safe placeholder for `entry`."""

    key = entry.key
    value = entry.value.strip()
    ann_type = (entry.annotation.type or "").lower()
    upper = key.upper()

    if value and is_placeholder(value):
        return entry.raw_value or value

    secret_name = bool(SECRET_NAME_RE.search(key))

    if ann_type == "port" or upper.endswith("PORT"):
        if value.isdigit() and validate_type(value, "port") is None:
            return value
        return "8000"
    if ann_type in ("bool", "boolean") or value.lower() in ("true", "false", "yes", "no", "on", "off"):
        if value.lower() in _BOOL:
            return value.lower()
        return "false"
    if value == "":
        return ""

    # Connection URLs / URLs: strip credentials, keep harmless structure.
    if "://" in value:
        try:
            parts = urlsplit(value)
        except ValueError:
            return ""
        if parts.username or parts.password:
            host = parts.hostname or "localhost"
            if parts.port:
                host = "%s:%d" % (host, parts.port)
            user = parts.username or "user"
            netloc = "%s:password@%s" % (user, host)
            return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
        if secret_name:
            return ""
        if parts.scheme in ("http", "https", "ws", "wss"):
            host = parts.hostname or ""
            if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local"):
                return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
            return "%s://example.com" % parts.scheme
        return ""

    if secret_name:
        return ""
    if ann_type in ("int", "integer", "float", "number") or re.fullmatch(r"-?\d+(\.\d+)?", value):
        return value
    if ann_type == "email" or re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        return "user@example.com"
    if value.lower() in _SAFE_WORDS:
        return value
    if "," in value:
        # lists such as ALLOWED_HOSTS=localhost,127.0.0.1
        items = [i.strip() for i in value.split(",")]
        if all(i.lower() in _SAFE_WORDS or i in ("127.0.0.1", "*") for i in items):
            return value
    if value.startswith(("/", "./", "../")) and " " not in value and not _looks_secret_value(value):
        return value
    if _looks_secret_value(value) or re.search(r"(?i)(secret|passw|token)", value):
        return ""
    if " " in value and len(value) <= 64 and "@" not in value:
        return value
    if len(value) <= 32 and re.fullmatch(r"[A-Za-z0-9_.\-/]+", value):
        return value
    return ""


def _format_value(placeholder: str, entry: EnvEntry) -> str:
    if placeholder == "":
        return ""
    if entry.quote == "'" and "'" not in placeholder:
        return "'%s'" % placeholder
    needs_quote = (
        entry.quote == '"'
        or any(c in placeholder for c in " #\t")
        or placeholder != placeholder.strip()
    )
    if needs_quote:
        escaped = placeholder.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return '"%s"' % escaped
    return placeholder


@dataclass
class SyncResult:
    source: str
    output: str
    content: str
    previous: Optional[str]
    added: List[str] = field(default_factory=list)
    kept: List[str] = field(default_factory=list)
    stale: List[str] = field(default_factory=list)
    dry_run: bool = False
    written: bool = False

    @property
    def changed(self) -> bool:
        return self.previous != self.content

    def unified_diff(self) -> str:
        before = (self.previous or "").splitlines(keepends=True)
        after = self.content.splitlines(keepends=True)
        label_a = self.output if self.previous is not None else "/dev/null"
        return "".join(
            difflib.unified_diff(before, after, fromfile=label_a, tofile=self.output)
        )


def _render_new_entry(entry: EnvEntry, src_lines: List[str]) -> List[str]:
    prefix = "export " if entry.exported else ""
    line = "%s%s=%s" % (prefix, entry.key, _format_value(placeholder_for(entry), entry))
    if entry.inline_comment:
        line += " # " + entry.inline_comment
    return [line]


def sync(
    env_path: str = ".env",
    output: str = ".env.example",
    dry_run: bool = False,
    prune: bool = False,
) -> SyncResult:
    """Generate or update `output` from `env_path`.

    Existing comments, annotations and ordering in `output` are preserved.
    Keys missing from `output` are appended (with their comments from the
    source file).  Existing placeholder values in `output` are kept.
    """

    src = parse_file(env_path)
    out_path = Path(output)
    previous: Optional[str] = None
    existing: Optional[EnvFile] = None
    if out_path.exists():
        previous = out_path.read_bytes().decode("utf-8-sig", errors="replace")
        existing = parse_text(previous, path=output)

    src_entries = src.first_entries
    result = SyncResult(source=env_path, output=output, content="", previous=previous, dry_run=dry_run)

    if existing is None:
        lines: List[str] = []
        skip_until = 0
        for i, raw in enumerate(src.lines, start=1):
            if i <= skip_until:
                continue
            entry = next((e for e in src.entries if e.line == i), None)
            if entry is None:
                lines.append(raw)
                continue
            if entry.key in result.added:
                # duplicate in source: drop later occurrences
                skip_until = entry.end_line
                continue
            lines.extend(_render_new_entry(entry, src.lines))
            skip_until = entry.end_line
            result.added.append(entry.key)
        content = "\n".join(lines)
        if lines:
            content += "\n"
    else:
        lines = list(existing.lines)
        existing_keys = set(existing.first_entries)
        replacements: Dict[int, Optional[str]] = {}
        seen = set()
        for entry in existing.entries:
            if entry.key in seen:
                continue
            seen.add(entry.key)
            if entry.key not in src_entries:
                result.stale.append(entry.key)
                if prune:
                    for ln in range(entry.line, entry.end_line + 1):
                        replacements[ln] = None
                continue
            result.kept.append(entry.key)
            # Keep documented example values unless they look like real secrets.
            if not _existing_value_is_secret(entry):
                continue
            safe = placeholder_for(entry)
            if safe == entry.value:
                safe = placeholder_for(src_entries[entry.key])
            if safe == entry.value:
                continue
            prefix = "export " if entry.exported else ""
            new_line = "%s%s=%s" % (prefix, entry.key, _format_value(safe, entry))
            if entry.inline_comment:
                new_line += " # " + entry.inline_comment
            replacements[entry.line] = new_line
            for ln in range(entry.line + 1, entry.end_line + 1):
                replacements[ln] = None

        new_lines: List[str] = []
        for i, raw in enumerate(lines, start=1):
            if i in replacements:
                if replacements[i] is not None:
                    new_lines.append(replacements[i])  # type: ignore[arg-type]
                continue
            new_lines.append(raw)

        missing = [k for k in src_entries if k not in existing_keys]
        if missing:
            # Map source lines to entries for comment preservation.
            if new_lines and new_lines[-1].strip():
                new_lines.append("")
            src_line_entry = {e.line: e for e in src.entries}
            consumed_comment: List[str] = []
            i = 1
            while i <= len(src.lines):
                raw = src.lines[i - 1]
                entry = src_line_entry.get(i)
                if entry is None:
                    if raw.strip().startswith("#"):
                        consumed_comment.append(raw)
                    else:
                        consumed_comment = []
                    i += 1
                    continue
                if entry.key in missing and entry.key not in result.added:
                    new_lines.extend(consumed_comment)
                    new_lines.extend(_render_new_entry(entry, src.lines))
                    result.added.append(entry.key)
                consumed_comment = []
                i = entry.end_line + 1
        content = "\n".join(new_lines)
        if new_lines:
            content += "\n"
        if existing.newline == "\r\n":
            content = content.replace("\n", "\r\n")

    result.content = content
    if not dry_run and result.changed:
        out_path.write_bytes(content.encode("utf-8"))
        result.written = True
    return result
