from __future__ import annotations

import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT.parent / "hmdbareblagh_review_bundles"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT = OUTPUT_DIR / "lawyer_portal_context.zip"

EXACT_FILES = [
    "apps/members/models.py",
    "apps/members/admin.py",
    "apps/members/lawyer_portal_views.py",
    "apps/members/lawyer_portal_forms.py",
    "apps/members/online_request_views.py",
    "apps/members/online_request_forms.py",
    "apps/members/urls.py",
    "apps/accounts/urls.py",
    "apps/accounts/views.py",
    "apps/accounts/forms.py",
]

files: set[Path] = set()
for rel in EXACT_FILES:
    path = ROOT / rel
    if path.is_file():
        files.add(path)

# Lawyer portal templates, CSS and first-party JavaScript (exclude vendor bundles).
for folder in [
    ROOT / "apps/members/templates/members",
    ROOT / "apps/accounts/templates",
    ROOT / "apps/members/static/members/css",
]:
    if folder.exists():
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".html", ".css"}:
                files.add(path)

js_folder = ROOT / "apps/members/static/members/js"
if js_folder.exists():
    for path in js_folder.rglob("*.js"):
        if "vendor" not in path.parts and not path.name.endswith(".min.js"):
            files.add(path)

# Include application Python sources that may own authentication or portal routing,
# but exclude migrations, tests, caches and any environment/config secret files.
for app in [ROOT / "apps/accounts", ROOT / "apps/members"]:
    if app.exists():
        for path in app.rglob("*.py"):
            parts = set(path.parts)
            if "migrations" in parts or "__pycache__" in parts or path.name.startswith("test_"):
                continue
            if path.name in {"models.py", "admin.py", "apps.py", "urls.py", "views.py", "forms.py"}:
                files.add(path)

patterns = re.compile(
    r"LOGIN_REDIRECT_URL|LOGIN_URL|LoginView|login\s*\(|lawyer_dashboard|lawyer_inbox|"
    r"profile_(?:image|photo|picture)|avatar|ImageField|submitted_at|created_at|"
    r"date_(?:from|to)|from_date|to_date|data-theme|dark-mode|theme-toggle|prefers-color-scheme|"
    r"theme|photo.*window|window.*photo|profile.*edit",
    re.IGNORECASE,
)
search_roots = [ROOT / "apps/accounts", ROOT / "apps/members"]
search_hits: list[str] = []
for folder in search_roots:
    if not folder.exists():
        continue
    for path in folder.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".py", ".html", ".css", ".js"}:
            continue
        if any(part in {"migrations", "__pycache__", "vendor"} for part in path.parts):
            continue
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        count = 0
        for number, line in enumerate(lines, 1):
            if patterns.search(line):
                search_hits.append(f"{path.relative_to(ROOT)}:{number}: {line[:500]}")
                count += 1
                if count >= 160:
                    search_hits.append(f"... truncated matches in {path.relative_to(ROOT)} after 160 lines ...")
                    break

inventory = [
    "Lawyer portal source bundle generated locally.",
    "Project root: .",
    "Included source files:",
]
inventory += [f" - {p.relative_to(ROOT)}" for p in sorted(files)]
inventory += ["", "Relevant symbol search:"] + search_hits
inventory_path = OUTPUT_DIR / "lawyer_portal_context_inventory.txt"
inventory_path.write_text("\n".join(inventory), encoding="utf-8")
# Inventory is stored outside the project source tree.

if OUTPUT.exists():
    OUTPUT.unlink()
with zipfile.ZipFile(OUTPUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
    for path in sorted(files):
        archive.write(path, path.relative_to(ROOT).as_posix())

print("LAWYER PORTAL CONTEXT BUNDLE CREATED")
print(f"Files included: {len(files)}")
print(f"Output: {OUTPUT}")
print("Excluded: .env, settings files, databases, media/private uploads, migrations, tests and vendor bundles.")
