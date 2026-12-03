"""户用光伏余电结算入口实验 SQLite WAL 持久化存储层。"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Dict, Optional, Tuple

DEFAULT_SLR_DB_REL = Path("data/solarrebate_ledger.sqlite3")
SLR_EDITION_SLOTS: Tuple[str, ...] = ("lexicon", "catalog", "restriction", "telemetry")


def resolve_slr_db_path(explicit_path: Optional[str] = None) -> Path:
    """按参数与环境变量 SOLARREBATE_DB_PATH 解析 SQLite 数据库文件路径。"""
    raw_path = explicit_path or os.environ.get("SOLARREBATE_DB_PATH", "").strip()
    if raw_path:
        return Path(raw_path).expanduser()
    return DEFAULT_SLR_DB_REL


def _build_slr_schema_statements() -> Tuple[str, ...]:
    """构造户用光伏余电结算入口实验所需的 9 张业务与版本台账表 DDL。"""
    return (
        """
        CREATE TABLE IF NOT EXISTS slr_edition_ledger (
            slr_domain_slot TEXT PRIMARY KEY,
            slr_generation INTEGER NOT NULL,
            slr_updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_lexicon_rules (
            slr_rule_id TEXT PRIMARY KEY,
            slr_alias_src TEXT NOT NULL,
            slr_canon_dst TEXT NOT NULL,
            slr_rule_prio INTEGER NOT NULL,
            slr_equiv_grp TEXT NOT NULL,
            slr_eff_start TEXT NOT NULL,
            slr_eff_end TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_active_rebates (
            plan_id TEXT PRIMARY KEY,
            rebate_title TEXT NOT NULL,
            grid_county TEXT NOT NULL,
            rebate_code TEXT NOT NULL,
            rebate_tags_json TEXT NOT NULL,
            settle_error_rate REAL NOT NULL,
            slr_base_score REAL NOT NULL,
            rebate_exp_pos INTEGER NOT NULL,
            rebate_is_new INTEGER NOT NULL,
            slr_win_start TEXT NOT NULL,
            slr_win_end TEXT NOT NULL,
            rebate_meta_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_staged_rebates (
            slr_batch_id TEXT NOT NULL,
            plan_id TEXT NOT NULL,
            slr_snapshot_json TEXT NOT NULL,
            slr_updated_at TEXT NOT NULL,
            PRIMARY KEY (slr_batch_id, plan_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_catalog_snapshots (
            slr_generation INTEGER PRIMARY KEY,
            slr_source_action TEXT NOT NULL,
            slr_updated_at TEXT NOT NULL,
            slr_snapshot_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_restriction_rules (
            plan_id TEXT NOT NULL,
            slr_block_reason TEXT NOT NULL,
            slr_win_start TEXT NOT NULL,
            slr_win_end TEXT NOT NULL,
            slr_is_blocked INTEGER NOT NULL,
            PRIMARY KEY (plan_id, slr_win_start)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_telemetry_feed (
            plan_id TEXT NOT NULL,
            slr_obs_val REAL NOT NULL,
            slr_obs_unit TEXT NOT NULL,
            slr_schema_ver TEXT NOT NULL,
            slr_sampled_at TEXT NOT NULL,
            slr_arrived_at TEXT NOT NULL,
            slr_exp_arm TEXT NOT NULL,
            slr_arm_impr INTEGER NOT NULL,
            slr_arm_fail INTEGER NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_issued_receipts (
            slr_receipt_id TEXT PRIMARY KEY,
            slr_issued_at TEXT NOT NULL,
            slr_query_text TEXT NOT NULL,
            slr_outcome_code TEXT NOT NULL,
            slr_editions_json TEXT NOT NULL,
            slr_edition_digest TEXT NOT NULL,
            slr_result_ids_json TEXT NOT NULL,
            slr_feedback_cnt INTEGER NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS slr_runtime_state (
            slr_state_key TEXT PRIMARY KEY,
            slr_state_json TEXT NOT NULL,
            slr_updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_slr_tel_item ON slr_telemetry_feed (plan_id, slr_sampled_at)",
        "CREATE INDEX IF NOT EXISTS idx_slr_rest_item ON slr_restriction_rules (plan_id, slr_is_blocked)",
    )


class SolarGridLedger:
    """管理户用光伏余电结算入口实验的 SQLite WAL 连接、表结构初始化与状态统计。"""

    def __init__(self, db_path: Path) -> None:
        self.slr_db_path = Path(db_path)
        self.slr_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._slr_conn: sqlite3.Connection = sqlite3.connect(
            str(self.slr_db_path),
            check_same_thread=False,
            timeout=15.0,
        )
        self._slr_conn.execute("PRAGMA journal_mode=WAL")
        self._slr_conn.execute("PRAGMA synchronous=NORMAL")
        self._slr_conn.execute("PRAGMA foreign_keys=ON")
        self._slr_conn.execute("PRAGMA busy_timeout=5000")
        self.initialize_slr_schema()

    @property
    def connection(self) -> sqlite3.Connection:
        return self._slr_conn

    def initialize_slr_schema(self, init_at: str = "2026-12-01T00:00:00Z") -> None:
        with self._slr_conn:
            for ddl_sql in _build_slr_schema_statements():
                self._slr_conn.execute(ddl_sql)
            for slot_name in SLR_EDITION_SLOTS:
                self._slr_conn.execute(
                    "INSERT OR IGNORE INTO slr_edition_ledger (slr_domain_slot, slr_generation, slr_updated_at) VALUES (?, ?, ?)",
                    (slot_name, 1, init_at),
                )

    def fetch_slr_counts(self) -> Dict[str, int]:
        """返回关键表当前记录数，用于健康检查与运维巡检。"""
        table_map = {
            "lexicon_rules": "slr_lexicon_rules",
            "rebates": "slr_active_rebates",
            "staged_rows": "slr_staged_rebates",
            "snapshots": "slr_catalog_snapshots",
            "restrictions": "slr_restriction_rules",
            "telemetry_points": "slr_telemetry_feed",
            "receipts": "slr_issued_receipts",
        }
        counts: Dict[str, int] = {}
        for label, tbl_name in table_map.items():
            row = self._slr_conn.execute(f"SELECT COUNT(1) FROM {tbl_name}").fetchone()
            counts[label] = int(row[0]) if row else 0
        return counts

    def read_slr_journal_mode(self) -> str:
        row = self._slr_conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def close(self) -> None:
        if self._slr_conn is not None:
            self._slr_conn.close()
