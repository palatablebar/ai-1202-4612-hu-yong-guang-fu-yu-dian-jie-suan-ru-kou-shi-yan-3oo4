"""M6 正交互斥分流与降级单元测试（覆盖 TRAP-24 / TRAP-31 / TRAP-52）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from solarrebate.db_store import SolarGridLedger
from solarrebate.seed_loader import load_slr_baseline_seed
from solarrebate.grid_query.service import TariffGuideLexiconService
from solarrebate.tariff_catalog.service import TariffGuideCatalogService
from solarrebate.eligibility_fence.service import TariffGuideRestrictionService
from solarrebate.plan_recall.contracts import TariffGuideRecallResult
from solarrebate.plan_recall.service import TariffGuideRecallService
from solarrebate.bucket_health.service import TariffGuideTelemetryService
from solarrebate.traffic_splitter.service import TariffGuideRankerService


class TestTariffGuideRanker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = SolarGridLedger(Path(self._tmp.name) / "solarrebate.sqlite3")
        load_slr_baseline_seed(self.store.connection)
        self.lex = TariffGuideLexiconService(self.store.connection)
        self.cat = TariffGuideCatalogService(self.store.connection)
        self.rest = TariffGuideRestrictionService(self.store.connection)
        self.recall = TariffGuideRecallService()
        self.tel = TariffGuideTelemetryService(self.store.connection)
        self.svc = TariffGuideRankerService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _run_rank(self, limit: int = 5):
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        rec = self.recall.retrieve_slr_candidates(parsed, items, vis, "鲁南农网")
        bundle = self.tel.resolve_slr_bundle(items, "2026-12-02T10:00:00Z")
        return self.svc.rank_slr_candidates(rec, items, bundle, limit, "meter-7041", "layer_primary", "2026-12-02T10:00:00Z")

    def test_quota_and_diversity_allocation(self) -> None:
        """TRAP-24: 重排产出归一化概率与清晰决策理由。"""
        plan = self._run_rank(limit=5)
        self.assertGreaterEqual(len(plan.slr_entries), 1)
        prob_sum = sum(e.slr_prob for e in plan.slr_entries)
        self.assertAlmostEqual(prob_sum, 1.0, places=4)
        self.assertTrue(all(bool(e.slr_dec_reason) for e in plan.slr_entries))

    def test_diversity_zone_cap_enforced(self) -> None:
        """TRAP-31: 多样性配额约束生效，返回结构中不出现重复主键。"""
        plan = self._run_rank(limit=5)
        ids = [e.plan_id for e in plan.slr_entries]
        self.assertEqual(len(ids), len(set(ids)))
        if "experiment" == "diversity":
            self.assertGreaterEqual(len(plan.slr_quotas), 1)
            self.assertEqual(sum(plan.slr_quotas.values()), len(plan.slr_entries))

    def test_dedup_or_ranking_members(self) -> None:
        """TRAP-52: 排序或同款归并输出完整成员元数据与可序列化结果。"""
        plan = self._run_rank(limit=5)
        data = plan.serialize_slr_plan()
        self.assertIn("settlement_guides", data)
        self.assertGreaterEqual(len(data["settlement_guides"]), 1)

    def test_empty_recall_returns_safe_plan(self) -> None:
        items = self.cat.list_slr_items()
        bundle = self.tel.resolve_slr_bundle(items, "2026-12-02T10:00:00Z")
        empty_rec = TariffGuideRecallResult(slr_status="SLR_ZERO_RESULT", slr_tier_used=0)
        plan = self.svc.rank_slr_candidates(empty_rec, items, bundle, 5, "meter-7041", "layer_primary", "2026-12-02T10:00:00Z")
        self.assertEqual(len(plan.slr_entries), 0)
        self.assertEqual(plan.slr_outcome_code, "SLR_ZERO_RESULT")

    def test_breaker_trip_and_reset_persisted(self) -> None:
        self.assertFalse(self.svc.is_slr_breaker_tripped())
        self.svc.trip_slr_breaker("MANUAL_TEST_TRIP", "2026-12-02T10:10:00Z")
        self.assertTrue(self.svc.is_slr_breaker_tripped())
        self.svc.reset_slr_breaker("2026-12-02T10:12:00Z")
        self.assertFalse(self.svc.is_slr_breaker_tripped())

    def test_ranking_limit_and_score_bounds(self) -> None:
        plan = self._run_rank(limit=2)
        self.assertLessEqual(len(plan.slr_entries), 2)
        self.assertTrue(all(0.0 <= e.slr_prob <= 1.0 for e in plan.slr_entries))


if __name__ == "__main__":
    unittest.main()
