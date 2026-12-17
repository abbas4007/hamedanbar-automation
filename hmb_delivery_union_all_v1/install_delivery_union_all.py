from __future__ import annotations

import ast
import hashlib
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path.cwd()
VIEWS = ROOT / "apps" / "secretariat" / "views.py"
EXPECTED_SHA256 = "2ce72daf5f3b65c4e54e5c89d3bc3b1d18a353694bdb5670e56db3fc9a0f38b5"

HELPER = 'def _delivery_querysets_for_user(user) :\n    """Return mutually exclusive unit and personal Delivery inbox branches.\n\n    Delivery.sec_delivery_one_rcpt enforces that a row has exactly one of\n    recipient_unit or recipient_user. The two branches therefore cannot\n    overlap and can safely be combined with UNION ALL.\n    """\n    unit_ids = _accessible_unit_ids(user)\n    base = Delivery.objects.select_related(\n        "letter",\n        "letter__association",\n        "letter__origin_unit",\n        "recipient_unit",\n        "recipient_user",\n        "assigned_by",\n        "parent_delivery",\n    ).order_by()\n\n    unit_deliveries = base.filter(recipient_unit_id__in=unit_ids)\n    personal_deliveries = base.filter(\n        recipient_user_id=user.pk,\n        parent_delivery__recipient_unit_id__in=unit_ids,\n    )\n    return unit_deliveries, personal_deliveries\n\n\n'

NEW_DELIVERY_LIST = '@login_required\ndef delivery_list(request) :\n    """Unified inbox for visible letter deliveries and online requests."""\n    # Keep the existing staff check as the only gateway to letter deliveries.\n    # Leadership and the global superuser may enter this page through their\n    # existing read-only online-request scope, without receiving letter access.\n    has_staff_access = False\n    try:\n        _require_active_staff(request.user)\n        has_staff_access = True\n    except PermissionDenied:\n        pass\n\n    from .online_request_views import _visible_requests\n\n    has_request_access = False\n    try:\n        visible_requests = _visible_requests(request.user).prefetch_related(None)\n        has_request_access = True\n    except PermissionDenied:\n        visible_requests = OnlineRequest.objects.none()\n\n    if not has_staff_access and not has_request_access:\n        raise PermissionDenied("برای مشاهده کارتابل مکاتبات مجوز لازم را ندارید.")\n\n    from .delivery_filtering import filter_delivery_sent_date_range\n    from .online_request_filtering import filter_submission_date_range\n\n    box_choices = (\n        ("action", "نیازمند اقدام"),\n        ("forwarded", "ارجاع\u200cهای من"),\n        ("history", "همه سوابق"),\n    )\n    selected_box = (request.GET.get("box") or "action").strip()\n    valid_boxes = {value for value, _label in box_choices}\n    if selected_box not in valid_boxes:\n        selected_box = "action"\n\n    # Only the actionable delivery inbox uses UNION ALL. Other boxes retain\n    # their existing visibility and issued-record semantics.\n    delivery_query_branches = None\n    if has_staff_access:\n        if selected_box == "action":\n            delivery_query_branches = list(\n                _delivery_querysets_for_user(request.user)\n            )\n            delivery_query_branches = [\n                branch.filter(status__in=(\n                    Delivery.Status.PENDING,\n                    Delivery.Status.RECEIVED,\n                    Delivery.Status.READ,\n                    Delivery.Status.IN_PROGRESS,\n                )).exclude(\n                    Q(parent_delivery__isnull=False, assigned_by_id=request.user.pk)\n                )\n                for branch in delivery_query_branches\n            ]\n            deliveries = Delivery.objects.none()\n        elif selected_box == "forwarded":\n            deliveries = _visible_delivery_details(request.user).filter(\n                assigned_by_id=request.user.pk,\n                parent_delivery__isnull=False,\n            )\n        else:\n            deliveries = _visible_delivery_details(request.user)\n    else:\n        deliveries = Delivery.objects.none()\n\n    if has_request_access and selected_box in ("action", "history"):\n        if selected_box == "action":\n            # RETURNED means the lawyer owes the next response, not Secretariat.\n            online_requests = visible_requests.filter(\n                status__in=(\n                    OnlineRequest.Status.SUBMITTED,\n                    OnlineRequest.Status.IN_REVIEW,\n                )\n            )\n        else:\n            online_requests = visible_requests\n    else:\n        online_requests = OnlineRequest.objects.none()\n\n    # Prefix mixed status choices to avoid collisions such as the two distinct\n    # meanings of "returned". Bare legacy values continue to mean Delivery status.\n    raw_status = (request.GET.get("status") or "").strip()\n    delivery_statuses = {value for value, _label in Delivery.Status.choices}\n    request_statuses = {value for value, _label in OnlineRequest.Status.choices}\n    if raw_status.startswith("delivery:") and raw_status.split(":", 1)[1] in delivery_statuses:\n        selected_status = raw_status\n    elif raw_status.startswith("request:") and raw_status.split(":", 1)[1] in request_statuses:\n        selected_status = raw_status\n    elif raw_status in delivery_statuses:\n        selected_status = f"delivery:{raw_status}"\n    elif raw_status in request_statuses:\n        selected_status = f"request:{raw_status}"\n    else:\n        selected_status = ""\n\n    if selected_status.startswith("delivery:"):\n        selected_delivery_status = selected_status.split(":", 1)[1]\n        if delivery_query_branches is not None:\n            delivery_query_branches = [\n                branch.filter(status=selected_delivery_status)\n                for branch in delivery_query_branches\n            ]\n        else:\n            deliveries = deliveries.filter(status=selected_delivery_status)\n        online_requests = OnlineRequest.objects.none()\n    elif selected_status.startswith("request:"):\n        online_requests = online_requests.filter(\n            status=selected_status.split(":", 1)[1]\n        )\n        delivery_query_branches = None\n        deliveries = Delivery.objects.none()\n\n    query = (request.GET.get("q") or "").strip()\n    if query:\n        delivery_search = (\n            Q(letter__subject__icontains=query)\n            | Q(letter__registration_number__icontains=query)\n            | Q(letter__sender_reference_number__icontains=query)\n            | Q(letter__sender_name__icontains=query)\n            | member_profile_search_q(\n                query,\n                prefix="child_deliveries__recipient_user__member_profile__",\n            )\n        )\n        if delivery_query_branches is not None:\n            # The reverse child-delivery search is multi-valued; de-duplicate\n            # within each recipient branch before UNION ALL.\n            delivery_query_branches = [\n                branch.filter(delivery_search).distinct()\n                for branch in delivery_query_branches\n            ]\n        elif has_staff_access:\n            deliveries = deliveries.filter(delivery_search).distinct()\n        else:\n            deliveries = Delivery.objects.none()\n\n        online_requests = online_requests.filter(\n            Q(reference_code__icontains=query)\n            | Q(subject__icontains=query)\n            | Q(member_profile__first_name__icontains=query)\n            | Q(member_profile__last_name__icontains=query)\n            | Q(member_profile__user__mobile__icontains=query)\n            | Q(member_profile__license_number__icontains=query)\n        )\n\n    date_from_value = (request.GET.get("date_from") or "").strip()\n    date_to_value = (request.GET.get("date_to") or "").strip()\n    date_filter_errors = []\n    if has_staff_access:\n        if delivery_query_branches is not None:\n            filtered_branches = []\n            for branch in delivery_query_branches:\n                filtered_branch, branch_errors = filter_delivery_sent_date_range(\n                    branch,\n                    date_from_value,\n                    date_to_value,\n                )\n                filtered_branches.append(filtered_branch)\n                date_filter_errors.extend(branch_errors)\n            delivery_query_branches = filtered_branches\n        else:\n            deliveries, delivery_date_errors = filter_delivery_sent_date_range(\n                deliveries,\n                date_from_value,\n                date_to_value,\n            )\n            date_filter_errors.extend(delivery_date_errors)\n\n    online_requests, request_date_errors = filter_submission_date_range(\n        online_requests,\n        date_from_value,\n        date_to_value,\n    )\n    date_filter_errors.extend(request_date_errors)\n    for error in dict.fromkeys(date_filter_errors):\n        messages.error(request, error)\n\n    if has_staff_access:\n        # Preserve the centralized confidentiality policy. Apply it separately\n        # to each branch after user filters, then combine only authorized rows.\n        if delivery_query_branches is not None:\n            visible_branches = [\n                filter_visible_content_deliveries(request.user, branch)\n                for branch in delivery_query_branches\n            ]\n            deliveries = visible_branches[0].union(\n                visible_branches[1],\n                all=True,\n            )\n        else:\n            deliveries = filter_visible_content_deliveries(\n                request.user,\n                deliveries,\n            )\n\n    if selected_box == "history" and online_requests.exists():\n        # If the formal letter is already present in the filtered, visible\n        # delivery list, it represents the converted request and prevents a\n        # duplicate row. Otherwise retain the leadership/reception history row.\n        visible_letter_ids = deliveries.order_by().values_list("letter_id", flat=True)\n        online_requests = online_requests.exclude(\n            status=OnlineRequest.Status.REGISTERED,\n            registered_letter_id__in=visible_letter_ids,\n        )\n\n    page_obj = _build_unified_inbox_page(\n        deliveries=deliveries,\n        online_requests=online_requests,\n        user=request.user,\n        page_number=request.GET.get("page"),\n    )\n\n    status_choices = tuple(\n        (f"delivery:{value}", f"نامه · {label}")\n        for value, label in Delivery.Status.choices\n    ) + tuple(\n        (f"request:{value}", f"درخواست برخط · {label}")\n        for value, label in OnlineRequest.Status.choices\n    )\n\n    return render(\n        request,\n        "secretariat/inbox.html",\n        {\n            "page_obj": page_obj,\n            "status_choices": status_choices,\n            "selected_status": selected_status,\n            "query": query,\n            "selected_box": selected_box,\n            "box_choices": box_choices,\n            "date_from": date_from_value,\n            "date_to": date_to_value,\n            "can_create_letters": has_staff_access and bool(_accessible_unit_ids(request.user)),\n        },\n    )\n'


def _line_starts(source: str) -> list[int]:
    starts = [0]
    for index, char in enumerate(source):
        if char == "\n":
            starts.append(index + 1)
    return starts


def build_patch(source: str) -> str:
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    if digest != EXPECTED_SHA256:
        raise RuntimeError(
            "views.py source drift detected. "
            f"Expected {EXPECTED_SHA256}, got {digest}. No files were changed."
        )
    tree = ast.parse(source)
    starts = _line_starts(source)
    visible_node = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_visible_deliveries"
    )
    insert_at = starts[visible_node.lineno - 1]
    if "_delivery_querysets_for_user" in source:
        raise RuntimeError("UNION ALL helper already exists; refusing duplicate patch.")
    source = source[:insert_at] + HELPER + source[insert_at:]

    tree = ast.parse(source)
    starts = _line_starts(source)
    node = next(
        item for item in tree.body
        if isinstance(item, ast.FunctionDef) and item.name == "delivery_list"
    )
    start_line = min([node.lineno] + [decorator.lineno for decorator in node.decorator_list])
    start = starts[start_line - 1]
    end = starts[node.end_lineno] if node.end_lineno < len(starts) else len(source)
    source = source[:start] + NEW_DELIVERY_LIST + source[end:]
    ast.parse(source)
    return source


def main() -> None:
    if not VIEWS.is_file():
        raise SystemExit(f"File not found: {VIEWS}")

    original_bytes = VIEWS.read_bytes()
    had_bom = original_bytes.startswith(b"\xef\xbb\xbf")
    source = original_bytes.decode("utf-8-sig" if had_bom else "utf-8")
    updated = build_patch(source)
    updated_bytes = updated.encode("utf-8-sig" if had_bom else "utf-8")

    backup_root = ROOT / ".delivery-union-all-backups"
    backup_root.mkdir(exist_ok=True)
    backup = backup_root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup.mkdir()
    backup_file = backup / "views.py"
    shutil.copy2(VIEWS, backup_file)

    fd, temp_name = tempfile.mkstemp(prefix="views.py.", suffix=".tmp", dir=VIEWS.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(updated_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, VIEWS)
    except Exception:
        Path(temp_name).unlink(missing_ok=True)
        raise

    print("Installed Delivery Inbox UNION ALL optimization.")
    print(f"Backup: {backup_file.relative_to(ROOT)}")
    print(f"Previous SHA256: {hashlib.sha256(original_bytes).hexdigest()}")
    print(f"New SHA256: {hashlib.sha256(updated_bytes).hexdigest()}")
    print("Changed file: apps/secretariat/views.py")
    print("No model, migration, database row, or persistent index was modified.")


if __name__ == "__main__":
    main()
