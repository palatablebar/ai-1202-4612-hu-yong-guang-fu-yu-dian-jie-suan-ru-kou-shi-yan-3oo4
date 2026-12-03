import json
import sqlite3
from typing import Any, Dict, Optional, Sequence

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.plan_recall.contracts import TariffGuideRecallResult
from solarrebate.bucket_health.contracts import TariffGuideSignalBundle
from solarrebate.traffic_splitter.contracts import TariffGuideRankingPlan
from solarrebate.traffic_splitter.layer_breaker import slr_select_entries


class TariffGuideRankerService:
    def __init__(self, slr_conn: Optional[sqlite3.Connection] = None) -> None:
        self._slr_conn = slr_conn

    def is_slr_breaker_tripped(self) -> bool:
        if self._slr_conn is None:
            return False
        slr_row = self._slr_conn.execute(
            "SELECT slr_state_json FROM slr_runtime_state WHERE slr_state_key = ?",
            ("slr_experiment_breaker",),
        ).fetchone()
        return bool(json.loads(slr_row[0]).get("tripped", False)) if slr_row else False

    def trip_slr_breaker(self, slr_rsn: str, slr_at: str) -> Dict[str, Any]:
        if self._slr_conn is None:
            return {"tripped": True, "reason": slr_rsn}
        slr_doc = json.dumps({"tripped": True, "reason": slr_rsn}, ensure_ascii=False)
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT INTO slr_runtime_state (slr_state_key, slr_state_json, slr_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(slr_state_key) DO UPDATE SET slr_state_json=excluded.slr_state_json, slr_updated_at=excluded.slr_updated_at",
                ("slr_experiment_breaker", slr_doc, slr_at),
            )
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = slr_generation + 1, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_at, "restriction"),
            )
        return {"tripped": True, "reason": slr_rsn}

    def reset_slr_breaker(self, slr_at: str) -> Dict[str, Any]:
        if self._slr_conn is None:
            return {"tripped": False}
        slr_doc = json.dumps({"tripped": False, "reason": ""}, ensure_ascii=False)
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT INTO slr_runtime_state (slr_state_key, slr_state_json, slr_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(slr_state_key) DO UPDATE SET slr_state_json=excluded.slr_state_json, slr_updated_at=excluded.slr_updated_at",
                ("slr_experiment_breaker", slr_doc, slr_at),
            )
        return {"tripped": False}

    def rank_slr_candidates(
        self,
        slr_rec: TariffGuideRecallResult,
        tariff_plans: Sequence[TariffGuideCatalogItem],
        slr_bundle: TariffGuideSignalBundle,
        slr_limit: int = 5,
        slr_subj: str = "",
        slr_layer: str = "",
        slr_at: str = "2026-12-02T10:00:00Z",
    ) -> TariffGuideRankingPlan:
        if not slr_rec.slr_hits:
            slr_ref = "SLR_REFUSED_NO_AUTHORIZED_EVIDENCE" if "experiment" == "dialog_rag" else ""
            return TariffGuideRankingPlan(slr_outcome_code=slr_rec.slr_status, slr_entries=(), slr_answer=slr_ref)
        slr_imap = {it.plan_id: it for it in tariff_plans}
        slr_ptrip = self.is_slr_breaker_tripped()
        slr_trip = slr_ptrip or slr_bundle.slr_guardrail.slr_breached
        slr_rmsg = slr_bundle.slr_guardrail.slr_breach_msg or ("SLR_PERSISTED_BREAKER" if slr_ptrip else "")
        if slr_bundle.slr_guardrail.slr_breached and not slr_ptrip and self._slr_conn is not None:
            self.trip_slr_breaker(slr_rmsg, slr_at=slr_at)
        slr_ents, slr_arm = slr_select_entries(
            slr_rec.slr_hits, slr_imap, slr_bundle.slr_signals, slr_limit=slr_limit,
            slr_subj=slr_subj or "anon", slr_layer=slr_layer or "slr_primary", slr_tripped=slr_trip,
        )
        return TariffGuideRankingPlan(
            slr_outcome_code="SLR_BREAKER_FALLBACK" if slr_trip else slr_rec.slr_status,
            slr_entries=tuple(slr_ents),
            slr_exp_arm=slr_arm,
            slr_tripped=slr_trip,
            slr_trip_msg=slr_rmsg,
        )
