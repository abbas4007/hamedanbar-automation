from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath

from django.core.management.base import BaseCommand, CommandError
from django.conf import settings

from apps.members.models import MemberProfile
from apps.members.private_storage import PrivateMemberProfileStorage


def _digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _safe_file_path(root: Path, stored_name: str) -> Path:
    normalized = str(stored_name or "").replace("\\", "/")
    relative = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or relative.is_absolute()
        or ".." in relative.parts
        or (relative.parts and ":" in relative.parts[0])
    ):
        raise CommandError(f"Unsafe stored profile-photo name: {stored_name!r}")

    candidate = (root.joinpath(*relative.parts)).resolve()
    if not candidate.is_relative_to(root):
        raise CommandError(f"Profile-photo path escapes its storage root: {stored_name!r}")
    return candidate


class Command(BaseCommand):
    help = (
        "Copy existing member profile photos from the legacy project-local private_media "
        "directory into the shared private storage. Source files are retained."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default=str(Path(settings.BASE_DIR) / "private_media"),
            help="Legacy source directory (defaults to BASE_DIR/private_media).",
        )
        parser.add_argument(
            "--destination",
            default=None,
            help="Destination directory (defaults to PRIVATE_MEDIA_ROOT).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Actually copy files. Without this flag, the command only checks and previews.",
        )

    def handle(self, *args, **options):
        source_root = Path(options["source"]).expanduser().resolve()
        destination_value = options["destination"] or PrivateMemberProfileStorage().location
        destination_root = Path(destination_value).expanduser().resolve()

        if source_root == destination_root or source_root.is_relative_to(destination_root) or destination_root.is_relative_to(source_root):
            raise CommandError("Source and destination must be separate, non-overlapping directories.")
        if not source_root.is_dir():
            raise CommandError(f"Source directory does not exist: {source_root}")

        records = list(
            MemberProfile.objects.exclude(profile_photo="")
            .exclude(profile_photo__isnull=True)
            .values_list("pk", "profile_photo")
            .iterator()
        )
        if not records:
            self.stdout.write(self.style.SUCCESS("No member profile photos need copying."))
            return

        # Preflight every file before copying any of them, so a missing source
        # or conflicting destination cannot leave a partially migrated set.
        operations = []
        for profile_id, stored_name in records:
            source = _safe_file_path(source_root, stored_name)
            destination = _safe_file_path(destination_root, stored_name)
            if not source.is_file():
                raise CommandError(
                    f"Source photo for MemberProfile {profile_id} is missing: {source}"
                )
            source_hash = _digest(source)
            if destination.exists():
                if not destination.is_file() or _digest(destination) != source_hash:
                    raise CommandError(
                        f"Destination already exists with different content: {destination}"
                    )
                operations.append((profile_id, source, destination, source_hash, "already-copied"))
            else:
                operations.append((profile_id, source, destination, source_hash, "copy"))

        pending = [item for item in operations if item[4] == "copy"]
        self.stdout.write(f"Profile photos found: {len(operations)}")
        self.stdout.write(f"Already present and verified: {len(operations) - len(pending)}")
        self.stdout.write(f"Need copying: {len(pending)}")
        self.stdout.write(f"Source: {source_root}")
        self.stdout.write(f"Destination: {destination_root}")

        if not options["apply"]:
            self.stdout.write(self.style.WARNING("Dry run only. Re-run with --apply to copy; source files will be retained."))
            return

        destination_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(destination_root, 0o700)
        except OSError:
            pass

        for profile_id, source, destination, expected_hash, action in pending:
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                os.chmod(destination.parent, 0o700)
            except OSError:
                pass

            fd, temporary_name = tempfile.mkstemp(
                prefix=f".{destination.name}.", suffix=".copying", dir=destination.parent
            )
            temporary = Path(temporary_name)
            try:
                with source.open("rb") as source_handle, os.fdopen(fd, "wb") as target_handle:
                    shutil.copyfileobj(source_handle, target_handle, length=1024 * 1024)
                    target_handle.flush()
                    os.fsync(target_handle.fileno())
                try:
                    os.chmod(temporary, 0o600)
                except OSError:
                    pass

                if _digest(temporary) != expected_hash:
                    raise CommandError(f"SHA-256 verification failed while copying {source}")
                if destination.exists():
                    raise CommandError(f"Destination appeared during copy; refusing to overwrite: {destination}")
                os.replace(temporary, destination)
            finally:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

            self.stdout.write(f"Copied MemberProfile {profile_id}: {destination.name}")

        self.stdout.write(self.style.SUCCESS(
            f"Copied {len(pending)} profile photo(s), verified by SHA-256. Original files were retained."
        ))
