import json
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.eligibility_fence.contracts import (
    TariffGuideAccessGrant,
    TariffGuideRestrictionRule,
    TariffGuideVisibilitySnapshot,
)
from solarrebate.eligibility_fence.grid_compliance import slr_evaluate_visibility


class TariffGuideRestrictionService:
    def __init__(self, slr_conn: sqlite3.Connection) -> None:
        self._slr_conn = slr_conn

    def current_slr_rest_gen(self) -> int:
        slr_row = self._slr_conn.execute(
            "SELECT slr_generation FROM slr_edition_ledger WHERE slr_domain_slot = ?",
            ("restriction",),
        ).fetchone()
        return int(slr_row[0]) if slr_row else 1

    def list_slr_restrictions(self) -> List[TariffGuideRestrictionRule]:
        slr_rows = self._slr_conn.execute(
            "SELECT plan_id, slr_block_reason, slr_win_start, slr_win_end, slr_is_blocked "
            "FROM slr_restriction_rules ORDER BY plan_id ASC, slr_win_start ASC"
        ).fetchall()
        return [
            TariffGuideRestrictionRule(
                plan_id=r[0],
                slr_block_reason=r[1],
                slr_win_start=r[2],
                slr_win_end=r[3],
                slr_is_blocked=bool(r[4]),
            )
            for r in slr_rows
        ]

    def set_slr_restriction(self, slr_payload: Dict[str, Any], slr_at: str) -> Dict[str, Any]:
        slr_tid = str(slr_payload.get("plan_id", slr_payload.get("item_id", ""))).strip()
        slr_rc = str(slr_payload.get("reason", slr_payload.get("reason_code", "SLR_MANUAL_HOLD"))).strip()
        slr_ws = str(slr_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        slr_we = str(slr_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        slr_sp = bool(slr_payload.get("suspended", True))
        if not slr_tid or slr_we <= slr_ws:
            raise ValueError("SLR_INVALID_RESTRICTION")
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT INTO slr_restriction_rules (plan_id, slr_block_reason, slr_win_start, slr_win_end, slr_is_blocked) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(plan_id, slr_win_start) DO UPDATE SET "
                "slr_block_reason=excluded.slr_block_reason, slr_win_end=excluded.slr_win_end, slr_is_blocked=excluded.slr_is_blocked",
                (slr_tid, slr_rc, slr_ws, slr_we, 1 if slr_sp else 0),
            )
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = slr_generation + 1, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_at, "restriction"),
            )
        return {"plan_id": slr_tid, "suspended": slr_sp, "restriction_generation": self.current_slr_rest_gen()}

    def upsert_slr_grant(self, slr_payload: Dict[str, Any], slr_at: str) -> Dict[str, Any]:
        slr_uid = str(slr_payload.get("user_id", "")).strip()
        slr_ten = str(slr_payload.get("tenant", "")).strip()
        slr_rol = str(slr_payload.get("role", "")).strip()
        slr_ws = str(slr_payload.get("win_start", "2026-01-01T00:00:00Z")).strip()
        slr_we = str(slr_payload.get("win_end", "2027-01-01T00:00:00Z")).strip()
        slr_rev = bool(slr_payload.get("revoked", False))
        if not slr_uid or slr_we <= slr_ws:
            raise ValueError("SLR_INVALID_GRANT")
        slr_k = f"slr_grant:{slr_uid}"
        slr_doc = json.dumps(
            {"user_id": slr_uid, "tenant": slr_ten, "role": slr_rol, "win_start": slr_ws, "win_end": slr_we, "revoked": slr_rev},
            ensure_ascii=False,
        )
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT INTO slr_runtime_state (slr_state_key, slr_state_json, slr_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(slr_state_key) DO UPDATE SET slr_state_json=excluded.slr_state_json, slr_updated_at=excluded.slr_updated_at",
                (slr_k, slr_doc, slr_at),
            )
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = slr_generation + 1, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_at, "restriction"),
            )
        return {"user_id": slr_uid, "revoked": slr_rev, "restriction_generation": self.current_slr_rest_gen()}

    def get_slr_grant(self, slr_uid: Optional[str]) -> Optional[TariffGuideAccessGrant]:
        if not slr_uid:
            return None
        slr_row = self._slr_conn.execute(
            "SELECT slr_state_json FROM slr_runtime_state WHERE slr_state_key = ?",
            (f"slr_grant:{slr_uid}",),
        ).fetchone()
        if slr_row is None:
            return None
        slr_d = json.loads(slr_row[0])
        return TariffGuideAccessGrant(
            slr_user_id=str(slr_d["user_id"]),
            slr_tenant=str(slr_d["tenant"]),
            slr_role=str(slr_d["role"]),
            slr_win_start=str(slr_d["win_start"]),
            slr_win_end=str(slr_d["win_end"]),
            slr_revoked=bool(slr_d["revoked"]),
        )

    def evaluate_slr_items(
        self,
        tariff_plans: Sequence[TariffGuideCatalogItem],
        slr_at: str,
        slr_uid: Optional[str] = None,
    ) -> TariffGuideVisibilitySnapshot:
        slr_gr = self.get_slr_grant(slr_uid)
        slr_vids, slr_blk, slr_am, slr_mr = slr_evaluate_visibility(
            tariff_plans, self.list_slr_restrictions(), slr_at, slr_grant=slr_gr
        )
        return TariffGuideVisibilitySnapshot(
            slr_rest_gen=self.current_slr_rest_gen(),
            slr_visible_ids=tuple(slr_vids),
            slr_blocked=tuple(slr_blk),
            slr_all_masked=slr_am,
            slr_mask_reason=slr_mr,
        )
