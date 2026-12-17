from __future__ import annotations

from datetime import datetime
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.db import connections
from django.db.models import Q
from django.utils import timezone


class SelectCapture:
    """Capture SELECT statements executed while building and fetching one inbox page."""

    def __init__(self):
        self.statements = []

    def __call__(self, execute, sql, params, many, context):
        normalized = sql.lstrip().upper()
        if normalized.startswith("SELECT") or normalized.startswith("WITH"):
            self.statements.append((sql, params))
        return execute(sql, params, many, context)


class Command(BaseCommand):
    help = (
        "Run the real staff inbox ORM flow for a user, capture its SELECTs, "
        "and write EXPLAIN ANALYZE / BUFFERS plans. PostgreSQL only."
    )

    def add_arguments(self, parser):
        parser.add_argument("--user-id", type=int, default=None)
        parser.add_argument("--username", default="")
        parser.add_argument("--page", default="1")
        parser.add_argument("--query", default="")
        parser.add_argument("--delivery-status", default="")
        parser.add_argument("--date-from", default="")
        parser.add_argument("--date-to", default="")
        parser.add_argument("--output", default="")
        parser.add_argument(
            "--explain-all-selects",
            action="store_true",
            help="Also explain auxiliary SELECTs used for access/confidentiality checks.",
        )

    def handle(self, *args, **options):
        alias = "default"
        connection = connections[alias]
        if connection.vendor != "postgresql":
            raise CommandError(
                f"Database '{alias}' is {connection.vendor!r}; PostgreSQL is required."
            )

        User = get_user_model()
        user_id = options["user_id"]
        username = (options["username"] or "").strip()
        if bool(user_id) == bool(username):
            raise CommandError("Pass exactly one of --user-id or --username.")
        try:
            if user_id:
                user = User.objects.using(alias).get(pk=user_id)
            else:
                user = User.objects.using(alias).get(username=username)
        except User.DoesNotExist as exc:
            identity = f"id={user_id}" if user_id else f"username={username!r}"
            raise CommandError(f"User {identity} was not found.") from exc

        # Import lazily so Django app initialization and model loading are complete.
        from apps.secretariat.models import Delivery, OnlineRequest
        from apps.secretariat.views import (
            _build_unified_inbox_page,
            _delivery_querysets_for_user,
            _require_active_staff,
        )
        from apps.secretariat.confidentiality import filter_visible_content_deliveries
        from apps.secretariat.delivery_filtering import filter_delivery_sent_date_range
        from apps.secretariat.online_request_filtering import filter_submission_date_range
        from apps.members.utils import member_profile_search_q
        from apps.secretariat.online_request_views import _visible_requests

        try:
            _require_active_staff(user)
        except PermissionDenied as exc:
            raise CommandError(
                "این کاربر دسترسی فعال کارکنان به کارتابل نامه‌ها را ندارد."
            ) from exc

        raw_query = (options["query"] or "").strip()
        delivery_status = (options["delivery_status"] or "").strip()
        valid_delivery_statuses = {value for value, _ in Delivery.Status.choices}
        if delivery_status and delivery_status not in valid_delivery_statuses:
            raise CommandError(
                "Invalid --delivery-status. Valid values: "
                + ", ".join(sorted(valid_delivery_statuses))
            )

        capture = SelectCapture()
        query_errors = []
        delivery_queryset = Delivery.objects.using(alias).none()
        online_requests = OnlineRequest.objects.using(alias).none()

        # This follows delivery_list(box=action): same branch filters,
        # search/date handling, confidentiality policy, UNION ALL and page builder.
        with connection.execute_wrapper(capture):
            branches = list(_delivery_querysets_for_user(user))
            actionable_statuses = (
                Delivery.Status.PENDING,
                Delivery.Status.RECEIVED,
                Delivery.Status.READ,
                Delivery.Status.IN_PROGRESS,
            )
            branches = [
                branch.using(alias)
                .filter(status__in=actionable_statuses)
                .exclude(
                    Q(parent_delivery__isnull=False, assigned_by_id=user.pk)
                )
                for branch in branches
            ]

            if delivery_status:
                branches = [branch.filter(status=delivery_status) for branch in branches]

            if raw_query:
                delivery_search = (
                    Q(letter__subject__icontains=raw_query)
                    | Q(letter__registration_number__icontains=raw_query)
                    | Q(letter__sender_reference_number__icontains=raw_query)
                    | Q(letter__sender_name__icontains=raw_query)
                    | member_profile_search_q(
                        raw_query,
                        prefix="child_deliveries__recipient_user__member_profile__",
                    )
                )
                branches = [
                    branch.filter(delivery_search).distinct() for branch in branches
                ]

            filtered_branches = []
            for branch in branches:
                filtered_branch, errors = filter_delivery_sent_date_range(
                    branch,
                    options["date_from"].strip(),
                    options["date_to"].strip(),
                )
                filtered_branches.append(filtered_branch)
                query_errors.extend(errors)
            branches = filtered_branches

            # Apply the same centralized confidentiality/content-visibility policy
            # independently to each branch, exactly as delivery_list does.
            visible_branches = [
                filter_visible_content_deliveries(user, branch)
                for branch in branches
            ]
            delivery_queryset = visible_branches[0].union(
                visible_branches[1],
                all=True,
            )

            # Include the online-request half of the same unified action inbox.
            try:
                visible_requests = _visible_requests(user).using(alias).prefetch_related(None)
            except PermissionDenied:
                visible_requests = OnlineRequest.objects.using(alias).none()
            online_requests = visible_requests.filter(
                status__in=(
                    OnlineRequest.Status.SUBMITTED,
                    OnlineRequest.Status.IN_REVIEW,
                )
            )
            if raw_query:
                online_requests = online_requests.filter(
                    Q(reference_code__icontains=raw_query)
                    | Q(subject__icontains=raw_query)
                    | Q(member_profile__first_name__icontains=raw_query)
                    | Q(member_profile__last_name__icontains=raw_query)
                    | Q(member_profile__user__mobile__icontains=raw_query)
                    | Q(member_profile__license_number__icontains=raw_query)
                )
            online_requests, request_date_errors = filter_submission_date_range(
                online_requests,
                options["date_from"].strip(),
                options["date_to"].strip(),
            )
            query_errors.extend(request_date_errors)

            page = _build_unified_inbox_page(
                deliveries=delivery_queryset,
                online_requests=online_requests,
                user=user,
                page_number=options["page"],
            )

        # The page builder above executed the real total-count and bounded fetch
        # queries. EXPLAIN ANALYZE re-runs each captured SELECT, but never writes data.
        plans = []
        with connection.cursor() as cursor:
            for index, (sql, params) in enumerate(capture.statements, start=1):
                normalized = sql.lstrip().upper()
                is_core = (
                    "SECRETARIAT_DELIVERY" in sql.lower()
                    or "SECRETARIAT_ONLINEREQUEST" in sql.lower()
                )
                if not is_core and not options["explain_all_selects"]:
                    continue
                try:
                    cursor.execute(
                        "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, SETTINGS, FORMAT TEXT) " + sql,
                        params,
                    )
                    plan_text = "\n".join(str(row[0]) for row in cursor.fetchall())
                except Exception as exc:  # Keep the remaining plans available.
                    plan_text = f"EXPLAIN FAILED: {type(exc).__name__}: {exc}"
                plans.append((index, sql, params, plan_text))

        page_entries = list(page.object_list)
        delivery_rows = sum(1 for entry in page_entries if entry.kind == "delivery")
        request_rows = sum(1 for entry in page_entries if entry.kind == "online_request")
        generated_at = timezone.localtime().isoformat()
        output = []
        output.append("HAMEDAN BAR — REAL UNIFIED INBOX QUERY PLAN")
        output.append("=" * 78)
        output.append(f"Generated: {generated_at}")
        output.append(f"Database alias/vendor: {alias}/{connection.vendor}")
        output.append(f"PostgreSQL server version: {connection.pg_version}")
        import django
        output.append(f"Django: {django.get_version()}")
        output.append(f"User id: {user.pk}")
        output.append(f"Page: {page.number}; page size: {page.paginator.per_page}")
        output.append(f"Unified inbox total rows: {page.paginator.count}")
        output.append(f"Rows on this page: deliveries={delivery_rows}, online_requests={request_rows}")
        output.append("Box: action; delivery branch combination: UNION ALL")
        output.append(f"Delivery status filter: {delivery_status or '(default actionable statuses)'}")
        output.append(f"Search query supplied: {'yes' if raw_query else 'no'}")
        output.append(f"Date range: {options['date_from'] or '(none)'} .. {options['date_to'] or '(none)'}")
        output.append(f"Captured SELECT/WITH statements: {len(capture.statements)}")
        output.append(f"Plans generated: {len(plans)}")
        if query_errors:
            output.append("Filter warnings:")
            output.extend(f"- {error}" for error in dict.fromkeys(query_errors))
        output.append("")

        for plan_index, sql, params, plan_text in plans:
            output.append("-" * 78)
            output.append(f"QUERY #{plan_index}")
            output.append("SQL:")
            output.append(sql.strip())
            output.append(f"PARAMS: {params!r}")
            output.append("EXPLAIN ANALYZE:")
            output.append(plan_text)
            output.append("")

        output.append("NOTES:")
        output.append("1. EXPLAIN ANALYZE executes each captured SELECT again; it does not modify rows.")
        output.append("2. Plans include the authorization/confidentiality scans and the unified page queries.")
        output.append("3. This run targets box=action and reproduces the current delivery_list query path.")

        rendered = "\n".join(output)
        self.stdout.write(rendered)

        output_path = options["output"].strip()
        if output_path:
            path = Path(output_path).expanduser()
        else:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = Path("var") / "diagnostics" / f"delivery_inbox_explain_u{user.pk}_{timestamp}.txt"
        if not path.is_absolute():
            path = Path.cwd() / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"\nSaved report: {path}"))
