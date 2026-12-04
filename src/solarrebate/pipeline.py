"""户用光伏余电结算入口实验主业务编排管道：串联 7 个独立子包并维护四维版本同步。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from solarrebate.db_store import SolarGridLedger
from solarrebate.grid_query.service import TariffGuideLexiconService
from solarrebate.tariff_catalog.service import TariffGuideCatalogConflictError, TariffGuideCatalogService
from solarrebate.eligibility_fence.service import TariffGuideRestrictionService
from solarrebate.plan_recall.service import TariffGuideRecallService
from solarrebate.bucket_health.service import TariffGuideTelemetryService
from solarrebate.traffic_splitter.service import TariffGuideRankerService
from solarrebate.experiment_audit.service import TariffGuideAuditService, TariffGuideStaleReceiptError


class RebateRouterPipeline:
    """负责户用光伏余电结算入口实验的在线检索、暂存发布、回滚、禁售更新与回执核验。"""

    def __init__(self, store: SolarGridLedger) -> None:
        self.slr_store = store
        self.slr_lock = threading.RLock()
        conn = store.connection
        self.slr_lexicon = TariffGuideLexiconService(conn)
        self.slr_catalog = TariffGuideCatalogService(conn)
        self.slr_restriction = TariffGuideRestrictionService(conn)
        self.slr_recall = TariffGuideRecallService()
        self.slr_telemetry = TariffGuideTelemetryService(conn)
        self.slr_ranker = TariffGuideRankerService(conn)
        self.slr_audit = TariffGuideAuditService(conn)

    def read_slr_status(self) -> Dict[str, Any]:
        """汇总数据库模式、表记录数、四维世代与熔断状态。"""
        with self.slr_lock:
            editions = self.slr_audit.read_slr_editions()
            return {
                "service": "solarrebate",
                "title": "户用光伏余电结算入口实验",
                "mode": "experiment",
                "db_path": str(self.slr_store.slr_db_path),
                "journal_mode": self.slr_store.read_slr_journal_mode(),
                "editions": editions.serialize_slr_editions(),
                "active_schema": self.slr_telemetry.active_slr_schema(),
                "breaker_tripped": self.slr_ranker.is_slr_breaker_tripped(),
                "counts": self.slr_store.fetch_slr_counts(),
            }

    def execute_slr_query(
        self,
        query_text: str,
        at: str = "2026-12-02T10:00:00Z",
        zone: str = "",
        limit: int = 5,
        user_id: Optional[str] = None,
        subject_id: str = "",
        layer: str = "",
        history: Optional[Sequence[str]] = None,
        export_receipt_path: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """执行从词典解析、禁售过滤、双路召回、双时点遥测到重排与回执签发的完整链路。"""
        with self.slr_lock:
            parsed = self.slr_lexicon.parse_slr_request(
                query_text,
                at,
                history,
            )
            items = self.slr_catalog.list_slr_items()
            cat_gen = self.slr_catalog.current_slr_cat_gen()
            visibility = self.slr_restriction.evaluate_slr_items(
                items,
                at,
                user_id,
            )
            recall_res = self.slr_recall.retrieve_slr_candidates(
                parsed,
                items,
                visibility,
                zone,
            )
            bundle = self.slr_telemetry.resolve_slr_bundle(items, at)
            plan = self.slr_ranker.rank_slr_candidates(
                recall_res,
                items,
                bundle,
                limit,
                subject_id,
                layer,
                at,
            )
            slip = self.slr_audit.issue_slr_receipt(
                parsed,
                visibility,
                plan,
                cat_gen,
                bundle.slr_tel_gen,
                at,
                export_receipt_path,
            )
            plan_data = plan.serialize_slr_plan()
            return {
                "service": "solarrebate",
                "evaluated_at": at,
                "outcome_code": plan_data["outcome_code"],
                "settlement_guides": plan_data["settlement_guides"],
                "quota_allocation": plan_data["quota_allocation"],
                "experiment_arm": plan_data["experiment_arm"],
                "breaker_tripped": plan_data["breaker_tripped"],
                "breaker_reason": plan_data["breaker_reason"],
                "grounded_answer": plan_data["grounded_answer"],
                "query_analysis": parsed.serialize_slr_query(),
                "visibility": visibility.serialize_slr_visibility(),
                "recall": recall_res.serialize_slr_recall(),
                "telemetry": bundle.serialize_slr_bundle(),
                "receipt": slip.serialize_slr_receipt(),
            }

    def upsert_slr_lexicon_rule(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_lexicon.upsert_slr_rule(payload, at)

    def list_slr_lexicon_rules(self) -> List[Dict[str, Any]]:
        with self.slr_lock:
            return [r.serialize_slr_rule() for r in self.slr_lexicon.list_slr_rules()]

    def stage_slr_catalog_batch(
        self,
        batch_id: str,
        rows: Sequence[Dict[str, Any]],
        at: str,
    ) -> Dict[str, Any]:
        with self.slr_lock:
            summary = self.slr_catalog.stage_slr_batch(batch_id, rows, at)
            return summary.serialize_slr_stage()

    def publish_slr_catalog_batch(
        self,
        batch_id: str,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.slr_lock:
            edition = self.slr_catalog.publish_slr_batch(batch_id, expected_generation, at)
            return edition.serialize_slr_edition()

    def restore_slr_catalog_generation(
        self,
        target_generation: int,
        expected_generation: int,
        at: str,
    ) -> Dict[str, Any]:
        with self.slr_lock:
            edition = self.slr_catalog.restore_slr_generation(target_generation, expected_generation, at)
            return edition.serialize_slr_edition()

    def list_slr_catalog_items(self) -> List[Dict[str, Any]]:
        with self.slr_lock:
            return [it.serialize_slr_item() for it in self.slr_catalog.list_slr_items()]

    def set_slr_restriction(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_restriction.set_slr_restriction(payload, at)

    def upsert_slr_grant(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_restriction.upsert_slr_grant(payload, at)

    def ingest_slr_telemetry(self, payload: Dict[str, Any], at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_telemetry.ingest_slr_point(payload, at)

    def trip_slr_breaker(self, reason: str, at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_ranker.trip_slr_breaker(reason, at)

    def reset_slr_breaker(self, at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_ranker.reset_slr_breaker(at)

    def verify_slr_receipt(self, receipt_id: str, at: Optional[str] = None) -> Dict[str, Any]:
        with self.slr_lock:
            chk = self.slr_audit.verify_slr_receipt(receipt_id, slr_at=at)
            return chk.serialize_slr_check()

    def submit_slr_feedback(self, receipt_id: str, note: str, at: str) -> Dict[str, Any]:
        with self.slr_lock:
            return self.slr_audit.submit_slr_feedback(receipt_id, note, at)


TariffGuidePipelineConflictError = TariffGuideCatalogConflictError
TariffGuidePipelineStaleReceiptError = TariffGuideStaleReceiptError
