from __future__ import annotations
import warnings

from PIL import Image, UnidentifiedImageError

from apps.secretariat.clamav import scan_uploaded_file
import hashlib
import logging
import os
import time
import uuid
from django.core.files import File
from django.db import transaction
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.accounts.member_import import normalize_case_number
from apps.members.models import MemberProfile
from apps.secretariat.file_validation import validate_uploaded_attachment


logger = logging.getLogger(__name__)

MAX_PHOTO_SIZE = 2 * 1024 * 1024

# سقف کل عملیات
MAX_PHOTO_COUNT = 250

# سقف هر درخواست HTTP
MAX_PHOTOS_PER_CHUNK = 25

# سقف حجم یک درخواست و کل عملیات
MAX_CHUNK_SIZE = 50 * 1024 * 1024
MAX_BATCH_SIZE = 100 * 1024 * 1024

PHOTO_TTL_SECONDS = 30 * 60
CHUNK_SIZE = 64 * 1024

ALLOWED_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}

MAX_IMAGE_PIXELS = 40_000_000


def _staging_directory(user_id):
    """
    Return a private, per-user staging directory.
    """

    root_value = getattr(
        settings,
        "UPLOAD_QUARANTINE_ROOT",
        Path(settings.BASE_DIR) / "private_quarantine",
    )

    root = Path(root_value).expanduser()

    if root.is_symlink():
        raise ValidationError("مسیر قرنطینه معتبر نیست.")

    root.mkdir(mode=0o700, parents=True, exist_ok=True)

    root = root.resolve()

    media_root_value = getattr(settings, "MEDIA_ROOT", None)

    if media_root_value:
        media_root = Path(media_root_value).expanduser().resolve()

        if root == media_root or root.is_relative_to(media_root):
            raise ValidationError(
                "مسیر موقت تصاویر باید خارج از MEDIA_ROOT باشد."
            )

    directory = root / "lawyer-photo-imports" / str(int(user_id))

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    if directory.is_symlink():
        raise ValidationError("مسیر موقت تصاویر معتبر نیست.")

    if not directory.resolve().is_relative_to(root):
        raise ValidationError("مسیر موقت تصاویر خارج از محدوده مجاز است.")

    # On Windows, apply a restrictive NTFS ACL for the application identity.
    os.chmod(directory, 0o700)

    return directory


def _photo_path(user_id, token, suffix):
    if not isinstance(token, str):
        raise ValidationError("شناسه فایل معتبر نیست.")

    if len(token) != 32 or any(
        char not in "0123456789abcdef"
        for char in token
    ):
        raise ValidationError("شناسه فایل معتبر نیست.")

    if suffix not in ALLOWED_EXTENSIONS:
        raise ValidationError("پسوند تصویر معتبر نیست.")

    return _staging_directory(user_id) / f"{token}{suffix}"


def _parse_photo_filename(uploaded_file):
    """
    Extract case number from filename.

    Example:
        12345.jpg -> case_number=12345
    """

    raw_name = str(uploaded_file.name or "").replace("\\", "/")
    original_name = PurePosixPath(raw_name).name.strip()

    if not original_name or len(original_name) > 255:
        raise ValidationError("نام فایل معتبر نیست.")

    suffix = PurePosixPath(original_name).suffix.lower()

    if suffix not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"فرمت تصویر «{original_name}» مجاز نیست."
        )

    raw_case_number = PurePosixPath(original_name).stem

    try:
        case_number = normalize_case_number(raw_case_number)
    except ValueError as exc:
        raise ValidationError(
            f"شماره پرونده در نام فایل «{original_name}» معتبر نیست."
        ) from exc

    return original_name, suffix, case_number


def delete_photo_batch(entries, user_id):
    """
    Remove all staged files belonging to a batch.
    """

    for entry in entries:
        try:
            path = _photo_path(
                user_id,
                entry["token"],
                entry["suffix"],
            )
            path.unlink(missing_ok=True)

        except (OSError, KeyError, TypeError, ValueError, ValidationError):
            logger.exception(
                "Failed to delete staged lawyer photo actor_id=%s",
                user_id,
            )


def _hash_file(path):
    digest = hashlib.sha256()
    size = 0

    with path.open("rb") as file:
        for chunk in iter(
            lambda: file.read(CHUNK_SIZE),
            b"",
        ):
            size += len(chunk)
            digest.update(chunk)

    return size, digest.hexdigest()

def _validate_webp_upload(uploaded_file):
    """
    Validate a static WebP image using Pillow and scan it with ClamAV.
    The shared attachment validator remains unchanged.
    """
    try:
        declared_size = int(
            getattr(uploaded_file, "size", 0) or 0
        )
    except (TypeError, ValueError) as exc:
        raise ValidationError("اندازه فایل معتبر نیست.") from exc

    if declared_size <= 0 or declared_size > MAX_PHOTO_SIZE:
        raise ValidationError("حجم تصویر خالی یا بیشتر از ۲ مگابایت است.")

    digest = hashlib.sha256()
    actual_size = 0

    try:
        uploaded_file.seek(0)

        for chunk in uploaded_file.chunks(CHUNK_SIZE):
            actual_size += len(chunk)

            if actual_size > MAX_PHOTO_SIZE:
                raise ValidationError("حجم تصویر بیشتر از ۲ مگابایت است.")

            digest.update(chunk)

        if actual_size != declared_size:
            raise ValidationError("اندازه واقعی فایل با اندازه اعلام‌شده مطابقت ندارد.")

        # Verify the actual image structure and dimensions.
        with warnings.catch_warnings():
            warnings.simplefilter(
                "error",
                Image.DecompressionBombWarning,
            )

            uploaded_file.seek(0)

            with Image.open(uploaded_file) as image:
                if image.format != "WEBP":
                    raise ValueError("File is not WebP.")

                if getattr(image, "is_animated", False):
                    raise ValueError("Animated WebP is not allowed.")

                if getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Only single-frame images are allowed.")

                width, height = image.size

                if (
                    width <= 0
                    or height <= 0
                    or width * height > MAX_IMAGE_PIXELS
                    or width > 50000
                    or height > 50000
                ):
                    raise ValueError("Invalid image dimensions.")

                image.verify()

            # verify() invalidates the decoder; reopen and fully decode.
            uploaded_file.seek(0)

            with Image.open(uploaded_file) as image:
                if image.format != "WEBP":
                    raise ValueError("File is not WebP.")

                image.load()

    except ValidationError:
        raise

    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ValidationError(
            "محتوای تصویر WebP خراب، ناقص یا نامعتبر است."
        ) from exc

    finally:
        try:
            uploaded_file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass

    # Antivirus inspection happens after structural validation.
    scan_uploaded_file(
        uploaded_file,
        expected_size=actual_size,
        original_name=str(uploaded_file.name or "profile.webp"),
    )

    uploaded_file.seek(0)

    return {
        "extension": ".webp",
        "size": actual_size,
        "sha256": digest.hexdigest(),
    }

def _store_one_photo(uploaded_file, user_id):
    original_name, suffix, case_number = _parse_photo_filename(
        uploaded_file
    )

    if suffix == ".webp" :
        metadata = _validate_webp_upload(uploaded_file)
    else :
        metadata = validate_uploaded_attachment(
            uploaded_file,
            max_size = MAX_PHOTO_SIZE,
            calculate_sha256 = True,
        )

    if metadata["extension"] not in ALLOWED_EXTENSIONS:
        raise ValidationError("فرمت تصویر مجاز نیست.")

    directory = _staging_directory(user_id)

    token = uuid.uuid4().hex
    destination = directory / f"{token}{suffix}"

    fd = os.open(
        str(destination),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    copied_size = 0
    digest = hashlib.sha256()

    try:
        uploaded_file.seek(0)

        with os.fdopen(fd, "wb") as target:
            for chunk in uploaded_file.chunks(CHUNK_SIZE):
                copied_size += len(chunk)

                if copied_size > MAX_PHOTO_SIZE:
                    raise ValidationError(
                        "حجم تصویر از ۲ مگابایت بیشتر است."
                    )

                digest.update(chunk)
                target.write(chunk)

            target.flush()
            os.fsync(target.fileno())

        if copied_size != metadata["size"]:
            raise ValidationError(
                "اندازه تصویر پس از اعتبارسنجی تغییر کرده است."
            )

        if digest.hexdigest() != metadata["sha256"]:
            raise ValidationError(
                "محتوای تصویر پس از اعتبارسنجی تغییر کرده است."
            )

    except Exception:
        destination.unlink(missing_ok=True)
        raise

    return {
        "token": token,
        "owner_id": user_id,
        "created_at": int(time.time()),
        "original_name": original_name,
        "suffix": suffix,
        "case_number": case_number,
        "size": copied_size,
        "sha256": digest.hexdigest(),
        "profile_id": None,
    }


def stage_photo_batch(uploaded_files, user_id):
    """
    Validate and privately stage an entire photo batch.

    No MemberProfile is modified here.
    """

    uploaded_files = list(uploaded_files)

    if not uploaded_files:
        raise ValidationError("هیچ تصویری انتخاب نشده است.")

    if len(uploaded_files) > MAX_PHOTOS_PER_CHUNK :
        raise ValidationError(
            f"در هر نوبت حداکثر {MAX_PHOTO_COUNT} تصویر قابل بارگذاری است."
        )

    parsed = []
    total_declared_size = 0

    for uploaded_file in uploaded_files:
        original_name, suffix, case_number = _parse_photo_filename(
            uploaded_file
        )

        size = int(getattr(uploaded_file, "size", 0) or 0)

        if size <= 0 or size > MAX_PHOTO_SIZE:
            raise ValidationError(
                f"حجم تصویر «{original_name}» خالی یا بیشتر از ۲ مگابایت است."
            )

        total_declared_size += size

        if total_declared_size > MAX_CHUNK_SIZE:
            raise ValidationError(
                "حجم کل تصاویر انتخاب‌شده بیشتر از ۵۰ مگابایت است."
            )

        parsed.append({
            "file": uploaded_file,
            "original_name": original_name,
            "suffix": suffix,
            "case_number": case_number,
        })

    case_numbers = [item["case_number"] for item in parsed]

    if len(case_numbers) != len(set(case_numbers)):
        raise ValidationError(
            "برای یک شماره پرونده بیش از یک تصویر انتخاب شده است."
        )

    staged = []

    try:
        for item in parsed:
            staged.append(
                _store_one_photo(
                    item["file"],
                    user_id,
                )
            )

    except Exception:
        delete_photo_batch(staged, user_id)
        raise

    return staged
def verify_photo_batch(entries, user_id):
    """
    Verify staged photo files before preview or commit.
    Returns a list of (entry, path) tuples.
    """

    if not isinstance(entries, (list, tuple)) or not entries:
        raise ValidationError("بسته عکس خالی یا نامعتبر است.")

    verified = []
    now = time.time()

    for entry in entries:
        if not isinstance(entry, dict):
            raise ValidationError("اطلاعات یکی از عکس‌ها معتبر نیست.")

        try:
            owner_id = int(entry["owner_id"])
            created_at = float(entry["created_at"])
            expected_size = int(entry["size"])
            token = entry["token"]
            suffix = entry["suffix"]
            expected_sha256 = entry["sha256"]

        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValidationError("اطلاعات یکی از عکس‌ها ناقص یا نامعتبر است.")

        if owner_id != int(user_id):
            raise ValidationError("دسترسی به فایل‌های این بسته مجاز نیست.")

        if not 0 < created_at <= now + 60:
            raise ValidationError("زمان ثبت یکی از عکس‌ها معتبر نیست.")

        if now - created_at > PHOTO_TTL_SECONDS:
            raise ValidationError(
                "مهلت نگهداری عکس‌ها به پایان رسیده است. لطفاً دوباره بارگذاری کنید."
            )

        if expected_size <= 0 or expected_size > MAX_PHOTO_SIZE:
            raise ValidationError("اندازه یکی از عکس‌ها معتبر نیست.")

        path = _photo_path(user_id, token, suffix)

        if path.is_symlink() or not path.is_file():
            raise ValidationError(
                "یکی از فایل‌های عکس در فضای قرنطینه پیدا نشد."
            )

        if path.stat().st_size != expected_size:
            raise ValidationError(
                "حجم یکی از فایل‌های عکس تغییر کرده است."
            )

        actual_size, actual_sha256 = _hash_file(path)

        if (
            actual_size != expected_size
            or actual_sha256 != expected_sha256
        ):
            raise ValidationError(
                "محتوای یکی از فایل‌های عکس تغییر کرده یا معتبر نیست."
            )

        verified.append((entry, path))

    return verified

def append_photo_batch(existing_entries, new_entries, user_id):
    existing_entries = list(existing_entries or [])
    new_entries = list(new_entries or [])

    if not new_entries:
        raise ValidationError("بسته جدید عکس خالی است.")

    if existing_entries:
        verify_photo_batch(existing_entries, user_id)

    verify_photo_batch(new_entries, user_id)

    combined_entries = existing_entries + new_entries

    if len(combined_entries) > MAX_PHOTO_COUNT:
        raise ValidationError(
            f"تعداد کل عکس‌ها نمی‌تواند بیشتر از {MAX_PHOTO_COUNT} باشد."
        )

    total_size = sum(
        int(entry.get("size", 0))
        for entry in combined_entries
    )

    if total_size > MAX_BATCH_SIZE:
        raise ValidationError(
            "حجم کل عکس‌های انتخاب‌شده از ۱۰۰ مگابایت بیشتر است."
        )

    seen_case_numbers = set()

    for entry in combined_entries:
        case_number = str(entry.get("case_number") or "").strip()

        if case_number in seen_case_numbers:
            raise ValidationError(
                f"شماره پرونده {case_number} در بسته‌های ارسالی تکراری است."
            )

        seen_case_numbers.add(case_number)

    return combined_entries


def _profiles_by_official_number(numbers, *, lock=False):
    """Return unambiguous profiles indexed by official number.

    Legacy columns are queried only as a transition fallback. If more than
    one profile owns a number, fail closed rather than attaching a photo to
    whichever profile happened to be returned last by the database.
    """
    queryset = (
        MemberProfile.objects
        .filter(
            member_type=MemberProfile.MemberType.LAWYER,
            license_number__in=numbers,
        )
        .select_related("user")
        .order_by("pk")
    )
    if lock:
        queryset = queryset.select_for_update()

    indexed = {}
    ambiguous = set()
    for profile in queryset:
        number = profile.license_number
        if not number:
            continue
        if number in indexed and indexed[number].pk != profile.pk:
            ambiguous.add(number)
        else:
            indexed[number] = profile

    if ambiguous:
        sample = ", ".join(sorted(ambiguous)[:10])
        raise ValidationError(
            "شماره پرونده/پروانه به بیش از یک عضو متصل است و تطبیق عکس امن نیست: "
            + sample
        )
    return indexed


def preview_photo_batch(entries, user_id):
    """
    Match staged photos against existing lawyer profiles.
    """

    verified = verify_photo_batch(entries, user_id)

    case_numbers = [
        entry["case_number"]
        for entry, path in verified
    ]

    profiles_by_case = _profiles_by_official_number(case_numbers)

    results = []

    for entry, path in verified:
        profile = profiles_by_case.get(entry["case_number"])

        if profile is None:
            entry["profile_id"] = None

            results.append({
                **entry,
                "license_number": entry.get("license_number") or entry.get("case_number", ""),
                "status": "not_found",
                "profile": None,
                "has_existing_photo": False,
            })
            continue

        entry["profile_id"] = profile.pk
        user = profile.user

        display_name = (
                           f"{(profile.first_name or '').strip()} "
                           f"{(profile.last_name or '').strip()}"
                       ).strip() or user.mobile or user.username

        results.append({
            **entry,
            "license_number": entry.get("license_number") or entry.get("case_number", ""),
            "status": "matched",
            "profile": profile,
            "display_name": display_name,
            "has_existing_photo": bool(profile.profile_photo),
        })

    return results

def _delete_old_photo(storage, name):
    """Delete an old private photo after successful DB commit."""
    if not name:
        return

    try:
        storage.delete(name)
    except Exception:
        logger.exception(
            "Failed to delete replaced lawyer profile photo"
        )


def commit_photo_batch(
    entries,
    user_id,
    *,
    replace_existing=False,
    skip_unmatched=False,
):
    """
    Commit matched lawyer photos transactionally.

    New files are written first.
    Database changes happen atomically.
    Old files are deleted only after successful DB commit.
    """

    verified = verify_photo_batch(entries, user_id)

    case_numbers = [
        entry["case_number"]
        for entry, path in verified
    ]

    if len(case_numbers) != len(set(case_numbers)):
        raise ValidationError(
            "شماره پرونده تکراری در فهرست تصاویر وجود دارد."
        )

    new_files = []
    old_files = []
    unmatched = []

    try:
        with transaction.atomic():

            profiles_by_case = _profiles_by_official_number(
                case_numbers,
                lock=True,
            )

            matched = []

            for entry, path in verified:
                profile = profiles_by_case.get(entry["case_number"])

                if profile is None:
                    unmatched.append(entry["case_number"])
                    continue

                matched.append((entry, path, profile))

            if unmatched and not skip_unmatched:
                raise ValidationError(
                    "برخی تصاویر با پرونده وکلا تطبیق ندارند."
                )

            if not matched:
                raise ValidationError(
                    "هیچ تصویر قابل اتصالی به پرونده وکلا پیدا نشد."
                )

            existing_photos = [
                profile
                for entry, path, profile in matched
                if profile.profile_photo
            ]

            if existing_photos and not replace_existing:
                raise ValidationError(
                    "برخی وکلا عکس قبلی دارند. برای جایگزینی باید "
                    "تأیید صریح مدیر ثبت شود."
                )

            for entry, path, profile in matched:

                storage = profile.profile_photo.storage
                old_name = profile.profile_photo.name

                with path.open("rb") as source:
                    profile.profile_photo.save(
                        entry["original_name"],
                        File(source),
                        save=False,
                    )

                new_name = profile.profile_photo.name

                new_files.append((storage, new_name))

                profile.save(
                    update_fields=[
                        "profile_photo",
                        "updated_at",
                    ]
                )

                if old_name and old_name != new_name:
                    old_files.append((storage, old_name))

            # Old files must never be deleted before DB commit.
            for old_storage, old_name in old_files :
                transaction.on_commit(
                    lambda current_storage=old_storage, name=old_name :
                    _delete_old_photo(current_storage, name)
                )

    except Exception:
        # DB transaction has rolled back before this cleanup.
        for storage, new_name in new_files:
            try:
                storage.delete(new_name)
            except Exception:
                logger.exception(
                    "Failed to clean up uncommitted lawyer photo"
                )
        raise

    return {
        "committed": True,
        "matched_count": len(matched),
        "replaced_count": len(existing_photos),
        "new_photo_count": len(matched) - len(existing_photos),
        "unmatched_count": len(unmatched),
        "unmatched_case_numbers": unmatched,
    }
