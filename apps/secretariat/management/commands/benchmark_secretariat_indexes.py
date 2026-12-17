from __future__ import annotations

import json
from dataclasses import dataclass
from statistics import median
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
        "Repeatable PostgreSQL benchmark for secretariat indexes. Uses TEMP tables, "
        "independent synthetic distributions, real Django ORM query shapes (including OR, OR-without-DISTINCT, UNION ALL and UNION-subquery alternatives), and "
        "median EXPLAIN (ANALYZE, BUFFERS) measurements."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--rows", nargs="+", type=int, default=[100_000],
            help="Synthetic rows per table; default: 100000",
        )
        parser.add_argument(
            "--repeats", type=int, default=7,
            help="Measured runs per query and stage (3-25); default: 7",
        )

    def handle(self, *args, **options):
        connection = connections["default"]
        if connection.vendor != "postgresql":
            raise CommandError("این بنچمارک فقط برای PostgreSQL طراحی شده است.")

        row_counts = options["rows"]
        repeats = options["repeats"]
        if not row_counts or any(n < 1_000 or n > 1_000_000 for n in row_counts):
            raise CommandError("هر مقدار --rows باید بین 1000 و 1000000 باشد.")
        if not 3 <= repeats <= 25:
            raise CommandError("--repeats باید بین 3 و 25 باشد.")

        from apps.secretariat.models import Delivery, DeliveryEvent, Letter
        from apps.secretariat.online_request_models import OnlineRequest, OnlineRequestEvent
        from apps.secretariat.workflow_models import WorkflowActionLog
        from apps.organizations.models import OrganizationalUnit

        models = {
            "workflow": WorkflowActionLog,
            "delivery": Delivery,
            "delivery_event": DeliveryEvent,
            "request": OnlineRequest,
            "request_event": OnlineRequestEvent,
            "letter": Letter,
            "unit": OrganizationalUnit,
        }

        self.stdout.write(self.style.SUCCESS(
            "Repeatable PostgreSQL benchmark: randomized TEMP data; median timings; shared + local buffers."
        ))
        self.stdout.write(
            "Persistent application rows, migrations, and indexes are not modified."
        )
        self.stdout.write(f"Warm-up: 1 run per query/stage; measured repetitions: {repeats}.")

        for row_count in row_counts:
            self.stdout.write("\n" + self.style.MIGRATE_HEADING(
                f"Synthetic scale: {row_count:,} rows per table"
            ))
            with transaction.atomic(using="default"):
                self._create_temp_tables(connection, models)
                self._load_temp_data(connection, models, row_count)
                self._seed_workflow_lookup_hit(connection, models, row_count)
                self._analyze_temp_tables(connection, models)
                cases = self._build_cases(models)

                self.stdout.write("\nBASELINE: current index patterns")
                baseline = {}
                for case in cases:
                    baseline[case.name] = self._measure_case(
                        connection, case, "BASE", repeats
                    )

                self._create_candidate_indexes(connection, models)
                self._analyze_temp_tables(connection, models)

                self.stdout.write("\nCANDIDATE: current + proposed indexes")
                candidate = {}
                for case in cases:
                    candidate[case.name] = self._measure_case(
                        connection, case, "CANDIDATE", repeats
                    )

                self.stdout.write("\nCOMPARISON: candidate median / baseline median")
                for case in cases:
                    b = baseline[case.name]["execution_median"]
                    c = candidate[case.name]["execution_median"]
                    if b > 0:
                        ratio = c / b
                        direction = "faster" if ratio < 0.95 else "slower" if ratio > 1.05 else "similar"
                        self.stdout.write(
                            f"{case.name}: {ratio:.2f}x baseline ({direction}); "
                            f"BASE={b:.3f} ms; CANDIDATE={c:.3f} ms"
                        )

                self._create_updated_at_experimental_indexes(connection, models)
                self._analyze_temp_tables(connection, models)
                updated_cases = [
                    case for case in cases
                    if case.name in {
                        "online_request_visible_receptionist_scope",
                        "online_request_unified_action_inbox_updated_at",
                    }
                ]
                self.stdout.write("\nEXPERIMENTAL: additional OnlineRequest updated_at indexes (TEMP only)")
                experimental = {}
                for case in updated_cases:
                    experimental[case.name] = self._measure_case(
                        connection, case, "UPDATED_AT", repeats
                    )
                self.stdout.write("\nCOMPARISON: updated_at experiment / current candidate")
                for case in updated_cases:
                    c = candidate[case.name]["execution_median"]
                    e = experimental[case.name]["execution_median"]
                    if c > 0:
                        self.stdout.write(
                            f"{case.name}: {e / c:.2f}x candidate; "
                            f"CANDIDATE={c:.3f} ms; UPDATED_AT={e:.3f} ms"
                        )

            self.stdout.write(self.style.SUCCESS(
                f"Temporary benchmark objects for {row_count:,} rows were dropped."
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
                letter_id BIGINT NOT NULL,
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
                submitted_at TIMESTAMPTZ NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL
            )""",
            "request_event": """(
                id BIGINT PRIMARY KEY,
                online_request_id BIGINT NOT NULL,
                event_type VARCHAR(32) NOT NULL,
                occurred_at TIMESTAMPTZ NOT NULL
            )""",
            "letter": """(id BIGINT PRIMARY KEY, status VARCHAR(16) NOT NULL)""",
            "unit": """(id BIGINT PRIMARY KEY, code VARCHAR(64) NOT NULL)""",
        }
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
                ("bench_del_parent_fk_idx", "parent_delivery_id"),
                ("bench_del_letter_fk_idx", "letter_id"),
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
            "letter": [("bench_letter_status_idx", "status")],
            "unit": [("bench_unit_code_idx", "code")],
        }
        with connection.cursor() as cursor:
            # Fixed seed makes the same TEMP data reproducible for each run.
            cursor.execute("SELECT setseed(0.314159)")
            for key, model in models.items():
                table = self._table(model, connection)
                cursor.execute(f"CREATE TEMP TABLE {table} {ddl[key]} ON COMMIT DROP")
                for index_name, fields in base_indexes[key]:
                    cursor.execute(
                        f"CREATE INDEX {q(index_name)} ON {table} ({fields})"
                    )

    def _load_temp_data(self, connection, models, rows):
        inserts = {
            "workflow": """INSERT INTO {table}
                (id, workflow_run_id, to_stage_id, actor_id, occurred_at)
                SELECT g,
                       1 + floor(random() * 5000)::bigint,
                       1 + floor(random() * 20)::bigint,
                       1 + floor(random() * 500)::bigint,
                       NOW() - random() * INTERVAL '1000000 seconds'
                FROM generate_series(1, %s) AS s(g)""",
            "delivery": """INSERT INTO {table}
                (id, letter_id, recipient_unit_id, recipient_user_id, status, sent_at,
                 parent_delivery_id, assigned_by_id)
                SELECT g,
                       1 + floor(random() * %s)::bigint,
                       CASE WHEN r.recipient_roll < 0.5
                            THEN 1 + floor(r.unit_roll * 100)::bigint ELSE NULL END,
                       CASE WHEN r.recipient_roll < 0.5
                            THEN NULL ELSE 1 + floor(r.user_roll * 200)::bigint END,
                       (ARRAY['pending','received','read','in_progress','completed','forwarded'])[
                            1 + floor(r.status_roll * 6)::int],
                       NOW() - r.time_roll * INTERVAL '1000000 seconds',
                       CASE WHEN g > 1 AND r.parent_roll < 0.25
                            THEN 1 + floor(r.parent_id_roll * (g - 1))::bigint ELSE NULL END,
                       1 + floor(r.actor_roll * 500)::bigint
                FROM generate_series(1, %s) AS s(g)
                CROSS JOIN LATERAL (
                    SELECT random() AS recipient_roll, random() AS unit_roll,
                           random() AS user_roll, random() AS status_roll,
                           random() AS time_roll, random() AS parent_roll,
                           random() AS parent_id_roll, random() AS actor_roll
                    WHERE g > 0
                ) AS r""",
            "delivery_event": """INSERT INTO {table}
                (id, delivery_id, event_type, occurred_at)
                SELECT g,
                       1 + floor(random() * 5000)::bigint,
                       (ARRAY['created','received','viewed','forwarded','completed','returned'])[
                            1 + floor(random() * 6)::int],
                       NOW() - random() * INTERVAL '1000000 seconds'
                FROM generate_series(1, %s) AS s(g)""",
            "request": """INSERT INTO {table}
                (id, association_id, assigned_to_id, status, submitted_at, updated_at)
                SELECT g,
                       1 + floor(random() * 20)::bigint,
                       CASE WHEN random() < 0.9
                            THEN 1 + floor(random() * 200)::bigint ELSE NULL END,
                       (ARRAY['submitted','in_review','returned','registered','rejected'])[
                            1 + floor(random() * 5)::int],
                       NOW() - random() * INTERVAL '1000000 seconds',
                       NOW() - random() * INTERVAL '1000000 seconds'
                FROM generate_series(1, %s) AS s(g)""",
            "request_event": """INSERT INTO {table}
                (id, online_request_id, event_type, occurred_at)
                SELECT g,
                       1 + floor(random() * 5000)::bigint,
                       (ARRAY['submitted','review_started','assignment_pending','assigned','reassigned','returned','rejected'])[
                            1 + floor(random() * 7)::int],
                       NOW() - random() * INTERVAL '1000000 seconds'
                FROM generate_series(1, %s) AS s(g)""",
            "letter": """INSERT INTO {table} (id, status)
                SELECT g, CASE WHEN random() < 0.42 THEN 'registered'
                               WHEN random() < 0.75 THEN 'archived' ELSE 'draft' END
                FROM generate_series(1, %s) AS s(g)""",
            "unit": """INSERT INTO {table} (id, code)
                SELECT g, CASE WHEN g = 7 THEN 'secretariat' ELSE 'unit_' || g::text END
                FROM generate_series(1, 100) AS s(g)""",
        }
        with connection.cursor() as cursor:
            for key, model in models.items():
                table = self._table(model, connection)
                if key == "delivery":
                    cursor.execute(inserts[key].format(table=table), [rows, rows])
                elif key == "unit":
                    cursor.execute(inserts[key].format(table=table), [])
                else:
                    cursor.execute(inserts[key].format(table=table), [rows])
            # Make the sampled direct-member inbox realistic and guaranteed to have hits:
            # child notices addressed to user 72 point to a Secretariat parent delivery.
            delivery_table = self._table(models["delivery"], connection)
            cursor.execute(f"""WITH parents AS (
                    SELECT id, row_number() OVER (ORDER BY id) AS rn,
                           count(*) OVER () AS total
                    FROM {delivery_table} WHERE recipient_unit_id = 7
                ), children AS (
                    SELECT id, row_number() OVER (ORDER BY id) AS rn
                    FROM {delivery_table}
                    WHERE recipient_user_id = 72 AND recipient_unit_id IS NULL
                )
                UPDATE {delivery_table} AS child
                SET parent_delivery_id = parent.id
                FROM children
                JOIN parents AS parent
                  ON parent.rn = 1 + ((children.rn - 1) % parent.total)
                WHERE child.id = children.id""")

    def _seed_workflow_lookup_hit(self, connection, models, rows):
        """Guarantee indexed latest-actor lookups return matching rows."""
        table = self._table(models["workflow"], connection)
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} (id, workflow_run_id, to_stage_id, actor_id, occurred_at) "
                "SELECT %s + g, 42, 7, 1 + g, NOW() - g * INTERVAL '1 second' "
                "FROM generate_series(1, 20) AS s(g)",
                [rows],
            )

    def _analyze_temp_tables(self, connection, models):
        with connection.cursor() as cursor:
            for model in models.values():
                cursor.execute(f"ANALYZE {self._table(model, connection)}")

    def _build_cases(self, models):
        from apps.secretariat.models import Delivery, DeliveryEvent, Letter
        from apps.secretariat.online_request_models import OnlineRequest, OnlineRequestEvent
        from apps.secretariat.workflow_models import WorkflowActionLog

        open_statuses = [
            Delivery.Status.PENDING,
            Delivery.Status.RECEIVED,
            Delivery.Status.READ,
            Delivery.Status.IN_PROGRESS,
        ]
        request_active_statuses = [
            OnlineRequest.Status.SUBMITTED,
            OnlineRequest.Status.IN_REVIEW,
        ]
        unit_ids = [7, 11, 15, 19, 23, 27, 31, 35, 39, 43]
        visible_request_scope = (
            Q(association_id__in=[5, 9, 13])
            | Q(assigned_to_id=17, association_id__in=[9, 12, 16])
        )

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
                    .filter(recipient_unit_id=7, status__in=open_statuses)
                    .exclude(Q(parent_delivery_id__isnull=False, assigned_by_id=13))
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_member_lawyer_inbox",
                lambda: Delivery.objects.using("default")
                    .filter(
                        recipient_user_id=72,
                        recipient_unit_id__isnull=True,
                        parent_delivery__recipient_unit__code__iexact="secretariat",
                        letter__status__in=(Letter.Status.REGISTERED, Letter.Status.ARCHIVED),
                    )
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_unified_action_inbox_union_all",
                lambda: Delivery.objects.using("default").filter(
                    recipient_unit_id__in=unit_ids,
                    status__in=open_statuses,
                ).exclude(
                    Q(parent_delivery__isnull=False, assigned_by_id=13)
                ).values_list("pk", "sent_at").union(
                    Delivery.objects.using("default").filter(
                        recipient_user_id=72,
                        parent_delivery__recipient_unit_id__in=unit_ids,
                        status__in=open_statuses,
                    ).exclude(
                        Q(parent_delivery__isnull=False, assigned_by_id=13)
                    ).values_list("pk", "sent_at"),
                    all=True,
                ).order_by("-sent_at", "-pk")[:25],
            ),
            BenchmarkCase(
                "delivery_personal_inbox_branch",
                lambda: Delivery.objects.using("default")
                    .filter(
                        recipient_user_id=72,
                        parent_delivery__recipient_unit_id__in=unit_ids,
                    )
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_unified_action_inbox_or_without_distinct",
                lambda: Delivery.objects.using("default")
                    .filter(
                        Q(recipient_unit_id__in=unit_ids)
                        | Q(
                            recipient_user_id=72,
                            parent_delivery__recipient_unit_id__in=unit_ids,
                        )
                    )
                    .filter(status__in=open_statuses)
                    .exclude(Q(parent_delivery__isnull=False, assigned_by_id=13))
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_unified_action_inbox_union_pk_subquery",
                lambda: Delivery.objects.using("default")
                    .filter(
                        pk__in=(
                            Delivery.objects.using("default")
                                .filter(recipient_unit_id__in=unit_ids)
                                .order_by()
                                .values_list("pk", flat=True)
                                .union(
                                    Delivery.objects.using("default")
                                        .filter(
                                            recipient_user_id=72,
                                            parent_delivery__recipient_unit_id__in=unit_ids,
                                        )
                                        .order_by()
                                        .values_list("pk", flat=True),
                                    all=True,
                                )
                        )
                    )
                    .filter(status__in=open_statuses)
                    .exclude(Q(parent_delivery__isnull=False, assigned_by_id=13))
                    .order_by("-sent_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "delivery_unified_action_inbox",
                lambda: Delivery.objects.using("default")
                    .filter(
                        Q(recipient_unit_id__in=unit_ids)
                        | Q(
                            recipient_user_id=72,
                            parent_delivery__recipient_unit_id__in=unit_ids,
                        )
                    )
                    .filter(status__in=open_statuses)
                    .exclude(Q(parent_delivery__isnull=False, assigned_by_id=13))
                    .order_by("-sent_at", "-pk")
                    .distinct()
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
                    .filter(association_id=5, status__in=request_active_statuses)
                    .order_by("-submitted_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_visible_receptionist_scope",
                lambda: OnlineRequest.objects.using("default")
                    .filter(visible_request_scope)
                    .order_by("-submitted_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_receptionist_only_queue",
                lambda: OnlineRequest.objects.using("default")
                    .filter(assigned_to_id=17, association_id__in=[9, 12, 16])
                    .order_by("-submitted_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_unified_action_inbox_updated_at",
                lambda: OnlineRequest.objects.using("default")
                    .filter(visible_request_scope, status__in=request_active_statuses)
                    .order_by("-updated_at", "-pk")
                    .values_list("pk", flat=True)[:25],
            ),
            BenchmarkCase(
                "online_request_event_history",
                lambda: OnlineRequestEvent.objects.using("default")
                    .filter(online_request_id=42)
                    .order_by("occurred_at", "pk")
                    .values_list("pk", flat=True)[:50],
            ),
            BenchmarkCase(
                "online_request_assignment_pending_exists",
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
            "workflow": [
                ("sec_wf_prev_actor_idx", "workflow_run_id, to_stage_id, occurred_at DESC, id DESC"),
            ],
            "delivery": [
                ("sec_del_unit_sort_idx", "recipient_unit_id, sent_at DESC, id DESC"),
                ("sec_del_user_sort_idx", "recipient_user_id, sent_at DESC, id DESC"),
            ],
            "delivery_event": [
                ("sec_event_del_time_idx", "delivery_id, occurred_at, id"),
            ],
            "request": [
                ("onreq_assoc_recent_idx", "association_id, submitted_at DESC, id DESC"),
                ("onreq_assign_recent_idx", "assigned_to_id, association_id, submitted_at DESC, id DESC"),
            ],
            "request_event": [
                ("onreq_event_latest_idx", "online_request_id, event_type, occurred_at DESC, id DESC"),
            ],
        }
        for key, indexes in candidates.items():
            table = self._table(models[key], connection)
            with connection.cursor() as cursor:
                for name, fields in indexes:
                    cursor.execute(f"CREATE INDEX {q(name)} ON {table} ({fields})")

    def _create_updated_at_experimental_indexes(self, connection, models):
        """Test updated_at variants separately; they are not proposed migrations."""
        table = self._table(models["request"], connection)
        q = connection.ops.quote_name
        indexes = (
            ("bench_req_assoc_updated_recent_idx", "association_id, updated_at DESC, id DESC"),
            ("bench_req_assign_updated_recent_idx", "assigned_to_id, association_id, updated_at DESC, id DESC"),
        )
        with connection.cursor() as cursor:
            for name, fields in indexes:
                cursor.execute(f"CREATE INDEX {q(name)} ON {table} ({fields})")

    def _measure_case(self, connection, case, label, repeats):
        queryset = case.queryset_factory()

        def run_once():
            return json.loads(queryset.explain(
                analyze=True,
                buffers=True,
                format="JSON",
                verbose=False,
            ))[0]

        # Warm-up is discarded. Every reported result is a measured execution.
        run_once()
        samples = [run_once() for _ in range(repeats)]
        executions = [float(item["Plan"].get("Actual Total Time", 0.0)) for item in samples]
        planning = [float(item.get("Planning Time", 0.0)) for item in samples]
        representative = samples[-1]
        root = representative["Plan"]

        scans = []
        sorts = []

        def walk(node):
            node_type = node.get("Node Type", "?")
            if "Scan" in node_type:
                relation = node.get("Relation Name", "?")
                index = node.get("Index Name")
                scans.append(f"{node_type}:{relation}" + (f"[{index}]" if index else ""))
            if node_type == "Sort":
                sorts.append(node.get("Sort Method", "Sort"))
            for child in node.get("Plans", []):
                walk(child)

        walk(root)
        execution_median = median(executions)
        execution_min = min(executions)
        execution_max = max(executions)
        planning_median = median(planning)
        scan_text = ", ".join(scans) if scans else "No scan node found"
        sort_text = ", ".join(sorts) if sorts else "no explicit sort"

        # TEMP-table work is commonly charged to LOCAL buffers, not SHARED buffers.
        shared_hit = root.get("Shared Hit Blocks", 0)
        shared_read = root.get("Shared Read Blocks", 0)
        local_hit = root.get("Local Hit Blocks", 0)
        local_read = root.get("Local Read Blocks", 0)
        temp_read = root.get("Temp Read Blocks", 0)
        temp_written = root.get("Temp Written Blocks", 0)

        self.stdout.write(
            f"[{label}] {case.name}: {scan_text}; {sort_text}; "
            f"rows={root.get('Actual Rows', 0)}; loops={root.get('Actual Loops', 1)}; "
            f"execution_median={execution_median:.3f} ms "
            f"(min={execution_min:.3f}, max={execution_max:.3f}); "
            f"planning_median={planning_median:.3f} ms; "
            f"shared_hit/read={shared_hit}/{shared_read}; "
            f"local_hit/read={local_hit}/{local_read}; temp_read/write={temp_read}/{temp_written}"
        )
        return {
            "execution_median": execution_median,
            "planning_median": planning_median,
            "execution_min": execution_min,
            "execution_max": execution_max,
        }
