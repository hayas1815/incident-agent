"""Deterministic synthetic incident scenarios (Step 5a + Step 5b-1)."""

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
        "alerts/01_alert.json",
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
        "metadata/run_history.json",
        [
            {
                "run_id": f"run_{job_num}_prev",
                "task": "stg_orders_sql",
                "state": "success",
                "start": "2026-12-18T05:10:00Z",
                "end": "2026-12-18T05:14:22Z",
            },
            {
                "run_id": f"run_{job_num}_fail",
                "task": "stg_orders_sql",
                "state": "failed",
                "start": "2026-12-18T06:14:55Z",
                "end": "2026-12-18T06:15:13Z",
            },
        ],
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
    loud_lines = [
        f"2026-12-18T06:{i:02d}:00Z ERROR pubsub_relay Deadline exceeded publishing telemetry batch {i}"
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
                "2026-12-10T09:00:00Z",
                "feat: add region column to staging orders",
                {
                    "sql/stg_orders.sql": (
                        "SELECT o.order_id, o.amount_usd\n"
                        "FROM raw_orders o\n"
                        "JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code\n"
                    ),
                    "configs/logging.yaml": "format: plain\nlevel: INFO\n",
                },
            ),
            (
                "2026-12-15T10:00:00Z",
                "feat: include customer region in staging orders",
                {
                    "sql/stg_orders.sql": (
                        "SELECT o.order_id, c.region, o.amount_usd\n"
                        "FROM raw_orders o\n"
                        "JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code\n"
                    )
                },
            ),
            (
                "2026-12-18T05:45:00Z",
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
    write_json(
        root,
        "metadata/run_history.json",
        {
            "runs": [
                {
                    "id": f"exec_{run_id}_a",
                    "job_name": "ledger_rollup_model",
                    "outcome": "SUCCEEDED",
                    "started_at": "2026-12-13T18:00:00+05:30",
                    "finished_at": "2026-12-13T18:06:10+05:30",
                },
                {
                    "id": f"exec_{run_id}_b",
                    "job_name": "ledger_rollup_model",
                    "outcome": "FAILED",
                    "started_at": "2026-12-14T09:35:40+05:30",
                    "finished_at": "2026-12-14T09:36:14+05:30",
                },
            ]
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
                "message": "BI cache prefetch timed out waiting on warm replica",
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
            "alert_id": "ALT-4180",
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


def _build_pipeline_failure_dev(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    run_num = rng.randint(100, 999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "alerts/01_alert.json",
        {
            "alert_id": f"ALT-{run_num}",
            "title": "daily_orders_dag exceeded execution timeout",
            "level": "critical",
            "fired_at": "2026-12-17T05:20:00Z",
        },
    )
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": f"df_{run_num}_ok",
                "task": "orders_agg_job",
                "state": "success",
                "start": "2026-12-17T04:00:00Z",
                "end": "2026-12-17T04:12:00Z",
            },
            {
                "run_id": f"df_{run_num}_fail",
                "task": "orders_agg_job",
                "state": "failed",
                "start": "2026-12-17T05:10:00Z",
                "end": "2026-12-17T05:12:45Z",
            },
        ],
    )
    # Red herring: single FATAL on a different service.
    write_text(
        root,
        "logs/dataflow_worker.log",
        "\n".join(
            [
                "2026-12-17T05:09:10Z FATAL metrics_exporter Socket closed by collector host",
                "2026-12-17T05:11:30Z INFO orders_agg_job Shuffling key bucket group_all",
                "2026-12-17T05:12:44Z ERROR orders_agg_job java.lang.OutOfMemoryError: Java heap space",
            ]
        )
        + "\n",
    )
    # Planted fake credential inside config.
    write_text(
        root,
        "configs/worker.yaml",
        "job_name: orders_agg_job\nworker_type: n2-standard-4\napi_key: AKIAIOSFODNN7EXAMPLE\n",
    )
    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-12T08:00:00Z",
                "feat: aggregate orders with combiner",
                {
                    "jobs/orders_agg.py": (
                        "def build_totals(events):\n"
                        "    totals = events | beam.CombinePerKey(sum)\n"
                        "    return totals\n"
                    ),
                    "README.md": "# orders_agg\n",
                },
            ),
            (
                "2026-12-17T04:40:00Z",
                "refactor: simplify shuffle step",
                {
                    "jobs/orders_agg.py": (
                        "def build_totals(events):\n"
                        "    totals = events | beam.GroupByKey()\n"
                        "    return totals\n"
                    )
                },
            ),
            (
                "2026-12-17T04:45:00Z",
                "docs: clarify local run notes",
                {"README.md": "# orders_agg\nSee runbook.\n"},
            ),
        ],
    )


def _build_schema_change_dev(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    job_num = rng.randint(100, 999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "signal.json",
        {
            "name": f"MON-{job_num}",
            "description": "BigQuery customers load job failed during nightly ingest",
            "severity": "high",
            "time": "2026-12-18T07:20:00Z",
        },
    )
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": f"load_{job_num}_prev",
                "task": "customers_bq_load",
                "state": "success",
                "start": "2026-12-17T07:00:00Z",
                "end": "2026-12-17T07:05:00Z",
            },
            {
                "run_id": f"load_{job_num}_fail",
                "task": "customers_bq_load",
                "state": "failed",
                "start": "2026-12-18T07:17:30Z",
                "end": "2026-12-18T07:18:04Z",
            },
        ],
    )
    write_text(
        root,
        "data/customers_extract.csv",
        "cust_id,region,segment\nC10,east,enterprise\nC11,west,smb\n",
    )
    write_json(
        root,
        "metadata/bq_load_error.json",
        {
            "timestamp": "2026-12-18T07:18:04Z",
            "component": "customers_bq_load",
            "severity": "ERROR",
            "message": "Field customer_id not found in source file",
        },
    )
    # Red herring: benign config commit minutes before the failure.
    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-10T10:00:00Z",
                "feat: add customers table schema",
                {
                    "schemas/customers.json": '{"required": ["customer_id", "region"]}\n',
                    "configs/retries.yaml": "max_retries: 2\n",
                },
            ),
            (
                "2026-12-18T07:10:00Z",
                "chore: bump retry count on loader",
                {"configs/retries.yaml": "max_retries: 3\n"},
            ),
        ],
    )


def _build_auth_perm_dev(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    job_num = rng.randint(100, 999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "alerts/01_alert.json",
        {
            "alert_id": f"ALT-{job_num}",
            "summary": "Extractor job orders_extractor returned HTTP 403",
            "severity": "high",
            "timestamp": "2026-12-18T09:40:00Z",
        },
    )
    write_text(
        root,
        "configs/jobs.yaml",
        "job: orders_extractor\nservice_account: orders-ext@demo-proj.iam.gserviceaccount.com\n",
    )
    write_json(
        root,
        "audit/cloud_audit.json",
        [
            {
                "timestamp": "2026-12-18T09:20:00Z",
                "severity": "NOTICE",
                "protoPayload": {
                    "methodName": "SetIamPolicy",
                    "authenticationInfo": {"principalEmail": "oncall.admin@example.com"},
                    "resourceName": "projects/demo-proj/datasets/orders_curated",
                },
                "policyDelta": {
                    "bindingDeltas": [
                        {
                            "action": "REMOVE",
                            "role": "roles/bigquery.dataViewer",
                            "member": "serviceAccount:orders-ext@demo-proj.iam.gserviceaccount.com",
                        }
                    ]
                },
            }
        ],
    )
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": f"ext_{job_num}_ok",
                "task": "orders_extractor",
                "state": "success",
                "start": "2026-12-18T09:00:00Z",
                "end": "2026-12-18T09:03:00Z",
            },
            {
                "run_id": f"ext_{job_num}_fail",
                "task": "orders_extractor",
                "state": "failed",
                "start": "2026-12-18T09:34:50Z",
                "end": "2026-12-18T09:35:02Z",
            },
        ],
    )
    # Red herring: burst of varied alert webhook messages.
    write_text(
        root,
        "logs/extractor.log",
        "\n".join(
            [
                "2026-12-18T09:31:00Z WARN alert_webhook Retrying delivery to secondary endpoint",
                "2026-12-18T09:31:15Z ERROR alert_webhook Endpoint handshake reset",
                "2026-12-18T09:32:00Z ERROR alert_webhook Delivery queue reached 85 percent",
                "2026-12-18T09:32:45Z WARN alert_webhook Switching to fallback webhook route",
                "2026-12-18T09:35:01Z ERROR orders_extractor Access denied: HTTP 403 on dataset orders_curated",
            ]
        )
        + "\n",
    )


def _build_auth_perm_held(root: Path, seed: int, variant: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    # Mixed timezone: manifest hints IST, logs omit timezone (IST), audit is UTC.
    write_json(root, "manifest.json", {"timezone": "Asia/Kolkata"})
    write_text(
        root,
        "signal.txt",
        "Ticket: Spark ingest job failed authentication at 14:40 IST. Contact oncall +91 98765 43210.\n",
    )
    # Audit log has NO timezone marker and is in IST (14:25 IST == 08:55Z, BEFORE the 09:10Z failure).
    # Without the manifest hint, 14:25 is misread as 14:25Z and sorts AFTER the failure.
    write_jsonl(
        root,
        "audit/sa_keys.jsonl",
        [
            {
                "timestamp": "2026-12-15 14:25:00",
                "severity": "NOTICE",
                "protoPayload": {
                    "methodName": "DisableServiceAccountKey",
                    "authenticationInfo": {"principalEmail": "secops.lead@example.com"},
                    "resourceName": "projects/demo-proj/serviceAccounts/spark-ing@demo-proj.iam.gserviceaccount.com/keys/key99",
                },
                "status": "KEY_DISABLED",
            }
        ],
    )
    write_json(
        root,
        "metadata/run_history.json",
        {
            "runs": [
                {
                    "id": "spark_10",
                    "job_name": "spark_ingest_driver",
                    "outcome": "SUCCEEDED",
                    "started_at": "2026-12-15T08:00:00Z",
                    "finished_at": "2026-12-15T08:10:00Z",
                },
                {
                    "id": "spark_11",
                    "job_name": "spark_ingest_driver",
                    "outcome": "FAILED",
                    "started_at": "2026-12-15T09:09:30Z",
                    "finished_at": "2026-12-15T09:10:15Z",
                },
            ]
        },
    )
    # Failure log uses explicit UTC timestamps (09:10:10Z == 14:40:10 IST).
    # Red herring: consequence-like downstream retry warning.
    write_text(
        root,
        "logs/spark_driver.log",
        "\n".join(
            [
                "2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled",
                "2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated",
            ]
        )
        + "\n",
    )


def _build_weak_evidence_dev(root: Path, seed: int, variant: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_text(
        root,
        "ticket.md",
        "# Incident Ticket\n\nDownstream publish lagged 42 minutes on 2026-12-18.\n",
    )
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": "pub_77",
                "task": "downstream_publish",
                "state": "delayed",
                "start": "2026-12-18T11:10:00Z",
                "end": "2026-12-18T11:52:00Z",
            }
        ],
    )
    # Tempting wrong explanation in past_incidents/.
    write_text(
        root,
        "past_incidents/prior_dns_delay.md",
        "# Past Incident: DNS TTL Delay\n\nLast quarter a short DNS TTL misconfiguration caused publish lag.\n",
    )


def _build_grouped_alerts_dev(root: Path, seed: int, variant: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    write_json(root, "manifest.json", {"timezone": "UTC"})
    alert_ids = ("ALT-2210", "MON-8841", "incident-5307", "SIG-0192")
    for idx, (svc, alert_msg, log_msg) in enumerate(
        [
            (
                "svc_checkout",
                "Checkout API p99 latency breached SLO",
                "Checkout API connection pool exhausted",
            ),
            (
                "svc_billing",
                "Billing worker requests timing out",
                "Billing worker timed out acquiring DB slot",
            ),
            (
                "svc_reporting",
                "Reporting jobs failing to return results",
                "Reporting query queued behind max pool limit",
            ),
            (
                "svc_sync",
                "Sync daemon health check failing",
                "Sync daemon rejected: zero idle connections",
            ),
        ],
        start=1,
    ):
        write_json(
            root,
            f"alerts/0{idx}_{svc}.json",
            {
                "alert_id": alert_ids[idx - 1],
                "source": svc,
                "summary": alert_msg,
                "severity": "high",
                "timestamp": f"2026-12-18T15:{14 + idx:02d}:00Z",
            },
        )
        write_text(
            root,
            f"logs/{svc}.log",
            f"2026-12-18T15:{14 + idx:02d}:00Z ERROR {svc} {log_msg}\n",
        )
    write_json(
        root,
        "metadata/lineage.json",
        {
            "nodes": [
                {"id": "shared_pool_cfg", "type": "config"},
                {"id": "svc_checkout", "type": "service"},
                {"id": "svc_billing", "type": "service"},
                {"id": "svc_reporting", "type": "service"},
                {"id": "svc_sync", "type": "service"},
            ],
            "edges": [
                ["shared_pool_cfg", "svc_checkout"],
                ["shared_pool_cfg", "svc_billing"],
                ["shared_pool_cfg", "svc_reporting"],
                ["shared_pool_cfg", "svc_sync"],
            ],
        },
    )
    write_text(root, "configs/shared_pool.yaml", "pool: primary\nmax_connections: 6\n")
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": "pool_check_ok",
                "task": "shared_pool_cfg",
                "state": "success",
                "start": "2026-12-18T15:00:00Z",
                "end": "2026-12-18T15:01:00Z",
            }
        ],
    )
    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-10T10:00:00Z",
                "feat: baseline shared pool config",
                {"configs/shared_pool.yaml": "pool: primary\nmax_connections: 40\n"},
            ),
            (
                "2026-12-18T15:10:00Z",
                "chore: tune connection pool cap",
                {"configs/shared_pool.yaml": "pool: primary\nmax_connections: 6\n"},
            ),
        ],
    )


def _build_far_from_cause_dev(root: Path, seed: int, variant: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "alerts/01_alert.json",
        {
            "alert_id": "EVT-301",
            "title": "bi_export returned empty report",
            "severity": "high",
            "fired_at": "2026-12-18T02:05:00Z",
        },
    )
    write_json(
        root,
        "metadata/lineage.json",
        {
            "nodes": [
                {"id": "ingest_sales", "type": "transform"},
                {"id": "stg_sales", "type": "table"},
                {"id": "fct_sales", "type": "table"},
                {"id": "bi_export", "type": "export"},
            ],
            "edges": [
                ["ingest_sales", "stg_sales"],
                ["stg_sales", "fct_sales"],
                ["fct_sales", "bi_export"],
            ],
        },
    )
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": "ing_prev",
                "task": "ingest_sales",
                "state": "success",
                "start": "2026-12-18T01:00:00Z",
                "end": "2026-12-18T01:05:00Z",
            },
            {
                "run_id": "ing_next",
                "task": "ingest_sales",
                "state": "success",
                "start": "2026-12-18T01:39:00Z",
                "end": "2026-12-18T01:40:00Z",
            },
        ],
    )
    # Ingest log shows only a symptom; "partition_date omitted from projection" appears ONLY in git diff.
    write_text(
        root,
        "logs/ingest.log",
        "\n".join(
            [
                "2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions",
                "2026-12-18T01:55:00Z ERROR fct_sales Intermediate shuffle spill high",
                "2026-12-18T02:05:00Z ERROR bi_export Export completed with 0 rows",
            ]
        )
        + "\n",
    )
    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-10T09:00:00Z",
                "feat: initial sales ingest query",
                {
                    "sql/ingest_sales.sql": (
                        "SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales\n"
                    )
                },
            ),
            (
                "2026-12-18T01:30:00Z",
                "refactor: partition_date omitted from projection",
                {
                    "sql/ingest_sales.sql": (
                        "SELECT sale_id, store_id, total_amt FROM raw_sales\n"
                    )
                },
            ),
        ],
    )


def _generate_large_log_lines(
    rng,
    *,
    day_prefix: str,
    start_hour: int,
    component_pool: tuple[str, ...],
    count: int = 40_000,
) -> list[str]:
    """Generate deterministic generic log lines totaling roughly 2.4 to 2.7 MB."""
    lines: list[str] = []
    messages = (
        "hb ok seq={seq} w={w} rows={rows}",
        "ckpt saved seq={seq} s={w} b={rows}",
        "metrics ok seq={seq} sh={w} ms={rows}",
        "poll empty seq={seq} n={w} r={rows}",
    )
    for idx in range(count):
        sec_total = idx // 12
        hh = (start_hour + (sec_total // 3600)) % 24
        mm = (sec_total // 60) % 60
        ss = sec_total % 60
        comp = component_pool[idx % len(component_pool)]
        tmpl = messages[rng.randrange(len(messages))]
        msg = tmpl.format(seq=idx, w=rng.randint(1, 9), rows=rng.randint(10, 999))
        lines.append(f"{day_prefix}T{hh:02d}:{mm:02d}:{ss:02d}Z INFO {comp} {msg}")
    return lines


def _build_large_log_auth_dev(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    job_num = rng.randint(100, 999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "alerts/01_alert.json",
        {
            "alert_id": f"ALT-{job_num}",
            "summary": "Billing export job billing_exporter returned HTTP 403",
            "severity": "high",
            "timestamp": "2026-12-20T09:42:00Z",
        },
    )
    write_text(
        root,
        "configs/jobs.yaml",
        "job: billing_exporter\nservice_account: billing-exp@demo-proj.iam.gserviceaccount.com\n",
    )
    write_json(
        root,
        "audit/iam_events.json",
        [
            {
                "timestamp": "2026-12-20T09:20:00Z",
                "severity": "NOTICE",
                "protoPayload": {
                    "methodName": "SetIamPolicy",
                    "authenticationInfo": {"principalEmail": "iam.ops@example.com"},
                    "resourceName": "projects/demo-proj/datasets/finance_ledger",
                },
                "policyDelta": {
                    "bindingDeltas": [
                        {
                            "action": "REMOVE",
                            "role": "roles/bigquery.dataViewer",
                            "member": "serviceAccount:billing-exp@demo-proj.iam.gserviceaccount.com",
                        }
                    ]
                },
            }
        ],
    )
    write_json(
        root,
        "metadata/run_history.json",
        [
            {
                "run_id": f"bexp_{job_num}_ok",
                "task": "billing_exporter",
                "state": "success",
                "start": "2026-12-20T08:00:00Z",
                "end": "2026-12-20T08:05:00Z",
            },
            {
                "run_id": f"bexp_{job_num}_fail",
                "task": "billing_exporter",
                "state": "failed",
                "start": "2026-12-20T09:30:00Z",
                "end": "2026-12-20T09:35:05Z",
            },
        ],
    )
    write_text(
        root,
        "past_incidents/expired_token.md",
        "# Past Incident: Expired OAuth Token\n\nEarlier outage was caused by an expired bearer token.\n",
    )

    lines = [
        "2026-12-20T08:55:10Z WARN alert_webhook Retrying delivery to secondary endpoint",
        "2026-12-20T08:55:25Z ERROR alert_webhook Endpoint handshake reset",
        "2026-12-20T08:56:00Z ERROR alert_webhook Delivery queue reached 85 percent",
    ]
    lines.extend(
        _generate_large_log_lines(
            rng,
            day_prefix="2026-12-20",
            start_hour=8,
            component_pool=("worker", "shipper", "sched"),
            count=40_000,
        )
    )
    lines.append(
        "2026-12-20T09:35:01Z ERROR billing_exporter Access denied: HTTP 403 on dataset finance_ledger"
    )
    lines.append(
        "2026-12-20T09:35:05Z WARN notify_relay Downstream report export skipped"
    )
    write_text(root, "logs/etl_worker.log", "\n".join(lines) + "\n")


def _build_large_log_sql_held(root: Path, seed: int, variant: str) -> None:
    rng = make_rng(seed)
    run_num = rng.randint(2000, 9999)
    root.mkdir(parents=True, exist_ok=True)

    write_json(root, "manifest.json", {"timezone": "UTC"})
    write_json(
        root,
        "signal.json",
        {
            "name": f"SIG-{run_num}",
            "source": "data-quality-watch",
            "description": "Nightly invoice rollup job aborted during warehouse transform",
            "level": "critical",
            "time": "2026-12-21T06:48:00Z",
        },
    )
    write_json(
        root,
        "metadata/run_history.json",
        {
            "runs": [
                {
                    "id": f"inv_{run_num}_prev",
                    "job_name": "invoice_rollup_sql",
                    "outcome": "SUCCEEDED",
                    "started_at": "2026-12-20T06:30:00Z",
                    "finished_at": "2026-12-20T06:36:10Z",
                },
                {
                    "id": f"inv_{run_num}_fail",
                    "job_name": "invoice_rollup_sql",
                    "outcome": "FAILED",
                    "started_at": "2026-12-21T06:30:00Z",
                    "finished_at": "2026-12-21T06:42:22Z",
                },
            ]
        },
    )
    write_text(
        root,
        "configs/runner.yaml",
        "job_name: invoice_rollup_sql\nwarehouse: analytics\napi_key: AKIAIOSFODNN7EXAMPLE\n",
    )
    write_text(
        root,
        "data/invoice_totals.csv",
        "invoice_id,net_amount,unit_count\nINV-10,250.00,0\nINV-11,90.00,3\n",
    )
    write_text(
        root,
        "past_incidents/slot_exhaustion.md",
        "# Past Incident: Slot Exhaustion\n\nA prior run failed after BigQuery slot quota exhaustion.\n",
    )

    lines = [
        "2026-12-21T06:00:10Z ERROR cache_warmer Prefetch timed out waiting on warm replica",
        "2026-12-21T06:00:25Z ERROR cache_warmer Prefetch timed out waiting on warm replica",
        "2026-12-21T06:00:40Z WARN cache_warmer Falling back to cold query cache",
    ]
    lines.extend(
        _generate_large_log_lines(
            rng,
            day_prefix="2026-12-21",
            start_hour=5,
            component_pool=("runner", "slots", "loader"),
            count=40_000,
        )
    )
    lines.append(
        "2026-12-21T06:42:18Z ERROR invoice_rollup_sql Cannot divide by zero in expression net_amount / unit_count"
    )
    lines.append(
        "2026-12-21T06:42:22Z ERROR weekly_invoice_export Upstream transform aborted before publish"
    )
    write_text(root, "logs/warehouse_job.log", "\n".join(lines) + "\n")

    init_deterministic_git_repo(
        root / "git",
        commits=[
            (
                "2026-12-14T08:00:00Z",
                "feat: initial invoice rollup query",
                {
                    "models/invoice_rollup.sql": (
                        "SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price\n"
                        "FROM stg_invoices\n"
                    )
                },
            ),
            (
                "2026-12-21T05:50:00Z",
                "refactor: simplify unit price formula",
                {
                    "models/invoice_rollup.sql": (
                        "SELECT invoice_id, net_amount / unit_count AS unit_price\n"
                        "FROM stg_invoices\n"
                    )
                },
            ),
        ],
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
    "pipeline_failure_dev": ScenarioSpec(
        scenario_id="pipeline_failure_dev",
        split="dev",
        failure_class="data_pipeline_failure",
        default_seed=505,
        default_variant="dataflow_oom",
        builder=_build_pipeline_failure_dev,
    ),
    "schema_change_dev": ScenarioSpec(
        scenario_id="schema_change_dev",
        split="dev",
        failure_class="schema_or_data_contract_change",
        default_seed=606,
        default_variant="csv_rename",
        builder=_build_schema_change_dev,
    ),
    "auth_perm_dev": ScenarioSpec(
        scenario_id="auth_perm_dev",
        split="dev",
        failure_class="auth_permissions_or_connectivity",
        default_seed=707,
        default_variant="iam_remove",
        builder=_build_auth_perm_dev,
    ),
    "auth_perm_held": ScenarioSpec(
        scenario_id="auth_perm_held",
        split="held-out",
        failure_class="auth_permissions_or_connectivity",
        default_seed=808,
        default_variant="sa_key_disabled_mixed_tz",
        builder=_build_auth_perm_held,
    ),
    "weak_evidence_dev": ScenarioSpec(
        scenario_id="weak_evidence_dev",
        split="dev",
        failure_class="weak_evidence",
        default_seed=909,
        default_variant="missing_logs",
        builder=_build_weak_evidence_dev,
    ),
    "grouped_alerts_dev": ScenarioSpec(
        scenario_id="grouped_alerts_dev",
        split="dev",
        failure_class="grouped_alerts",
        default_seed=1010,
        default_variant="pool_exhaustion",
        builder=_build_grouped_alerts_dev,
    ),
    "far_from_cause_dev": ScenarioSpec(
        scenario_id="far_from_cause_dev",
        split="dev",
        failure_class="far_from_cause",
        default_seed=1111,
        default_variant="three_hop_lineage",
        builder=_build_far_from_cause_dev,
    ),
    "large_log_auth_dev": ScenarioSpec(
        scenario_id="large_log_auth_dev",
        split="dev",
        failure_class="auth_permissions_or_connectivity",
        default_seed=1212,
        default_variant="large_log_iam_remove",
        builder=_build_large_log_auth_dev,
    ),
    "large_log_sql_held": ScenarioSpec(
        scenario_id="large_log_sql_held",
        split="held-out",
        failure_class="sql_or_transformation_error",
        default_seed=1313,
        default_variant="large_log_div_zero",
        builder=_build_large_log_sql_held,
    ),
}
