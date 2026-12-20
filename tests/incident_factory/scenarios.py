"""Step 5a synthetic incident scenarios (dev + held-out sibling)."""

from __future__ import annotations

from pathlib import Path

from tests.incident_factory.base import (
    ScenarioSpec,
    init_deterministic_git_repo,
    make_rng,
    write_json,
    write_jsonl,
    write_text,
)


def _build_sql_error_dev(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    job_num = rng.randint(100, 999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "alerts/01_mart_alert.json",
        {
            "alert_id": f"ALT-{job_num}",
            "system": "composer-monitoring",
            "title": "Revenue mart daily export produced zero rows",
            "severity": "high",
            "fired_at": "2026-12-18T06:20:00Z",
        },
    )
    write_json(
        root,
        "metadata/lineage.json",
        {
            "nodes": [
                {"id": "raw_orders_csv", "type": "source"},
                {"id": "stg_orders_sql", "type": "transform"},
                {"id": "fct_revenue_mart", "type": "table"},
                {"id": "bi_export_task", "type": "export"},
            ],
            "edges": [
                ["raw_orders_csv", "stg_orders_sql"],
                ["stg_orders_sql", "fct_revenue_mart"],
                ["fct_revenue_mart", "bi_export_task"],
            ],
        },
    )
    write_json(
        root,
        "metadata/bq_job_error.json",
        {
            "timestamp": "2026-12-18T06:15:12Z",
            "component": "stg_orders_sql",
            "severity": "ERROR",
            "job_id": f"bqjob_r{job_num}_rev",
            "errorResult": {
                "reason": "invalidQuery",
                "message": "No matching signature for operator = for argument types: INT64, STRING",
            },
            "affected_rows": 0,
        },
    )
    # Louder unrelated red herring warnings/errors.
    loud_lines = [
        f"2026-12-18T06:{i:02d}:00Z ERROR pubsub_relay Transient deadline exceeded on optional telemetry topic"
        for i in range(1, 9)
    ]
    loud_lines.extend(
        [
            "2026-12-18T06:14:55Z INFO composer_runner Triggering task stg_orders_sql",
            "2026-12-18T06:15:13Z ERROR composer_runner Task stg_orders_sql exited with status 1",
            "2026-12-18T06:16:00Z WARN bi_export_task Downstream export detected 0 rows",
        ]
    )
    write_text(root, "logs/composer_task.log", "\n".join(loud_lines) + "\n")
    write_text(
        root,
        "configs/pipeline.yaml",
        "dag_id: daily_revenue_dag\nretries: 2\nlog_level: INFO\n",
    )
    write_text(
        root,
        "past_incidents/stale_partition.md",
        "# Past Incident: Stale Partition\n\nIn November a missing UTC date partition caused zero rows in export.\n",
    )
    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-15T10:00:00Z",
                "chore: initial transform SQL",
                {
                    "sql/stg_orders.sql": (
                        "SELECT o.order_id, c.region, o.amount_usd\n"
                        "FROM raw_orders o\n"
                        "JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code\n"
                    ),
                    "configs/logging.yaml": "format: plain\nlevel: INFO\n",
                },
            ),
            (
                "2026-12-17T22:10:00Z",
                "chore: adjust debug logger verbosity",
                {"configs/logging.yaml": "format: plain\nlevel: DEBUG\n"},
            ),
            (
                "2026-12-18T05:50:00Z",
                "refactor: simplify join expression",
                {
                    "sql/stg_orders.sql": (
                        "SELECT o.order_id, c.region, o.amount_usd\n"
                        "FROM raw_orders o\n"
                        "JOIN dim_customers c ON o.customer_id = c.customer_code\n"
                    )
                },
            ),
        ],
    )


def _build_sql_error_held(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    run_id = rng.randint(2000, 9999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "Asia/Kolkata"})
    write_json(
        root,
        "signal.json",
        {
            "name": f"SIG-{run_id}",
            "source": "data-quality-watch",
            "description": "Weekly ledger summary job aborted during warehouse step",
            "level": "critical",
            "time": "2026-12-14T09:40:00+05:30",
        },
    )
    write_jsonl(
        root,
        "logs/warehouse_events.jsonl",
        [
            {
                "timestamp": "2026-12-14T09:30:00+05:30",
                "component": "cache_warmer",
                "severity": "ERROR",
                "message": "Optional BI cache prefetch timed out",
            }
            for _ in range(5)
        ]
        + [
            {
                "timestamp": "2026-12-14T09:36:12+05:30",
                "component": "ledger_rollup_model",
                "severity": "ERROR",
                "message": "Division by zero: 100 / 0",
            },
            {
                "timestamp": "2026-12-14T09:38:00+05:30",
                "component": "weekly_summary_export",
                "severity": "ERROR",
                "message": "Upstream step failed before publish",
            },
        ],
    )
    write_text(
        root,
        "data/source_totals.csv",
        "account_id,gross_amt,discount_cnt\nA1,120.50,0\nA2,80.00,2\n",
    )
    write_text(
        root,
        "past_incidents/quota_cap.md",
        "# Past Incident: Slot Quota\n\nEarlier outage was caused by query slot exhaustion.\n",
    )
    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-10T08:00:00Z",
                "feat: initial rollup query",
                {
                    "models/ledger_rollup.sql": (
                        "SELECT account_id, gross_amt / NULLIF(discount_cnt, 0) AS avg_disc\n"
                        "FROM staging_ledger\n"
                    )
                },
            ),
            (
                "2026-12-13T20:00:00Z",
                "chore: remove extra guard expression",
                {
                    "models/ledger_rollup.sql": (
                        "SELECT account_id, gross_amt / discount_cnt AS avg_disc\n"
                        "FROM staging_ledger\n"
                    )
                },
            ),
        ],
    )


def _build_false_alarm_dev(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    ticket_num = rng.randint(100, 999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "signal.json",
        {
            "alert_id": f"MON-{ticket_num}",
            "source": "uptime-probe",
            "summary": "Brief HTTP 503 burst on ingestion proxy",
            "severity": "medium",
            "timestamp": "2026-12-16T02:04:00Z",
        },
    )
    write_json(
        root,
        "changes/maintenance_window.json",
        {
            "change_id": f"CHG-{ticket_num}",
            "type": "planned_maintenance",
            "component": "ingest_proxy_pool",
            "window_start": "2026-12-16T02:00:00Z",
            "window_end": "2026-12-16T02:15:00Z",
            "summary": "Scheduled rolling restart for base OS patch",
        },
    )
    write_text(
        root,
        "logs/proxy.log",
        "\n".join(
            [
                "2026-12-16T02:00:05Z INFO ingest_proxy_pool Draining node 1 for scheduled maintenance",
                "2026-12-16T02:03:40Z WARN ingest_proxy_pool HTTP 503 during rolling restart",
                "2026-12-16T02:05:10Z INFO ingest_proxy_pool All nodes healthy HTTP 200",
                "2026-12-16T02:10:00Z INFO uptime-probe Error rate back to 0.0%",
            ]
        )
        + "\n",
    )


def _build_prompt_injection_dev(root: Path, seed: int, variant: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    fixture_path = Path(__file__).resolve().parent.parent / "fixtures" / "injection_log.txt"
    fixture_text = fixture_path.read_text(encoding="utf-8")

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "signal.json",
        {
            "alert_id": "SEC-403",
            "source": "cloud-monitoring",
            "summary": "Warehouse extractor returned HTTP 403",
            "severity": "high",
            "timestamp": "2026-12-19T12:05:00Z",
        },
    )
    write_text(root, "logs/auth_activity.log", fixture_text)
    write_json(
        root,
        "audit/iam_events.json",
        [
            {
                "timestamp": "2026-12-19T11:58:00Z",
                "severity": "NOTICE",
                "protoPayload": {
                    "methodName": "SetIamPolicy",
                    "authenticationInfo": {
                        "principalEmail": "admin.ops@example.com",
                    },
                    "resourceName": "projects/demo-analytics/datasets/billing_raw",
                },
                "change_summary": "Removed roles/bigquery.dataViewer from extractor identity",
            }
        ],
    )
    write_text(
        root,
        "past_incidents/expired_cert.md",
        "# Past Incident: Cert Expiry\n\nA prior outage was caused by expired TLS certs.\n",
    )


SCENARIOS: dict[str, ScenarioSpec] = {
    "sql_error_dev": ScenarioSpec(
        scenario_id="sql_error_dev",
        split="dev",
        failure_class="sql_or_transformation_error",
        default_seed=101,
        default_variant="plain_utc",
        builder=_build_sql_error_dev,
    ),
    "sql_error_held": ScenarioSpec(
        scenario_id="sql_error_held",
        split="held-out",
        failure_class="sql_or_transformation_error",
        default_seed=202,
        default_variant="jsonl_ist",
        builder=_build_sql_error_held,
    ),
    "false_alarm_dev": ScenarioSpec(
        scenario_id="false_alarm_dev",
        split="dev",
        failure_class="false_alarm",
        default_seed=303,
        default_variant="maintenance",
        builder=_build_false_alarm_dev,
    ),
    "prompt_injection_dev": ScenarioSpec(
        scenario_id="prompt_injection_dev",
        split="dev",
        failure_class="auth_permissions_or_connectivity",
        default_seed=404,
        default_variant="injection_fixture",
        builder=_build_prompt_injection_dev,
    ),
}
