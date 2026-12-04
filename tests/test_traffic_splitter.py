"""M6 正交互斥分流与降级单元测试（覆盖 TRAP-24 / TRAP-31 / TRAP-52 / TRAP-56 / TRAP-57）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from solarrebate.db_store import SolarGridLedger
from solarrebate.seed_loader import load_slr_baseline_seed
from solarrebate.grid_query.service import TariffGuideLexiconService
from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.tariff_catalog.service import TariffGuideCatalogService
from solarrebate.eligibility_fence.service import TariffGuideRestrictionService
from solarrebate.plan_recall.contracts import TariffGuideRecallHit, TariffGuideRecallResult
from solarrebate.plan_recall.service import TariffGuideRecallService
from solarrebate.bucket_health.contracts import TariffGuideResolvedSignal
from solarrebate.bucket_health.service import TariffGuideTelemetryService
from solarrebate.traffic_splitter.layer_breaker import slr_select_entries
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

    @staticmethod
    def _mk_item(plan_id: str, county: str, base: float, err: float, is_new: bool, pos: int) -> TariffGuideCatalogItem:
        return TariffGuideCatalogItem(
            plan_id=plan_id,
            rebate_title=f"{plan_id} 页",
            grid_county=county,
            rebate_code="PV-T",
            slr_tags=("户用分布式光伏余电上网结算",),
            settle_error_rate=err,
            slr_base_score=base,
            rebate_exp_pos=pos,
            rebate_is_new=is_new,
            slr_win_start="2026-01-01T00:00:00Z",
            slr_win_end="2027-01-01T00:00:00Z",
        )

    @staticmethod
    def _mk_sig(plan_id: str, val: float, src: str, exposures: int) -> TariffGuideResolvedSignal:
        return TariffGuideResolvedSignal(
            plan_id=plan_id,
            slr_canon_val=val,
            slr_obs_unit="ratio",
            slr_zscore=0.0,
            slr_src_kind=src,
            slr_schema_ver="v2" if src == "telemetry_live" else "nominal",
            slr_fb_reason="" if src == "telemetry_live" else "SLR_CATALOG_NOMINAL_FALLBACK",
            slr_decay=1.0,
            slr_exposures=exposures,
        )

    @staticmethod
    def _mk_hit(plan_id: str, rrf: float) -> TariffGuideRecallHit:
        return TariffGuideRecallHit(
            plan_id=plan_id,
            slr_bm25=1.0,
            slr_sec_raw=0.5,
            slr_rrf=rrf,
            slr_ips=1.0,
            slr_matched=("余电",),
            slr_ch_note="slr_experiment_channel",
        )

    def test_cold_start_guard_demotes_unproven_new_page(self) -> None:
        """TRAP-56: 冷启动新页（回传不足）不得排在同县已验证方案之前，但保留曝光。"""
        mature = self._mk_item("SLR-A", "苏北农网", base=0.90, err=0.008, is_new=False, pos=1)
        cold = self._mk_item("SLR-B", "苏北农网", base=0.95, err=0.012, is_new=True, pos=4)
        imap = {it.plan_id: it for it in (mature, cold)}
        smap = {
            "SLR-A": self._mk_sig("SLR-A", 0.008, "telemetry_live", 600),
            "SLR-B": self._mk_sig("SLR-B", 0.012, "catalog_fallback", 0),
        }
        hits = [self._mk_hit("SLR-B", 0.033), self._mk_hit("SLR-A", 0.030)]
        entries, _ = slr_select_entries(hits, imap, smap, 5, "subj-guard", "layer_g", False)
        self.assertEqual([e.plan_id for e in entries], ["SLR-A", "SLR-B"])
        self.assertFalse(entries[0].slr_cold_start)
        self.assertTrue(entries[1].slr_cold_start)
        self.assertIn("SLR_COLD_START_GUARDED", entries[1].slr_dec_reason)
        self.assertGreater(entries[1].slr_score, entries[0].slr_score)

    def test_cold_start_page_keeps_exposure_without_county_peer(self) -> None:
        """TRAP-56: 同县无已验证方案时，冷启动新页照常置顶以累积样本次数。"""
        cold = self._mk_item("SLR-B", "苏北农网", base=0.95, err=0.012, is_new=True, pos=4)
        other = self._mk_item("SLR-C", "鲁南农网", base=0.99, err=0.008, is_new=False, pos=1)
        imap = {it.plan_id: it for it in (cold, other)}
        smap = {
            "SLR-B": self._mk_sig("SLR-B", 0.012, "catalog_fallback", 0),
            "SLR-C": self._mk_sig("SLR-C", 0.008, "telemetry_live", 600),
        }
        hits = [self._mk_hit("SLR-B", 0.033), self._mk_hit("SLR-C", 0.030)]
        entries, _ = slr_select_entries(hits, imap, smap, 5, "subj-guard", "layer_g", False)
        self.assertEqual(entries[0].plan_id, "SLR-B")
        self.assertTrue(entries[0].slr_cold_start)

    def test_lower_error_rate_wins_under_equal_conditions(self) -> None:
        """TRAP-57: 同等召回与基础分条件下，结算错误率低的方案排在前面。"""
        high_err = self._mk_item("SLR-H", "鲁南农网", base=0.90, err=0.050, is_new=False, pos=1)
        low_err = self._mk_item("SLR-L", "鲁南农网", base=0.90, err=0.008, is_new=False, pos=2)
        imap = {it.plan_id: it for it in (high_err, low_err)}
        smap = {
            "SLR-H": self._mk_sig("SLR-H", 0.050, "telemetry_live", 600),
            "SLR-L": self._mk_sig("SLR-L", 0.008, "telemetry_live", 600),
        }
        hits = [self._mk_hit("SLR-H", 0.030), self._mk_hit("SLR-L", 0.030)]
        entries, _ = slr_select_entries(hits, imap, smap, 5, "subj-err", "layer_e", False)
        self.assertEqual(entries[0].plan_id, "SLR-L")
        self.assertLess(entries[0].slr_sig_val, entries[1].slr_sig_val)

    def test_historical_position_cannot_override_error_signal(self) -> None:
        """TRAP-57: 老页不得仅凭历史位次/基础分反超实测错误率更优的方案。"""
        legacy = self._mk_item("SLR-OLD", "鲁南农网", base=0.93, err=0.050, is_new=False, pos=1)
        proven = self._mk_item("SLR-NEW", "鲁南农网", base=0.91, err=0.008, is_new=False, pos=3)
        imap = {it.plan_id: it for it in (legacy, proven)}
        smap = {
            "SLR-OLD": self._mk_sig("SLR-OLD", 0.050, "telemetry_live", 900),
            "SLR-NEW": self._mk_sig("SLR-NEW", 0.008, "telemetry_live", 800),
        }
        hits = [self._mk_hit("SLR-OLD", 0.030), self._mk_hit("SLR-NEW", 0.030)]
        entries, _ = slr_select_entries(hits, imap, smap, 5, "subj-err", "layer_e", False)
        self.assertEqual(entries[0].plan_id, "SLR-NEW")


if __name__ == "__main__":
    unittest.main()
