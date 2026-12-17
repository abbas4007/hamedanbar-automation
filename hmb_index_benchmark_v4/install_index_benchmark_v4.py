from __future__ import annotations

import hashlib
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
TARGET = ROOT / "apps" / "secretariat" / "management" / "commands" / "benchmark_secretariat_indexes.py"
SOURCE = Path(__file__).resolve().parent / "apps" / "secretariat" / "management" / "commands" / "benchmark_secretariat_indexes.py"
EXPECTED_CURRENT_SHA256 = "29434b7ed34ba994547c71eec0f25faed27511fa9bb2a5a90e46265b785d5f9c"

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def abort(message: str) -> None:
    raise SystemExit(f"ERROR: {message} No files were changed.")

if not (ROOT / "manage.py").is_file():
    abort("Run from the Django project root beside manage.py.")
if not TARGET.is_file() or not SOURCE.is_file():
    abort("Benchmark source or target file is missing.")
current = sha256(TARGET)
if current != EXPECTED_CURRENT_SHA256:
    abort(f"Benchmark command drift detected (current SHA256: {current}).")
new = sha256(SOURCE)
if new == current:
    print("Benchmark V4 is already installed; no changes made.")
    raise SystemExit(0)
try:
    compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec")
except (SyntaxError, UnicodeDecodeError) as exc:
    abort(f"Packaged benchmark command is invalid: {exc}")
stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
backup_dir = ROOT / ".benchmark-index-backups" / stamp
backup_dir.mkdir(parents=True, exist_ok=False)
shutil.copy2(TARGET, backup_dir / TARGET.name)
tmp = TARGET.with_suffix(TARGET.suffix + ".tmp")
shutil.copy2(SOURCE, tmp)
tmp.replace(TARGET)
print("Installed benchmark V4.")
print(f"Backup: {backup_dir.relative_to(ROOT)}")
print(f"Previous SHA256: {current}")
print(f"New SHA256: {sha256(TARGET)}")
print("Only the temporary benchmark management command was updated.")
print("No application model, migration, permanent data, or persistent index was modified.")
