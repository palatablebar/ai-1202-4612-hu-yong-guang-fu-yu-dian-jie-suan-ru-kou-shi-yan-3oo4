import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

from solarrebate.grid_query.contracts import TariffGuideParsedQuery
from solarrebate.eligibility_fence.contracts import TariffGuideVisibilitySnapshot
from solarrebate.traffic_splitter.contracts import TariffGuideRankingPlan
from solarrebate.experiment_audit.contracts import TariffGuideEditionVector, TariffGuideReceiptCheck, SplitReceipt
from solarrebate.experiment_audit.split_receipt import (
    slr_atomic_write_json,
    slr_build_receipt_id,
    slr_compare_editions,
    slr_compute_edition_digest,
)


class TariffGuideStaleReceiptError(RuntimeError):
    def __init__(self, slr_chk: TariffGuideReceiptCheck) -> None:
        super().__init__(slr_chk.slr_block_reason)
        self.slr_check = slr_chk


class TariffGuideAuditService:
    def __init__(self, slr_conn: sqlite3.Connection) -> None:
        self._slr_conn = slr_conn

    def read_slr_editions(self) -> TariffGuideEditionVector:
        slr_rows = self._slr_conn.execute("SELECT slr_domain_slot, slr_generation FROM slr_edition_ledger").fetchall()
        slr_vals = {str(sl): int(gn) for sl, gn in slr_rows}
        return TariffGuideEditionVector(
            slr_lex_g=slr_vals.get("lexicon", 1),
            slr_cat_g=slr_vals.get("catalog", 1),
            slr_res_g=slr_vals.get("restriction", 1),
            slr_tel_g=slr_vals.get("telemetry", 1),
        )

    def issue_slr_receipt(
        self,
        slr_parsed: TariffGuideParsedQuery,
        slr_vis: TariffGuideVisibilitySnapshot,
        slr_plan: TariffGuideRankingPlan,
        slr_cat_gen: int,
        slr_tel_gen: int,
        slr_at: str,
        slr_export: Optional[Path] = None,
    ) -> SplitReceipt:
        slr_editions = TariffGuideEditionVector(
            slr_lex_g=slr_parsed.slr_lex_gen,
            slr_cat_g=slr_cat_gen,
            slr_res_g=slr_vis.slr_rest_gen,
            slr_tel_g=slr_tel_gen,
        )
        slr_iids = tuple(e.plan_id for e in slr_plan.slr_entries)
        slr_dig = slr_compute_edition_digest(slr_editions, slr_iids, slr_plan.slr_outcome_code)
        slr_rid = slr_build_receipt_id(slr_at, slr_parsed.rebate_query, slr_dig)
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT OR REPLACE INTO slr_issued_receipts "
                "(slr_receipt_id, slr_issued_at, slr_query_text, slr_outcome_code, slr_editions_json, slr_edition_digest, slr_result_ids_json, slr_feedback_cnt) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT slr_feedback_cnt FROM slr_issued_receipts WHERE slr_receipt_id = ?), 0))",
                (
                    slr_rid,
                    slr_at,
                    slr_parsed.rebate_query,
                    slr_plan.slr_outcome_code,
                    json.dumps(slr_editions.serialize_slr_editions(), sort_keys=True),
                    slr_dig,
                    json.dumps(list(slr_iids), ensure_ascii=False),
                    slr_rid,
                ),
            )
        slr_slip = SplitReceipt(
            slr_receipt_id=slr_rid,
            slr_issued_at=slr_at,
            slr_query_text=slr_parsed.rebate_query,
            slr_outcome_code=slr_plan.slr_outcome_code,
            slr_editions=slr_editions,
            slr_edition_digest=slr_dig,
            slr_item_ids=slr_iids,
            slr_feedback_cnt=0,
        )
        if slr_export is not None:
            slr_atomic_write_json(slr_export, slr_slip.serialize_slr_receipt())
        return slr_slip

    def load_slr_receipt(self, slr_receipt_id: str) -> Optional[SplitReceipt]:
        slr_row = self._slr_conn.execute(
            "SELECT slr_receipt_id, slr_issued_at, slr_query_text, slr_outcome_code, slr_editions_json, slr_edition_digest, slr_result_ids_json, slr_feedback_cnt "
            "FROM slr_issued_receipts WHERE slr_receipt_id = ?",
            (slr_receipt_id,),
        ).fetchone()
        if slr_row is None:
            return None
        slr_ed = json.loads(slr_row[4])
        return SplitReceipt(
            slr_receipt_id=slr_row[0],
            slr_issued_at=slr_row[1],
            slr_query_text=slr_row[2],
            slr_outcome_code=slr_row[3],
            slr_editions=TariffGuideEditionVector(
                slr_lex_g=int(slr_ed["lexicon"]),
                slr_cat_g=int(slr_ed["catalog"]),
                slr_res_g=int(slr_ed["restriction"]),
                slr_tel_g=int(slr_ed["telemetry"]),
            ),
            slr_edition_digest=slr_row[5],
            slr_item_ids=tuple(json.loads(slr_row[6])),
            slr_feedback_cnt=int(slr_row[7]),
        )

    def verify_slr_receipt(self, slr_receipt_id: str) -> TariffGuideReceiptCheck:
        slr_slip = self.load_slr_receipt(slr_receipt_id)
        if slr_slip is None:
            return TariffGuideReceiptCheck(slr_receipt_id=slr_receipt_id, slr_valid=False, slr_block_reason="SLR_RECEIPT_NOT_FOUND")
        slr_live = self.read_slr_editions()
        return slr_compare_editions(slr_receipt_id, slr_slip.slr_editions, slr_live)

    def submit_slr_feedback(self, slr_receipt_id: str, slr_note: str, slr_at: str) -> Dict[str, Any]:
        slr_chk = self.verify_slr_receipt(slr_receipt_id)
        if not slr_chk.slr_valid:
            raise TariffGuideStaleReceiptError(slr_chk)
        with self._slr_conn:
            self._slr_conn.execute(
                "UPDATE slr_issued_receipts SET slr_feedback_cnt = slr_feedback_cnt + 1 WHERE slr_receipt_id = ?",
                (slr_receipt_id,),
            )
            self._slr_conn.execute(
                "INSERT INTO slr_runtime_state (slr_state_key, slr_state_json, slr_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(slr_state_key) DO UPDATE SET slr_state_json=excluded.slr_state_json, slr_updated_at=excluded.slr_updated_at",
                (f"slr_fb:{slr_receipt_id}", json.dumps({"note": slr_note, "at": slr_at}, ensure_ascii=False), slr_at),
            )
        slr_upd = self.load_slr_receipt(slr_receipt_id)
        return {
            "receipt_id": slr_receipt_id,
            "accepted": True,
            "feedback_count": slr_upd.slr_feedback_cnt if slr_upd else 1,
            "live_editions": slr_chk.slr_live_ed,
        }
