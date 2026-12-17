from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.db.models import Q


@dataclass(frozen=True)
class BenchmarkCase:
    name: str
    queryset_factory: Any


class Command(BaseCommand):
    help = (
        "Compare current vs candidate secretariat indexes on PostgreSQL temporary "
        "tables using the project's Django ORM query shapes. All generated data "
        "lives in temporary tables and is dropped automatically."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--rows",
            nargs="+",
            type=int,
            default=[10_000, 100_000],
            help="Synthetic rows per table; default: 10000 100000",
        )

    def handle(self, *args, **options):
        connection = connections["default"]
        if connection.vendor != "postgresql":
            raise CommandError("این بنچمارک فقط برای PostgreSQL طراحی شده است.")

        row_counts = options["rows"]
        if not row_counts or any(n < 1_000 or n > 1_000_000 for n in row_counts):
            raise CommandError("هر مقدار --rows باید بین 1000 و 1000000 باشد.")

        # Import after Django has initialized the project apps.
        from apps.secretariat.models import Delivery, DeliveryEvent
        from apps.secretariat.online_request_models import OnlineRequest, OnlineRequestEvent
        from apps.secretariat.workflow_models import WorkflowActionLog

        self.stdout.write(self.style.SUCCESS(
            "Benchmark uses PostgreSQL TEMP tables with the real Django model table names."
        ))
        self.stdout.write(
            "No application rows, migrations, or persistent indexes are created or changed."
        )

        models = {
            "workflow": WorkflowActionLog,
            "delivery": Delivery,
            "delivery_event": DeliveryEvent,
            "request": OnlineRequest,
            "request_event": OnlineRequestEvent,
        }

        for row_count in row_counts:
            self.stdout.write("\n" + self.style.MIGRATE_HEADING(
                f"Synthetic scale: {row_count:,} rows per table"
            ))
            with transaction.atomic(using="default"):
                self._create_temp_tables(connection, models)
                self._load_temp_data(connection, models, row_count)
                self._analyze_temp_tables(connection, models)

                cases = self._build_cases(models)
                self.stdout.write("\nBASELINE: current production index patterns")
                for case in cases:
                    self._print_plan(connection, case, "baseline")

                self._create_candidate_indexes(connection, models)
                self._analyze_temp_tables(connection, models)

                self.stdout.write("\nCANDIDATE: after adding the proposed indexes")
                for case in cases:
                    self._print_plan(connection, case, "candidate")

            self.stdout.write(self.style.SUCCESS(
                f"Temporary benchmark objects for {row_count:,} rows were dropped at transaction end."
            ))

        self.stdout.write(self.style.SUCCESS("Benchmark finished."))

    @staticmethod
    def _table(model, connection):
        return connection.ops.quote_name(model._meta.db_table)

    def _create_temp_tables(self, connection, models):
        q = connection.ops.quote_name
        ddl = {
            "workflow": """(
                id BIGINT PRIMARY KEY,
                workflow_run_id BIGINT NOT NULL,
                to_stage_id BIGINT NOT NULL,
                actor_id BIGINT NOT NULL,
                occurred_at TIMESTAMPTZ NOT NULL
            )""",
            "delivery": """(
                id BIGINT PRIMARY KEY,
                recipient_unit_id BIGINT NULL,
                recipient_user_id BIGINT NULL,
                status VARCHAR(16) NOT NULL,
                sent_at TIMESTAMPTZ NOT NULL,
                parent_delivery_id BIGINT NULL,
                assigned_by_id BIGINT NULL
            )""",
            "delivery_event": """(
                id BIGINT PRIMARY KEY,
                delivery_id BIGINT NOT NULL,
                event_type VARCHAR(32) NOT NULL,
                occurred_at TIMESTAMPTZ NOT NULL
            )""",
            "request": """(
                id BIGINT PRIMARY KEY,
                association_id BIGINT NOT NULL,
                assigned_to_id BIGINT NULL,
                status VARCHAR(16) NOT NULL,
                submitted_at TIMESTAMPTZ NOT NULL
            )""",
            "request_event": """(
                id BIGINT PRIMARY KEY,
                online_request_id BIGINT NOT NULL,
                event_type VARCHAR(32) NOT NULL,
                occurred_at TIMESTAMPTZ NOT NULL
            )""",
        }
        with connection.cursor() as cursor:
            for key, model in models.items():
                table = self._table(model, connection)
                cursor.execute(f"CREATE TEMP TABLE {table} {ddl[key]} ON COMMIT DROP")

            # These are the relevant existing indexes currently present in the
            # user's PostgreSQL output, reproduced on the temporary tables.
            base_indexes = {
                "workflow": [
                    ("bench_wf_run_time_idx", "workflow_run_id, occurred_at"),
                    ("bench_wf_run_fk_idx", "workflow_run_id"),
                    ("bench_wf_stage_fk_idx", "to_stage_id"),
                ],
                "delivery": [
                    ("bench_del_unit_box_idx", "recipient_unit_id, status, sent_at"),
                    ("bench_del_user_box_idx", "recipient_user_id, status, sent_at"),
                    ("bench_del_unit_fk_idx", "recipient_unit_id"),
                    ("bench_del_user_fk_idx", "recipient_user_id"),
                ],
                "delivery_event": [
                    ("bench_event_delivery_fk_idx", "delivery_id"),
                    ("bench_event_type_idx", "event_type"),
                    ("bench_event_time_idx", "occurred_at"),
                ],
                "request": [
                    ("bench_req_assoc_status_idx", "association_id, status, submitted_at"),
                    ("bench_req_assign_fk_idx", "assigned_to_id"),
                    ("bench_req_assoc_fk_idx", "association_id"),
                ],
                "request_event": [
                    ("bench_reqevent_req_time_idx", "online_request_id, occurred_at"),
                    ("bench_reqevent_req_fk_idx", "online_request_id"),
                    ("bench_reqevent_type_idx", "event_type"),
                    ("bench_reqevent_time_idx", "occurred_at"),
                ],
            }
            for key, model in models.items():
                table = self._table(model, connection)
                for index_name, fields in base_indexes[key]:
                    cursor.execute(
                        f"CREATE INDEX {q(index_name)} ON {table} ({fields})"
                    )

    def _load_temp_data(self, connection, models, rows):
        q = connection.ops.quote_name
        insert_sql = {
            "workflow": """INSERT INTO {table}
                (id, workflow_run_id, to_stage_id, actor_id, occurred_at)
                SELECT g, ((g::bigint * 48271) %% 5000) + 1,
                       ((g::bigint * 69621 + 15) %% 20) + 1,
                       ((g::bigint * 37) %% 500) + 1,
                       NOW() - (((g::bigint * 7919) %% 1000000) * INTERVAL '1 second')
                FROM generate_series(1, %s) AS s(g)""",
            "delivery": """INSERT INTO {table}
                (id, recipient_unit_id, recipient_user_id, status, sent_at,
                 parent_delivery_id, assigned_by_id)
                SELECT g,
                       CASE WHEN g %% 2 = 0 THEN ((g::bigint * 13) %% 100) + 1 ELSE NULL END,
                       CASE WHEN g %% 2 = 1 THEN ((g::bigint * 17) %% 200) + 1 ELSE NULL END,
                       (ARRAY['pending','received','read','in_progress','completed'])[((g - 1) %% 5) + 1],
                       NOW() - (((g::bigint * 3571) %% 1000000) * INTERVAL '1 second'),
                       CASE WHEN g %% 4 IN (0, 3) AND g > 1 THEN g - 1 ELSE NULL END,
                       ((g::bigint * 19) %% 500) + 1
                FROM generate_series(1, %s) AS s(g)""",
            "delivery_event": """INSERT INTO {table}
                (id, delivery_id, event_type, occurred_at)
                SELECT g, ((g::bigint * 23) %% 5000) + 1,
                       (ARRAY['created','received','viewed','forwarded','completed','returned'])[((g - 1) %% 6) + 1],
                       NOW() - (((g::bigint * 3253) %% 1000000) * INTERVAL '1 second')
                FROM generate_series(1, %s) AS s(g)""",
            "request": """INSERT INTO {table}
                (id, association_id, assigned_to_id, status, submitted_at)
                SELECT g, ((g::bigint * 31) %% 20) + 1,
                       CASE WHEN g %% 7 = 0 THEN NULL ELSE ((g::bigint * 17) %% 200) + 1 END,
                       (ARRAY['submitted','in_review','returned','registered','rejected'])[((g / 20) %% 5) + 1],
                       NOW() - (((g::bigint * 1877) %% 1000000) * INTERVAL '1 second')
                FROM generate_series(1, %s) AS s(g)""",
            "request_event": """INSERT INTO {table}
                (id, online_request_id, event_type, occurred_at)
                SELECT g, ((g::bigint * 19) %% 5000) + 1,
                       (ARRAY['submitted','review_started','assignment_pending','assigned','reassigned','returned','rejected'])[((g + 2) %% 7) + 1],
                       NOW() - (((g::bigint * 1543) %% 1000000) * INTERVAL '1 second')
                FROM generate_series(1, %s) AS s(g)""",
        }
        with connection.cursor() as cursor:
            for key, model in models.items():
                table = self._table(model, connection)
                cursor.execute(insert_sql[key].format(table=table), [rows])

    def _analyze_temp_tables(self, connection, models):
        with connection.cursor() as cursor:
            for model in models.values():
                cursor.execute(f"ANALYZE {self._table(model, connection)}")

    def _build_cases(self, models):
        from apps.secretariat.models import Delivery, DeliveryEvent
        from apps.secretariat.online_request_models import OnlineRequest, OnlineRequestEvent
        from apps.secretariat.workflow_models import WorkflowActionLog

        open_delivery_statuses = [
            Delivery.Status.PENDING,
            Delivery.Status.RECEIVED,
            Delivery.Status.READ,
            Delivery.Status.IN_PROGRESS,
        ]

        return [
            BenchmarkCase(
                "workflow_previous_actor",
                lambda: WorkflowActionLog.objects.using("default")
                    .filter(workflow_run_id=42, to_stage_id=7)
                    .order_by("-occurred_at", "-pk")
                    .values_list("actor_id", flat=True)[:1],
            ),
            BenchmarkCase(
                "delivery_unit_action_inbox",
                lambda: Delivery.objects.using("default")
                    .filter(recipient_unit_id=7, status__in=open_delivery_statuses)
                    .exclude(Q(parent_delivery_id__isnull=False, assigned_by_id=13))
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_personal_inbox_branch",
                lambda: Delivery.objects.using("default")
                    .filter(recipient_user_id=72, parent_delivery__recipient_unit_id__in=[7])
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_event_history",
                lambda: DeliveryEvent.objects.using("default")
                    .filter(delivery_id=42)
                    .order_by("occurred_at", "pk")
                    .values_list("pk", flat=True)[:50],
            ),
            BenchmarkCase(
                "online_request_association_history",
                lambda: OnlineRequest.objects.using("default")
                    .filter(association_id=5)
                    .order_by("-submitted_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_association_action_queue",
                lambda: OnlineRequest.objects.using("default")
                    .filter(association_id=5, status__in=[
                        OnlineRequest.Status.SUBMITTED,
                        OnlineRequest.Status.IN_REVIEW,
                    ])
                    .order_by("-submitted_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_receptionist_queue",
                lambda: OnlineRequest.objects.using("default")
                    .filter(assigned_to_id=17, association_id=9)
                    .order_by("-submitted_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_pending_event_exists",
                lambda: OnlineRequestEvent.objects.using("default")
                    .filter(
                        online_request_id=42,
                        event_type=OnlineRequestEvent.Type.ASSIGNMENT_PENDING,
                    )
                    .order_by()
                    .values_list("pk", flat=True)[:1],
            ),
        ]

    def _create_candidate_indexes(self, connection, models):
        q = connection.ops.quote_name
        candidates = {
            "workflow": [("sec_wf_prev_actor_idx", "workflow_run_id, to_stage_id, occurred_at DESC, id DESC")],
            "delivery": [
                ("sec_del_unit_sort_idx", "recipient_unit_id, sent_at DESC, id DESC"),
                ("sec_del_user_sort_idx", "recipient_user_id, sent_at DESC, id DESC"),
            ],
            "delivery_event": [("sec_event_del_time_idx", "delivery_id, occurred_at, id")],
            "request": [
                ("onreq_assoc_recent_idx", "association_id, submitted_at DESC, id DESC"),
                ("onreq_assign_recent_idx", "assigned_to_id, association_id, submitted_at DESC, id DESC"),
            ],
            "request_event": [("onreq_event_latest_idx", "online_request_id, event_type, occurred_at DESC, id DESC")],
        }
        keys_by_model = {
            "workflow": "workflow",
            "delivery": "delivery",
            "delivery_event": "delivery_event",
            "request": "request",
            "request_event": "request_event",
        }
        model_by_key = {
            "workflow": models["workflow"],
            "delivery": models["delivery"],
            "delivery_event": models["delivery_event"],
            "request": models["request"],
            "request_event": models["request_event"],
        }
        with connection.cursor() as cursor:
            for key, indexes in candidates.items():
                table = self._table(model_by_key[key], connection)
                for name, fields in indexes:
                    cursor.execute(
                        f"CREATE INDEX {q(name)} ON {table} ({fields})"
                    )

    def _print_plan(self, connection, case, stage):
        queryset = case.queryset_factory()
        plan_json = queryset.explain(
            analyze=True,
            buffers=True,
            format="JSON",
            verbose=False,
        )
        try:
            data = json.loads(plan_json)
            root = data[0]["Plan"]
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise CommandError(f"خروجی EXPLAIN برای {case.name} قابل خواندن نیست: {exc}")

        scans = []
        sorts = []

        def walk(node):
            node_type = node.get("Node Type", "?")
            if "Scan" in node_type:
                scans.append(
                    f"{node_type}:{node.get('Relation Name', '?')}"
                    + (f"[{node['Index Name']}]" if node.get("Index Name") else "")
                )
            if node_type == "Sort":
                sorts.append(node.get("Sort Method", "Sort"))
            for child in node.get("Plans", []):
                walk(child)

        walk(root)
        execution_ms = root.get("Actual Total Time", 0.0)
        rows = root.get("Actual Rows", 0)
        loops = root.get("Actual Loops", 1)
        shared_hit = root.get("Shared Hit Blocks", 0)
        shared_read = root.get("Shared Read Blocks", 0)
        planning_ms = data[0].get("Planning Time", 0.0)
        scan_text = ", ".join(scans) if scans else "No scan node found"
        sort_text = ", ".join(sorts) if sorts else "no explicit sort"

        label = "BASE" if stage == "baseline" else "CANDIDATE"
        self.stdout.write(
            f"[{label}] {case.name}: {scan_text}; {sort_text}; "
            f"rows={rows}; loops={loops}; execution={execution_ms:.3f} ms; "
            f"planning={planning_ms:.3f} ms; shared_hit={shared_hit}; shared_read={shared_read}"
        )
