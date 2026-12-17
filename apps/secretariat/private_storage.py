from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage
from apps.private_zip_storage import ZipAtRestStorageMixin
from django.utils.deconstruct import deconstructible


def _private_media_root() -> Path:
    """Return a private directory that cannot sit inside the app/public roots."""
    configured_root = (
        getattr(settings, "PRIVATE_MEDIA_ROOT", None)
        or os.environ.get("PRIVATE_MEDIA_ROOT")
        or (Path(settings.BASE_DIR).parent / "private_media")
    )

    root = Path(configured_root).expanduser().resolve()
    project_root = Path(settings.BASE_DIR).expanduser().resolve()

    # Reject both a child of the project and an ancestor of the project. The
    # latter avoids accidentally designating a broad web root as private.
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
class PrivateOnlineRequestStorage(ZipAtRestStorageMixin, FileSystemStorage):
    """Store all legal attachments in a private, non-URL-addressable directory.

    Resolve the root dynamically so override_settings(PRIVATE_MEDIA_ROOT=...)
    is respected by tests although FileField storage objects are constructed
    while Django imports the model modules.
    """

    def __init__(self):
        super().__init__(
            location=None,
            base_url=None,
            file_permissions_mode=0o600,
            directory_permissions_mode=0o700,
        )

    @property
    def base_location(self):
        return str(_private_media_root())

    @property
    def location(self):
        return str(_private_media_root())

    def url(self, name):
        raise ValueError(
            "Attachments are private; use the authenticated download view."
        )
