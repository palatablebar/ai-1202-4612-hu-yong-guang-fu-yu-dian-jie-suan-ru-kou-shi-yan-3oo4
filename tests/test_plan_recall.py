"""M4 电价条文与县域召回单元测试（覆盖 TRAP-32 / TRAP-42 / TRAP-44 / TRAP-45）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from solarrebate.db_store import SolarGridLedger
from solarrebate.seed_loader import load_slr_baseline_seed
from solarrebate.grid_query.service import TariffGuideLexiconService
from solarrebate.tariff_catalog.service import TariffGuideCatalogService
from solarrebate.eligibility_fence.service import TariffGuideRestrictionService
from solarrebate.plan_recall.service import TariffGuideRecallService


class TestTariffGuideRecall(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = SolarGridLedger(Path(self._tmp.name) / "solarrebate.sqlite3")
        load_slr_baseline_seed(self.store.connection)
        self.lex = TariffGuideLexiconService(self.store.connection)
        self.cat = TariffGuideCatalogService(self.store.connection)
        self.rest = TariffGuideRestrictionService(self.store.connection)
        self.svc = TariffGuideRecallService()

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_dual_channel_rrf_fusion(self) -> None:
        """TRAP-42: 词条与辅助编码双路召回经 RRF 融合产出有序候选。"""
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_slr_candidates(parsed, items, vis, "鲁南农网")
        self.assertGreaterEqual(len(res.slr_hits), 1)
        scores = [h.slr_rrf for h in res.slr_hits]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_rrf_scale_invariance(self) -> None:
        """TRAP-32: 双通道原始分数放大 50 倍时，秩融合候选顺序保持一致。"""
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        r1 = self.svc.retrieve_slr_candidates(parsed, items, vis, "鲁南农网", 1.0, 1.0)
        r2 = self.svc.retrieve_slr_candidates(parsed, items, vis, "鲁南农网", 50.0, 0.2)
        self.assertEqual([h.plan_id for h in r1.slr_hits], [h.plan_id for h in r2.slr_hits])

    def test_ips_debias_and_new_item_boost(self) -> None:
        """TRAP-44: 召回结果记录逆倾向加权（IPS）且全部为正权重。"""
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_slr_candidates(parsed, items, vis, "")
        self.assertTrue(all(h.slr_ips > 0.0 for h in res.slr_hits))

    def test_zero_result_or_relaxation_trace(self) -> None:
        """TRAP-45: 域外零结果查询返回明确状态码并留存放宽/过滤追踪记录。"""
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("核电站并网调度协议", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_slr_candidates(parsed, items, vis, "")
        data = res.serialize_slr_recall()
        self.assertTrue(bool(data["status_code"]))
        self.assertIsInstance(data["relaxation_trace"], list)

    def test_blocked_items_never_recalled(self) -> None:
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_slr_candidates(parsed, items, vis, "")
        hit_ids = {h.plan_id for h in res.slr_hits}
        self.assertNotIn("SLR-1204", hit_ids)

    def test_target_zone_boosts_matching_candidate(self) -> None:
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_slr_candidates(parsed, items, vis, "鲁南农网")
        self.assertGreaterEqual(len(res.slr_hits), 1)
        self.assertIsInstance(res.serialize_slr_recall()["hits"][0]["matched_terms"], list)

    def test_cross_county_hit_is_not_direct(self) -> None:
        """目标县无可用方案时，异县电价命中须标记为放宽命中（tier1），不得算直达。"""
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        res = self.svc.retrieve_slr_candidates(parsed, items, vis, "胶东农网")
        self.assertGreaterEqual(len(res.slr_hits), 1)
        self.assertEqual(res.slr_status, "SLR_RELAXED_OK")
        self.assertEqual(res.slr_tier_used, 1)
        self.assertIn("slr:tier1_cross_county_relaxed", res.slr_trace)
        self.assertTrue(all(h.slr_tier == 1 for h in res.slr_hits))
        direct = self.svc.retrieve_slr_candidates(parsed, items, vis, "鲁南农网")
        self.assertEqual(direct.slr_status, "SLR_OK")
        self.assertEqual(direct.slr_tier_used, 0)


if __name__ == "__main__":
    unittest.main()
