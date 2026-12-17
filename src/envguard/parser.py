"""A dependency-free parser for `.env` files.

Supports blank lines, `#` comments, `export KEY=VALUE`, single- and
double-quoted values, inline comments, escape sequences, multi-line quoted
values, duplicate-key detection and line numbers.  Comment lines (and inline
comments) may carry schema annotations such as `# @type=int @required`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*$")
_ASSIGN_RE = re.compile(r"^(?:export\s+)?(?P<key>[^=\s]+)\s*=(?P<rest>.*)$", re.DOTALL)
_ANNOT_RE = re.compile(r"@(?P<name>[A-Za-z][A-Za-z0-9_-]*)(?:=(?P<value>[^\s@,;]+))?")

SUPPORTED_TYPES = (
    "str",
    "string",
    "int",
    "integer",
    "float",
    "number",
    "bool",
    "boolean",
    "port",
    "url",
    "email",
    "json",
    "list",
    "path",
)


@dataclass
class Annotation:
    """Schema annotation attached to a key in `.env.example`."""

    type: Optional[str] = None
    required: Optional[bool] = None
    pattern: Optional[str] = None
    choices: Optional[List[str]] = None
    flags: List[str] = field(default_factory=list)

    def merge(self, other: "Annotation") -> None:
        for attr in ("type", "required", "pattern"):
            value = getattr(other, attr)
            if value is not None:
                setattr(self, attr, value)
        if other.choices:
            self.choices = list(other.choices)
        for flag in other.flags:
            if flag not in self.flags:
                self.flags.append(flag)

    @property
    def empty(self) -> bool:
        return (
            self.type is None
            and self.required is None
            and self.pattern is None
            and not self.choices
            and not self.flags
        )


@dataclass
class EnvEntry:
    """One `KEY=VALUE` assignment."""

    key: str
    value: str
    line: int
    raw_value: str = ""
    quote: Optional[str] = None
    exported: bool = False
    inline_comment: Optional[str] = None
    annotation: Annotation = field(default_factory=Annotation)
    end_line: int = 0

    def __post_init__(self) -> None:
        if not self.end_line:
            self.end_line = self.line


@dataclass
class ParseIssue:
    line: int
    message: str
    text: str = ""


@dataclass
class EnvFile:
    path: Optional[str]
    lines: List[str]
    entries: List[EnvEntry]
    issues: List[ParseIssue] = field(default_factory=list)
    newline: str = "\n"
    trailing_newline: bool = True

    @property
    def values(self) -> Dict[str, str]:
        """Mapping of key to value (last occurrence wins)."""
        result: Dict[str, str] = {}
        for entry in self.entries:
            result[entry.key] = entry.value
        return result

    @property
    def first_entries(self) -> Dict[str, EnvEntry]:
        result: Dict[str, EnvEntry] = {}
        for entry in self.entries:
            result.setdefault(entry.key, entry)
        return result

    @property
    def duplicates(self) -> Dict[str, List[int]]:
        seen: Dict[str, List[int]] = {}
        for entry in self.entries:
            seen.setdefault(entry.key, []).append(entry.line)
        return {k: v for k, v in seen.items() if len(v) > 1}

    def get(self, key: str) -> Optional[EnvEntry]:
        found = None
        for entry in self.entries:
            if entry.key == key:
                found = entry
        return found


def parse_annotations(text: str) -> Annotation:
    """Extract `@key=value` / `@flag` annotations from a comment."""

    ann = Annotation()
    for match in _ANNOT_RE.finditer(text):
        name = match.group("name").lower()
        value = match.group("value")
        if name == "type" and value:
            ann.type = value.lower()
        elif name == "required":
            ann.required = True if value is None else value.lower() not in ("false", "0", "no")
        elif name == "optional":
            ann.required = False if value is None else value.lower() in ("false", "0", "no")
        elif name == "pattern" and value:
            ann.pattern = value
        elif name in ("choices", "enum", "options") and value:
            ann.choices = [c for c in re.split(r"[|,]", value) if c]
        else:
            ann.flags.append(name)
    return ann


_DOUBLE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "f": "\f",
    "b": "\b",
    "\\": "\\",
    '"': '"',
    "'": "'",
    "$": "$",
    "#": "#",
}


def _unescape_double(text: str) -> str:
    out: List[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt in _DOUBLE_ESCAPES:
                out.append(_DOUBLE_ESCAPES[nxt])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _unescape_single(text: str) -> str:
    return text.replace("\\'", "'").replace("\\\\", "\\")


def _find_closing_quote(text: str, start: int, quote: str) -> int:
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == quote:
            return i
        i += 1
    return -1


def _split_inline_comment(text: str) -> Tuple[str, Optional[str]]:
    """Split an unquoted value from its trailing `# comment`."""

    # "KEY= # comment" -> empty value; "KEY=#ff0000" -> the value is "#ff0000".
    if text[:1] in " 	" and text.lstrip().startswith("#"):
        return "", text.lstrip()[1:].strip()
    for i, ch in enumerate(text):
        if ch == "#" and i > 0 and text[i - 1] in " \t":
            return text[:i].rstrip(), text[i + 1 :].strip()
    return text.rstrip(), None


def parse_text(text: str, path: Optional[str] = None) -> EnvFile:
    """Parse `.env` content into an :class:`EnvFile`."""

    if text.startswith("\ufeff"):
        text = text[1:]
    newline = "\r\n" if "\r\n" in text else "\n"
    trailing_newline = text.endswith("\n") or text == ""
    normalized = text.replace("\r\n", "\n")
    lines = normalized.split("\n")
    if normalized.endswith("\n") and lines and lines[-1] == "":
        lines.pop()
    if not text:
        lines = []

    entries: List[EnvEntry] = []
    issues: List[ParseIssue] = []
    pending: Optional[Annotation] = None

    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        lineno = idx + 1
        stripped = raw.strip()
        if not stripped:
            pending = None
            idx += 1
            continue
        if stripped.startswith("#"):
            ann = parse_annotations(stripped)
            if not ann.empty:
                if pending is None:
                    pending = ann
                else:
                    pending.merge(ann)
            idx += 1
            continue

        body = stripped
        match = _ASSIGN_RE.match(body)
        exported = bool(re.match(r"^export\s+", body))
        if not match:
            issues.append(ParseIssue(lineno, "invalid line (expected KEY=VALUE)", raw))
            pending = None
            idx += 1
            continue
        key = match.group("key")
        rest = match.group("rest")
        if not KEY_RE.match(key):
            issues.append(ParseIssue(lineno, "invalid key name %r" % key, raw))
            pending = None
            idx += 1
            continue

        rest_lstripped = rest.lstrip()
        quote: Optional[str] = None
        value = ""
        raw_value = ""
        inline_comment: Optional[str] = None
        end_line = lineno

        if rest_lstripped[:1] in ('"', "'"):
            quote = rest_lstripped[0]
            joined = rest_lstripped
            j = idx
            close = _find_closing_quote(joined, 1, quote)
            while close == -1 and j + 1 < len(lines):
                j += 1
                joined = joined + "\n" + lines[j]
                close = _find_closing_quote(joined, 1, quote)
            if close == -1:
                issues.append(ParseIssue(lineno, "unterminated %s-quoted value for %s" % (quote, key), raw))
                inner = joined[1:]
                value = _unescape_double(inner) if quote == '"' else _unescape_single(inner)
                raw_value = joined
                idx = j + 1
                end_line = j + 1
            else:
                inner = joined[1:close]
                value = _unescape_double(inner) if quote == '"' else _unescape_single(inner)
                raw_value = joined[: close + 1]
                tail = joined[close + 1 :].strip()
                if tail.startswith("#"):
                    inline_comment = tail[1:].strip()
                elif tail:
                    issues.append(
                        ParseIssue(lineno, "unexpected characters after quoted value for %s: %r" % (key, tail), raw)
                    )
                end_line = lineno + joined[: close + 1].count("\n")
                idx = j + 1
        else:
            raw_value, inline_comment = _split_inline_comment(rest)
            raw_value = raw_value.strip()
            value = raw_value
            if "\\" in value:
                value = value.replace("\\ ", " ").replace("\\#", "#")
            idx += 1

        annotation = Annotation()
        if pending is not None:
            annotation.merge(pending)
        if inline_comment:
            annotation.merge(parse_annotations(inline_comment))
        pending = None

        entries.append(
            EnvEntry(
                key=key,
                value=value,
                line=lineno,
                raw_value=raw_value,
                quote=quote,
                exported=exported,
                inline_comment=inline_comment,
                annotation=annotation,
                end_line=end_line,
            )
        )

    return EnvFile(
        path=path,
        lines=lines,
        entries=entries,
        issues=issues,
        newline=newline,
        trailing_newline=trailing_newline,
    )


def parse_file(path: Union[str, Path]) -> EnvFile:
    """Read and parse a `.env` file from disk (UTF-8, tolerant of BOMs)."""

    p = Path(path)
    text = p.read_bytes().decode("utf-8-sig", errors="replace")
    return parse_text(text, path=str(p))
