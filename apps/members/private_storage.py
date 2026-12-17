from __future__ import annotations

import os
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage
from apps.private_zip_storage import ZipAtRestStorageMixin
from django.utils.deconstruct import deconstructible


SHARED_PRIVATE_MEMBER_STORAGE_V1 = True


def _private_media_root() -> Path:
    """Resolve the shared private root used by member and secretariat files."""
    configured_root = (
        getattr(settings, "PRIVATE_MEDIA_ROOT", None)
        or os.environ.get("PRIVATE_MEDIA_ROOT")
        or (Path(settings.BASE_DIR).parent / "private_media")
    )

    root = Path(configured_root).expanduser().resolve()
    project_root = Path(settings.BASE_DIR).expanduser().resolve()

    # The private root must be a dedicated directory outside the project tree.
    if root == project_root or root.is_relative_to(project_root) or project_root.is_relative_to(root):
        raise ImproperlyConfigured(
            "PRIVATE_MEDIA_ROOT must be a dedicated directory outside BASE_DIR."
        )

    media_root_value = getattr(settings, "MEDIA_ROOT", None)
    if media_root_value:
        media_root = Path(media_root_value).expanduser().resolve()
        if (
            root == media_root
            or root.is_relative_to(media_root)
            or media_root.is_relative_to(root)
        ):
            raise ImproperlyConfigured(
                "PRIVATE_MEDIA_ROOT and MEDIA_ROOT must be separate, non-overlapping directories."
            )

    if root == Path(root.anchor):
        raise ImproperlyConfigured("PRIVATE_MEDIA_ROOT cannot be a filesystem root.")

    return root


@deconstructible
class PrivateMemberProfileStorage(ZipAtRestStorageMixin, FileSystemStorage):
    """Store profile photos beside other private legal attachments, never publicly."""

    def __init__(self):
        # Keep _location=None so environment/settings overrides are resolved
        # dynamically. Tests may still explicitly override _location.
        super().__init__(
            location=None,
            base_url=None,
            file_permissions_mode=0o600,
            directory_permissions_mode=0o700,
        )

    @property
    def base_location(self):
        location = self._location or _private_media_root()
        return str(Path(location).expanduser().resolve())

    @property
    def location(self):
        location = self._location or _private_media_root()
        return str(Path(location).expanduser().resolve())

    # HMDB_AUDITLOG_PRIVATE_STORAGE_HOOK_V1
    def save(self, name, content, max_length=None):
        saved_name = super().save(name, content, max_length=max_length)
        try:
            from apps.auditlog.services import note_profile_photo_storage_write
            note_profile_photo_storage_write(saved_name)
        except Exception:
            import logging
            logging.getLogger("apps.auditlog").exception(
                "Could not record private member photo storage write"
            )
        return saved_name

    def delete(self, name):
        super().delete(name)
        try:
            from apps.auditlog.services import note_profile_photo_storage_delete
            note_profile_photo_storage_delete(name)
        except Exception:
            import logging
            logging.getLogger("apps.auditlog").exception(
                "Could not record private member photo storage deletion"
            )

    def url(self, name):
        raise ValueError(
            "Profile photos are private; use the authenticated profile-photo view."
        )


def member_profile_photo_upload_to(instance, filename: str) -> str:
    suffix = Path(filename).suffix.lower()[:8]
    return f"member-profiles/{instance.user_id}/{uuid.uuid4().hex}{suffix}"
