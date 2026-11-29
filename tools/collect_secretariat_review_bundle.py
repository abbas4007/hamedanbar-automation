from __future__ import annotations

"""Create a source-only review bundle for the Django secretariat project.

Place this file beside manage.py and run it from the project root. It deliberately
excludes databases, media, backups, virtualenvs, Git internals, logs and local env
files. Project settings are included with obvious inline secrets redacted.
"""

from datetime import datetime
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT.parent / "hmdbareblagh_review_bundles"
if not (ROOT / "manage.py").is_file():
    raise SystemExit(
        "ERROR: Put collect_secretariat_review_bundle.py beside manage.py, "
        "then run it from the Django project root."
    )

APP_DIRS = (
    "apps/accounts",
    "apps/members",
    "apps/secretariat",
    "apps/organizations",
)
ALLOWED_SUFFIXES = {".py", ".html", ".js", ".css", ".txt", ".md", ".toml", ".ini", ".cfg"}
EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", "node_modules",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "staticfiles",
    "media", "private_media", "private-media", "uploads", "backups", "backup",
    "logs", "log", "tmp", "temp", "dist", "build",
}
EXCLUDED_NAMES = {
    ".env", ".env.local", ".env.production", "local_settings.py",
    "secrets.py", "secret.py", "credentials.py", "service-account.json",
}
EXCLUDED_SUFFIXES = {
    ".sqlite", ".sqlite3", ".db", ".pem", ".key", ".crt", ".cer", ".p12",
    ".pfx", ".bak", ".orig", ".log", ".zip", ".7z", ".rar", ".tar", ".gz",
    ".pdf", ".docx", ".xlsx", ".xls", ".csv", ".jpg", ".jpeg", ".png",
    ".gif", ".webp", ".mp4", ".mov",
}

SECRET_ASSIGNMENT = re.compile(
    r"(?im)^(\s*[A-Z0-9_]*(?:SECRET_KEY|PASSWORD|PASSWD|TOKEN|API_KEY|"
    r"ACCESS_KEY|PRIVATE_KEY|DATABASE_URL)[A-Z0-9_]*\s*=\s*)(?:\"[^\"\n]*\"|'[^'\n]*'|[^\r\n#]+)"
)
URL_CREDENTIALS = re.compile(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@")


def project_package_from_manage_py() -> Path | None:
    source = (ROOT / "manage.py").read_text(encoding="utf-8", errors="replace")
    match = re.search(
        r"DJANGO_SETTINGS_MODULE\s*['\"]\s*,\s*['\"]([\w.]+)\.settings['\"]",
        source,
    )
    if not match:
        match = re.search(
            r"DJANGO_SETTINGS_MODULE\s*=\s*['\"]([\w.]+)\.settings['\"]",
            source,
        )
    if not match:
        return None
    relative = Path(*match.group(1).split("."))
    candidate = ROOT / relative
    return candidate if candidate.is_dir() else None


def should_skip(path: Path) -> bool:
    if any(part.lower() in EXCLUDED_DIRS for part in path.parts):
        return True
    if path.name.lower() in EXCLUDED_NAMES:
        return True
    if path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    if path.name.endswith(".bak") or path.name.startswith(".") and path.name not in {".gitignore"}:
        return True
    return False


def safe_content(path: Path) -> bytes:
    raw = path.read_bytes()
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Source review should not silently corrupt a non-UTF8 text file.
        raise RuntimeError(f"Cannot safely decode {path.relative_to(ROOT)} as UTF-8")

    # Redact obvious hard-coded credentials without changing application files.
    content = SECRET_ASSIGNMENT.sub(r"\1'<REDACTED>'", content)
    content = URL_CREDENTIALS.sub(r"\1<REDACTED>@", content)
    return content.encode("utf-8")


def add_tree(files: set[Path], base: Path) -> None:
    if not base.is_dir():
        return
    for path in base.rglob("*"):
        if not path.is_file() or should_skip(path):
            continue
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            continue
        # Avoid generated/minified third-party bundles; app-owned JS/CSS remains.
        if path.name.endswith((".min.js", ".min.css")):
            continue
        files.add(path)


def main() -> int:
    missing = [name for name in APP_DIRS if not (ROOT / name).is_dir()]
    if missing:
        print("WARNING: Missing app directories:", ", ".join(missing))

    files: set[Path] = set()
    for app in APP_DIRS:
        add_tree(files, ROOT / app)

    # Include Django project configuration and URL routing, but never .env/local secrets.
    package = project_package_from_manage_py()
    if package:
        add_tree(files, package)
    files.add(ROOT / "manage.py")
    for path in ROOT.glob("requirements*.txt"):
        if path.is_file() and not should_skip(path):
            files.add(path)
    for name in ("pyproject.toml", "pytest.ini", "tox.ini", ".gitignore"):
        path = ROOT / name
        if path.is_file() and not should_skip(path):
            files.add(path)

    files = {p for p in files if p.is_file() and not should_skip(p)}
    if not files:
        raise SystemExit("ERROR: No project source files were found.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output = OUTPUT_DIR / f"secretariat_security_performance_review_{stamp}.zip"
    manifest = [
        "Django secretariat source-review bundle",
        f"Created: {datetime.now().isoformat(timespec='seconds')}",
        "Included: source code, templates, app tests, project settings (obvious inline secrets redacted), requirements.",
        "Excluded: .env files, databases, private_media/media/uploads, backups, .venv, Git internals, logs, user documents, images, archives.",
        "Review scope: audit IP helpers/call sites, rate limiting, XML parsing, actor-null template, Delivery querysets, dashboard aggregation, save() query behavior, bulk operations, lazy parent traversal.",
        "",
        "Files:",
    ]

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(files):
            relative = path.relative_to(ROOT).as_posix()
            archive.writestr(relative, safe_content(path))
            manifest.append(relative)
        archive.writestr("COLLECTION_MANIFEST.txt", "\n".join(manifest).encode("utf-8"))

    print(f"Created: {output}")
    print(f"Included source files: {len(files)}")
    print("Excluded databases, private media, backups, .env files, virtualenvs and Git internals.")
    print("Before uploading, inspect the ZIP once to ensure it contains no organization-specific secrets.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
