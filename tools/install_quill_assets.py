"""Install Quill 2.0.3 distribution files into the Django static tree.

Usage:
  python tools/install_quill_assets.py
  python tools/install_quill_assets.py --archive C:/Downloads/quill-2.0.3.tgz

By default this uses `npm pack` (npm must be installed and registry.npmjs.org
reachable). Passing --archive avoids any network access.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

VERSION = "2.0.3"
PACKAGE = f"quill-{VERSION}.tgz"
REQUIRED_FILES = ("quill.js", "quill.snow.css")


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def obtain_archive(temp_dir: Path, archive_arg: str | None) -> Path:
    if archive_arg:
        archive = Path(archive_arg).expanduser().resolve()
        if not archive.is_file():
            raise FileNotFoundError(f"فایل آرشیو Quill پیدا نشد: {archive}")
        return archive

    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise RuntimeError(
            "npm نصب نیست. Node.js را نصب کن یا آرشیو quill-2.0.3.tgz را "
            "دریافت کن و با گزینه --archive معرفی کن."
        )

    if os.name == "nt":
        command = (
            f'"{npm}" pack quill@{VERSION} '
            f'--pack-destination "{temp_dir}" --silent'
        )
        completed = subprocess.run(
            command, cwd=temp_dir, text=True, capture_output=True, shell=True
        )
    else:
        completed = subprocess.run(
            [npm, "pack", f"quill@{VERSION}", "--pack-destination", str(temp_dir), "--silent"],
            cwd=temp_dir,
            text=True,
            capture_output=True,
        )

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "خطای نامشخص npm").strip()
        raise RuntimeError(
            "دریافت Quill از npm ناموفق بود. ممکن است npm نصب نباشد یا دسترسی "
            "به registry.npmjs.org برقرار نباشد.\n" + detail
        )

    archive = temp_dir / PACKAGE
    if not archive.is_file():
        raise FileNotFoundError(f"npm آرشیو مورد انتظار را نساخت: {archive}")
    return archive


def extract_quill(archive: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    extracted: set[str] = set()

    with tarfile.open(archive, mode="r:gz") as tar:
        for member in tar.getmembers():
            name = PurePosixPath(member.name)
            # Only copy package/dist/* and package/LICENSE. Avoid extracting
            # arbitrary archive paths to prevent path traversal.
            if not (name.parts[:2] == ("package", "dist") or name.parts == ("package", "LICENSE")):
                continue
            if not member.isfile():
                continue
            relative = Path(*name.parts[1:])
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError(f"مسیر نامعتبر داخل آرشیو: {member.name}")
            file_obj = tar.extractfile(member)
            if file_obj is None:
                continue
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with file_obj, destination.open("wb") as output:
                shutil.copyfileobj(file_obj, output)
            if relative.parent == Path("dist"):
                extracted.add(relative.name)

    missing = [name for name in REQUIRED_FILES if name not in extracted]
    if missing:
        raise RuntimeError("فایل‌های ضروری Quill در آرشیو پیدا نشدند: " + ", ".join(missing))

    # Put dist contents directly under the expected static vendor directory.
    dist_dir = target / "dist"
    if dist_dir.exists():
        for item in dist_dir.iterdir():
            destination = target / item.name
            if item.is_dir():
                if destination.exists():
                    shutil.rmtree(destination)
                shutil.move(str(item), str(destination))
            else:
                if destination.exists():
                    destination.unlink()
                shutil.move(str(item), str(destination))
        dist_dir.rmdir()


def main() -> int:
    parser = argparse.ArgumentParser(description="Install local Quill assets for Django")
    parser.add_argument("--archive", help="مسیر فایل quill-2.0.3.tgz؛ بدون نیاز به اینترنت")
    parser.add_argument("--project-root", type=Path, default=project_root())
    args = parser.parse_args()

    target = (
        args.project_root.resolve()
        / "apps" / "members" / "static" / "members" / "vendor" / "quill"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="quill-2.0.3-") as temporary:
            archive = obtain_archive(Path(temporary), args.archive)
            extract_quill(archive, target)
        print("Quill 2.0.3 با موفقیت در این مسیر قرار گرفت:")
        print(target)
        print("مرورگر از static همین پروژه فایل‌ها را دریافت می‌کند؛ CDN خارجی لازم نیست.")
        return 0
    except (OSError, RuntimeError, tarfile.TarError) as exc:
        print(f"خطا: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
