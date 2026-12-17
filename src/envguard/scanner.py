"""Scan files for accidentally committed secrets."""

from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

IGNORE_MARKER = "envguard:ignore"

DEFAULT_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".tox",
    ".nox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".eggs",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "vendor",
    "bower_components",
    ".idea",
    ".gradle",
    "target",
    "coverage",
    ".cache",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tiff", ".psd",
    ".pdf", ".zip", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".tar", ".jar",
    ".war", ".whl", ".egg", ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe",
    ".bin", ".o", ".a", ".class", ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".mov", ".avi", ".mkv", ".wav", ".flac", ".ogg", ".webm",
    ".sqlite", ".db", ".parquet", ".wasm", ".iso", ".dmg",
}

MAX_FILE_SIZE = 5 * 1024 * 1024


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    pattern: "re.Pattern[str]"
    severity: str = "high"
    group: int = 0


def _r(p: str, flags: int = 0) -> "re.Pattern[str]":
    return re.compile(p, flags)


RULES: Tuple[Rule, ...] = (
    Rule("aws-access-key-id", "AWS access key ID", _r(r"\b((?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16})\b")),
    Rule(
        "aws-secret-access-key",
        "AWS secret access key",
        _r(r"(?i)aws_?secret_?(?:access_?)?key\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})"),
        group=1,
    ),
    Rule("github-pat", "GitHub personal access token", _r(r"\b(gh[pousr]_[A-Za-z0-9]{36,255})\b")),
    Rule("github-fine-grained-pat", "GitHub fine-grained PAT", _r(r"\b(github_pat_[A-Za-z0-9_]{22,255})\b")),
    Rule("anthropic-api-key", "Anthropic API key", _r(r"\b(sk-ant-[A-Za-z0-9_\-]{20,})")),
    Rule("openai-api-key", "OpenAI API key", _r(r"\b(sk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}T3BlbkFJ[A-Za-z0-9_\-]{20,}|sk-(?:proj-|svcacct-)[A-Za-z0-9_\-]{40,}|sk-[A-Za-z0-9]{48})\b")),
    Rule("stripe-secret-key", "Stripe secret/restricted key", _r(r"\b((?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,})\b")),
    Rule("slack-token", "Slack token", _r(r"\b(xox[abpeors]-[A-Za-z0-9\-]{10,})")),
    Rule("slack-webhook", "Slack webhook URL", _r(r"(https://hooks\.slack\.com/services/T[A-Za-z0-9_]+/B[A-Za-z0-9_]+/[A-Za-z0-9_]+)")),
    Rule("google-api-key", "Google API key", _r(r"\b(AIza[0-9A-Za-z_\-]{35})\b")),
    Rule("private-key", "Private key block", _r(r"(-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?-----)")),
    Rule(
        "database-url-password",
        "Database connection string with embedded password",
        _r(r"""\b((?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|mssql|sqlserver|clickhouse|cockroachdb)://[^\s:/@'"]+:([^\s:/@'"]+)@[^\s'"]+)"""),
    ),
    Rule("npm-token", "npm access token", _r(r"\b(npm_[A-Za-z0-9]{36})\b")),
    Rule("pypi-token", "PyPI upload token", _r(r"\b(pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_\-]{50,})")),
    Rule("sendgrid-api-key", "SendGrid API key", _r(r"\b(SG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43})\b")),
    Rule("twilio-api-key", "Twilio API key", _r(r"\b(SK[0-9a-fA-F]{32})\b"), severity="medium"),
    Rule("gitlab-pat", "GitLab personal access token", _r(r"\b(glpat-[A-Za-z0-9_\-]{20})\b")),
)

_ASSIGN_RE = re.compile(
    r"(?P<name>[A-Za-z0-9_.\-]*(?:secret|token|passw|passwd|pwd|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key|auth|credential)[A-Za-z0-9_.\-]*)"
    r"['\"]?\s*[:=]\s*(?P<q>['\"])(?P<value>[^'\"\n]{8,})(?P=q)",
    re.IGNORECASE,
)
_ASSIGN_UNQUOTED_RE = re.compile(
    r"^\s*(?:export\s+)?(?P<name>[A-Za-z0-9_.\-]*(?:secret|token|passw|passwd|pwd|api[_\-]?key|apikey|access[_\-]?key|private[_\-]?key)[A-Za-z0-9_.\-]*)"
    r"\s*[:=]\s*(?P<value>[^\s#'\"]{8,})\s*(?:#.*)?$",
    re.IGNORECASE,
)

_PLACEHOLDER_HINTS = re.compile(
    r"(?i)(example|placeholder|changeme|change_me|change-me|your[_\-]|<[^>]+>|\$\{|\{\{|xxx+|dummy|sample|"
    r"redacted|\*\*\*|password$|^secret$|^token$|test|fake|none|null|env\.|process\.env|os\.environ|getenv)"
)


def shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    counts: Dict[str, int] = {}
    for ch in value:
        counts[ch] = counts.get(ch, 0) + 1
    n = len(value)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def redact(secret: str) -> str:
    """Redact a secret for display, keeping a tiny prefix for identification."""

    if len(secret) <= 8:
        return "***"
    return secret[:4] + "..." + "*" * 4


@dataclass
class ScanFinding:
    path: str
    line: int
    column: int
    rule: str
    description: str
    severity: str
    match: str

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


@dataclass
class ScanResult:
    findings: List[ScanFinding] = field(default_factory=list)
    files_scanned: int = 0
    files_skipped: int = 0

    @property
    def ok(self) -> bool:
        return not self.findings

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": self.ok,
            "files_scanned": self.files_scanned,
            "files_skipped": self.files_skipped,
            "summary": {"findings": len(self.findings)},
            "findings": [f.to_dict() for f in self.findings],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)


def _looks_random(value: str) -> bool:
    """Long mixed-case/digit strings are unlikely to be human-written placeholders."""

    if len(value) < 24 or " " in value:
        return False
    has_digit = any(c.isdigit() for c in value)
    mixed = any(c.islower() for c in value) and any(c.isupper() for c in value)
    if not (has_digit and mixed):
        # hex-like secrets (lowercase + digits)
        has_hex_letter = any(c in "abcdef" for c in value.lower())
        if not (has_digit and has_hex_letter and len(value) >= 32):
            return False
    return shannon_entropy(value) >= 3.5


def _is_placeholder(value: str) -> bool:
    if _PLACEHOLDER_HINTS.search(value) and not _looks_random(value):
        return True
    if len(set(value)) <= 3:
        return True
    return False


def scan_text(
    text: str,
    path: str = "<text>",
    entropy_threshold: float = 3.5,
    detect_entropy: bool = True,
) -> List[ScanFinding]:
    """Scan text content and return findings (secrets redacted)."""

    findings: List[ScanFinding] = []
    lines = text.split("\n")
    ignore_next = False
    for idx, line in enumerate(lines, start=1):
        if IGNORE_MARKER in line:
            if line.strip().startswith("#") or line.strip().startswith("//") or line.strip() == IGNORE_MARKER:
                ignore_next = True
            continue
        if ignore_next:
            ignore_next = False
            if not line.strip():
                continue
            # suppression applies to the next non-empty line only
            continue
        seen_spans: List[Tuple[int, int]] = []
        for rule in RULES:
            for m in rule.pattern.finditer(line):
                secret = m.group(rule.group) if rule.group else m.group(0)
                if rule.id == "database-url-password":
                    pw = m.group(2)
                    if _is_placeholder(pw) or pw.lower() in ("password", "pass", "pwd"):
                        continue
                elif _is_placeholder(secret) and rule.id not in ("private-key",):
                    continue
                start = m.start(rule.group) if rule.group else m.start(0)
                if any(s <= start < e for s, e in seen_spans):
                    continue
                seen_spans.append((start, start + len(secret)))
                findings.append(
                    ScanFinding(path, idx, start + 1, rule.id, rule.description, rule.severity, redact(secret))
                )
        if not detect_entropy:
            continue
        for regex in (_ASSIGN_RE, _ASSIGN_UNQUOTED_RE):
            for m in regex.finditer(line):
                value = m.group("value")
                start = m.start("value")
                if any(s <= start < e or start <= s < start + len(value) for s, e in seen_spans):
                    continue
                if _is_placeholder(value):
                    continue
                if regex is _ASSIGN_UNQUOTED_RE and any(c in value for c in "(){}[];,"):
                    continue  # looks like source code, not a literal secret
                if " " in value and len(value.split()) > 3:
                    continue
                ent = shannon_entropy(value)
                threshold = entropy_threshold
                if re.fullmatch(r"[0-9a-fA-F]+", value):
                    threshold = 3.0
                if len(value) >= 16 and ent >= threshold:
                    seen_spans.append((start, start + len(value)))
                    findings.append(
                        ScanFinding(
                            path,
                            idx,
                            start + 1,
                            "high-entropy-assignment",
                            "High-entropy value assigned to %s (entropy %.2f)" % (m.group("name"), ent),
                            "medium",
                            redact(value),
                        )
                    )
    return findings


def is_binary_bytes(data: bytes) -> bool:
    if b"\x00" in data[:8192]:
        return True
    sample = data[:8192]
    if not sample:
        return False
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError as exc:
        # tolerate a multibyte char cut at the boundary
        return exc.start < len(sample) - 4


# --------------------------------------------------------------------------- gitignore handling


@dataclass
class _IgnoreRule:
    pattern: str
    negate: bool
    dir_only: bool
    anchored: bool
    base: str  # directory (relative, posix) the .gitignore lives in

    def matches(self, rel_path: str, is_dir: bool) -> bool:
        if self.dir_only and not is_dir:
            return False
        path = rel_path
        if self.base:
            if not (rel_path == self.base or rel_path.startswith(self.base + "/")):
                return False
            path = rel_path[len(self.base) + 1 :] if rel_path != self.base else ""
        if not path:
            return False
        pat = self.pattern
        if self.anchored:
            return _glob_match(path, pat)
        # match in any subdirectory
        parts = path.split("/")
        for i in range(len(parts)):
            if _glob_match("/".join(parts[i:]), pat):
                return True
        return False


def _glob_match(path: str, pattern: str) -> bool:
    if "/" not in pattern:
        return fnmatch.fnmatchcase(path.split("/")[-1] if "/" not in pattern else path, pattern) and "/" not in path
    regex = _glob_to_regex(pattern)
    return re.match(regex, path) is not None


def _glob_to_regex(pattern: str) -> str:
    out = ""
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "[":
            j = pattern.find("]", i + 1)
            if j == -1:
                out += re.escape(c)
            else:
                cls = pattern[i + 1 : j]
                if cls.startswith("!"):
                    cls = "^" + cls[1:]
                out += "[" + cls + "]"
                i = j
        else:
            out += re.escape(c)
        i += 1
    return "^" + out + "$"


def _parse_gitignore(text: str, base: str) -> List[_IgnoreRule]:
    rules: List[_IgnoreRule] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        negate = line.startswith("!")
        if negate:
            line = line[1:]
        line = line.replace("\\ ", " ")
        dir_only = line.endswith("/")
        if dir_only:
            line = line[:-1]
        anchored = line.startswith("/") or "/" in line
        if line.startswith("/"):
            line = line[1:]
        if not line:
            continue
        rules.append(_IgnoreRule(line, negate, dir_only, anchored, base))
    return rules


class GitIgnore:
    """Minimal `.gitignore` matcher (root and nested files)."""

    def __init__(self, root: Path):
        self.root = root
        self.rules: List[_IgnoreRule] = []
        self._loaded: Set[str] = set()

    def load(self, directory: Path) -> None:
        rel = _rel(directory, self.root)
        if rel in self._loaded:
            return
        self._loaded.add(rel)
        gi = directory / ".gitignore"
        if gi.is_file():
            try:
                text = gi.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return
            self.rules.extend(_parse_gitignore(text, "" if rel == "." else rel))

    def ignored(self, path: Path, is_dir: bool) -> bool:
        rel = _rel(path, self.root)
        if rel == ".":
            return False
        ignored = False
        for rule in self.rules:
            if rule.matches(rel, is_dir):
                ignored = not rule.negate
        return ignored


def _rel(path: Path, root: Path) -> str:
    try:
        rel = os.path.relpath(str(path), str(root))
    except ValueError:
        return str(path)
    return Path(rel).as_posix()


# --------------------------------------------------------------------------- file discovery


def _git(args: Sequence[str], cwd: Path) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except (OSError, FileNotFoundError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def git_root(cwd: Path) -> Optional[Path]:
    out = _git(["rev-parse", "--show-toplevel"], cwd)
    if out is None:
        return None
    return Path(out.strip())


def staged_files(cwd: Optional[Path] = None) -> List[Path]:
    """Return paths of files staged in git (added, copied, modified, renamed)."""

    cwd = cwd or Path.cwd()
    root = git_root(cwd)
    if root is None:
        raise RuntimeError("not a git repository (required for --staged)")
    out = _git(["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], root) or ""
    return [root / p for p in out.split("\0") if p]


def _staged_content(root: Path, path: Path) -> Optional[bytes]:
    rel = _rel(path, root)
    try:
        proc = subprocess.run(
            ["git", "show", ":" + rel],
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError:
        return None
    return proc.stdout if proc.returncode == 0 else None


def _git_tracked_and_untracked(root: Path) -> Optional[List[Path]]:
    out = _git(["ls-files", "--cached", "--others", "--exclude-standard", "-z"], root)
    if out is None:
        return None
    return [root / p for p in out.split("\0") if p]


def iter_files(
    paths: Iterable[Path],
    exclude: Sequence[str] = (),
    use_gitignore: bool = True,
) -> Tuple[List[Path], int]:
    files: List[Path] = []
    skipped = 0
    for p in paths:
        if p.is_file():
            files.append(p)
            continue
        if not p.is_dir():
            skipped += 1
            continue
        root = p
        gi: Optional[GitIgnore] = None
        if use_gitignore:
            top = git_root(p) if (p / ".git").exists() or git_root(p) else None
            gi = GitIgnore(top or root)
            if top and top != root:
                gi.load(top)
        for dirpath, dirnames, filenames in os.walk(str(p)):
            d = Path(dirpath)
            if gi is not None:
                gi.load(d)
            kept_dirs = []
            for name in sorted(dirnames):
                sub = d / name
                if name in DEFAULT_SKIP_DIRS or sub.is_symlink():
                    skipped += 1
                    continue
                if any(fnmatch.fnmatch(name, pat) for pat in exclude):
                    skipped += 1
                    continue
                if gi is not None and gi.ignored(sub, True):
                    skipped += 1
                    continue
                kept_dirs.append(name)
            dirnames[:] = kept_dirs
            for name in sorted(filenames):
                f = d / name
                if f.is_symlink():
                    continue
                if any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(_rel(f, root), pat) for pat in exclude):
                    skipped += 1
                    continue
                if gi is not None and gi.ignored(f, False):
                    skipped += 1
                    continue
                files.append(f)
    return files, skipped


def scan_paths(
    paths: Sequence[str],
    staged: bool = False,
    exclude: Sequence[str] = (),
    use_gitignore: bool = True,
    entropy_threshold: float = 3.5,
    detect_entropy: bool = True,
    max_file_size: int = MAX_FILE_SIZE,
) -> ScanResult:
    result = ScanResult()
    cwd = Path.cwd()
    staged_root: Optional[Path] = None
    if staged:
        staged_root = git_root(cwd)
        candidates = staged_files(cwd)
        if paths and list(paths) not in ([], ["."]):
            wanted = [Path(p).resolve() for p in paths]
            candidates = [c for c in candidates if any(c.resolve() == w or w in c.resolve().parents for w in wanted)]
        skipped = 0
    else:
        candidates, skipped = iter_files([Path(p) for p in (paths or ["."])], exclude, use_gitignore)
    result.files_skipped = skipped

    for f in candidates:
        if any(part in DEFAULT_SKIP_DIRS for part in f.parts[:-1]):
            result.files_skipped += 1
            continue
        if f.suffix.lower() in BINARY_EXTENSIONS:
            result.files_skipped += 1
            continue
        if staged and staged_root is not None:
            data = _staged_content(staged_root, f)
            if data is None:
                result.files_skipped += 1
                continue
        else:
            try:
                if not f.is_file():
                    result.files_skipped += 1
                    continue
                if f.stat().st_size > max_file_size:
                    result.files_skipped += 1
                    continue
                data = f.read_bytes()
            except OSError:
                result.files_skipped += 1
                continue
        if len(data) > max_file_size or is_binary_bytes(data):
            result.files_skipped += 1
            continue
        text = data.decode("utf-8", errors="replace")
        display = _rel(f, cwd)
        result.findings.extend(scan_text(text, display, entropy_threshold, detect_entropy))
        result.files_scanned += 1

    result.findings.sort(key=lambda x: (x.path, x.line, x.column))
    return result
