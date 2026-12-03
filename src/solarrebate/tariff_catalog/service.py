import json
import sqlite3
from typing import Any, Dict, List, Sequence

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem, TariffGuideEditionRecord, TariffGuideStageSummary
from solarrebate.tariff_catalog.plan_editions import (
    slr_deserialize_catalog,
    slr_serialize_catalog,
    slr_validate_stage_rows,
)


class TariffGuideCatalogConflictError(RuntimeError):
    pass


class TariffGuideCatalogService:
    def __init__(self, slr_conn: sqlite3.Connection) -> None:
        self._slr_conn = slr_conn

    def current_slr_cat_gen(self) -> int:
        slr_row = self._slr_conn.execute(
            "SELECT slr_generation FROM slr_edition_ledger WHERE slr_domain_slot = ?",
            ("catalog",),
        ).fetchone()
        return int(slr_row[0]) if slr_row else 1

    def list_slr_items(self) -> List[TariffGuideCatalogItem]:
        slr_rows = self._slr_conn.execute(
            "SELECT plan_id, rebate_title, grid_county, rebate_code, rebate_tags_json, settle_error_rate, "
            "slr_base_score, rebate_exp_pos, rebate_is_new, slr_win_start, slr_win_end, rebate_meta_json "
            "FROM slr_active_rebates ORDER BY plan_id ASC"
        ).fetchall()
        return [
            TariffGuideCatalogItem(
                plan_id=r[0],
                rebate_title=r[1],
                grid_county=r[2],
                rebate_code=r[3],
                slr_tags=tuple(json.loads(r[4])),
                settle_error_rate=float(r[5]),
                slr_base_score=float(r[6]),
                rebate_exp_pos=int(r[7]),
                rebate_is_new=bool(r[8]),
                slr_win_start=r[9],
                slr_win_end=r[10],
                slr_meta=json.loads(r[11]),
            )
            for r in slr_rows
        ]

    def stage_slr_batch(self, slr_batch_id: str, slr_rows: Sequence[Dict[str, Any]], slr_at: str) -> TariffGuideStageSummary:
        slr_bid = slr_batch_id.strip()
        if not slr_bid:
            raise ValueError("SLR_EMPTY_BATCH_ID")
        slr_ok, slr_bad = slr_validate_stage_rows(slr_rows)
        with self._slr_conn:
            self._slr_conn.execute("DELETE FROM slr_staged_rebates WHERE slr_batch_id = ?", (slr_bid,))
            for tariff_plan in slr_ok:
                self._slr_conn.execute(
                    "INSERT INTO slr_staged_rebates (slr_batch_id, plan_id, slr_snapshot_json, slr_updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (slr_bid, tariff_plan.plan_id, json.dumps(tariff_plan.serialize_slr_item(), ensure_ascii=False), slr_at),
                )
        return TariffGuideStageSummary(slr_batch_id=slr_bid, slr_accepted_n=len(slr_ok), slr_rejected_rows=tuple(slr_bad))

    def _save_slr_snapshot(self, slr_gen: int, slr_act: str, slr_at: str) -> TariffGuideEditionRecord:
        slr_cur = self.list_slr_items()
        slr_blob = slr_serialize_catalog(slr_cur)
        self._slr_conn.execute(
            "INSERT OR REPLACE INTO slr_catalog_snapshots (slr_generation, slr_source_action, slr_updated_at, slr_snapshot_json) "
            "VALUES (?, ?, ?, ?)",
            (slr_gen, slr_act, slr_at, slr_blob),
        )
        return TariffGuideEditionRecord(slr_generation=slr_gen, slr_item_n=len(slr_cur), slr_source_action=slr_act, slr_pub_at=slr_at)

    def _upsert_slr_row(self, tariff_plan: TariffGuideCatalogItem) -> None:
        self._slr_conn.execute(
            "INSERT INTO slr_active_rebates "
            "(plan_id, rebate_title, grid_county, rebate_code, rebate_tags_json, settle_error_rate, "
            "slr_base_score, rebate_exp_pos, rebate_is_new, slr_win_start, slr_win_end, rebate_meta_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(plan_id) DO UPDATE SET "
            "rebate_title=excluded.rebate_title, grid_county=excluded.grid_county, rebate_code=excluded.rebate_code, "
            "rebate_tags_json=excluded.rebate_tags_json, settle_error_rate=excluded.settle_error_rate, "
            "slr_base_score=excluded.slr_base_score, rebate_exp_pos=excluded.rebate_exp_pos, "
            "rebate_is_new=excluded.rebate_is_new, slr_win_start=excluded.slr_win_start, "
            "slr_win_end=excluded.slr_win_end, rebate_meta_json=excluded.rebate_meta_json",
            (
                tariff_plan.plan_id,
                tariff_plan.rebate_title,
                tariff_plan.grid_county,
                tariff_plan.rebate_code,
                json.dumps(list(tariff_plan.slr_tags), ensure_ascii=False),
                tariff_plan.settle_error_rate,
                tariff_plan.slr_base_score,
                tariff_plan.rebate_exp_pos,
                1 if tariff_plan.rebate_is_new else 0,
                tariff_plan.slr_win_start,
                tariff_plan.slr_win_end,
                json.dumps(tariff_plan.slr_meta, ensure_ascii=False),
            ),
        )

    def publish_slr_batch(self, slr_batch_id: str, slr_exp_gen: int, slr_at: str) -> TariffGuideEditionRecord:
        slr_live = self.current_slr_cat_gen()
        if int(slr_exp_gen) != slr_live:
            raise TariffGuideCatalogConflictError(f"SLR_STALE_GENERATION: expected={slr_exp_gen} live={slr_live}")
        slr_staged = self._slr_conn.execute(
            "SELECT slr_snapshot_json FROM slr_staged_rebates WHERE slr_batch_id = ? ORDER BY plan_id ASC",
            (slr_batch_id,),
        ).fetchall()
        if not slr_staged:
            raise ValueError(f"SLR_EMPTY_STAGE_BATCH: {slr_batch_id}")
        with self._slr_conn:
            slr_has = self._slr_conn.execute("SELECT 1 FROM slr_catalog_snapshots WHERE slr_generation = ?", (slr_live,)).fetchone()
            if slr_has is None:
                self._save_slr_snapshot(slr_live, "baseline", slr_at)
            for (slr_pstr,) in slr_staged:
                tariff_plan = slr_deserialize_catalog("[" + slr_pstr + "]")[0]
                self._upsert_slr_row(tariff_plan)
            self._slr_conn.execute("DELETE FROM slr_staged_rebates WHERE slr_batch_id = ?", (slr_batch_id,))
            slr_next = slr_live + 1
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = ?, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_next, slr_at, "catalog"),
            )
            return self._save_slr_snapshot(slr_next, f"publish:{slr_batch_id}", slr_at)

    def restore_slr_generation(self, slr_target_gen: int, slr_exp_gen: int, slr_at: str) -> TariffGuideEditionRecord:
        slr_live = self.current_slr_cat_gen()
        if int(slr_exp_gen) != slr_live:
            raise TariffGuideCatalogConflictError(f"SLR_STALE_GENERATION: expected={slr_exp_gen} live={slr_live}")
        slr_snap = self._slr_conn.execute(
            "SELECT slr_snapshot_json FROM slr_catalog_snapshots WHERE slr_generation = ?",
            (int(slr_target_gen),),
        ).fetchone()
        if slr_snap is None:
            raise ValueError(f"SLR_UNKNOWN_SNAPSHOT: {slr_target_gen}")
        tariff_plans = slr_deserialize_catalog(slr_snap[0])
        with self._slr_conn:
            self._slr_conn.execute("DELETE FROM slr_active_rebates")
            for tariff_plan in tariff_plans:
                self._upsert_slr_row(tariff_plan)
            slr_next = slr_live + 1
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = ?, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_next, slr_at, "catalog"),
            )
            return self._save_slr_snapshot(slr_next, f"restore:{slr_target_gen}", slr_at)
