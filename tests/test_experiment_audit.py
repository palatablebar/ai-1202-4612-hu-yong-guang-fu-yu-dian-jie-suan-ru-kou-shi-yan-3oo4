"""M7 实验归因与回执核对单元测试（覆盖 TRAP-26 / TRAP-35 / TRAP-53）。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from solarrebate.db_store import SolarGridLedger
from solarrebate.seed_loader import load_slr_baseline_seed
from solarrebate.grid_query.service import TariffGuideLexiconService
from solarrebate.tariff_catalog.service import TariffGuideCatalogService
from solarrebate.eligibility_fence.service import TariffGuideRestrictionService
from solarrebate.plan_recall.service import TariffGuideRecallService
from solarrebate.bucket_health.service import TariffGuideTelemetryService
from solarrebate.traffic_splitter.service import TariffGuideRankerService
from solarrebate.experiment_audit.service import TariffGuideAuditService, TariffGuideStaleReceiptError


class TestTariffGuideAudit(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "solarrebate.sqlite3"
        self.store = SolarGridLedger(self.db_path)
        load_slr_baseline_seed(self.store.connection)
        self.lex = TariffGuideLexiconService(self.store.connection)
        self.cat = TariffGuideCatalogService(self.store.connection)
        self.rest = TariffGuideRestrictionService(self.store.connection)
        self.recall = TariffGuideRecallService()
        self.tel = TariffGuideTelemetryService(self.store.connection)
        self.ranker = TariffGuideRankerService(self.store.connection)
        self.svc = TariffGuideAuditService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _issue_sample(self, export_path: Path | None = None):
        items = self.cat.list_slr_items()
        parsed = self.lex.parse_slr_request("屋顶卖电核对 余电", "2026-12-02T10:00:00Z")
        vis = self.rest.evaluate_slr_items(items, "2026-12-02T10:00:00Z", None)
        rec = self.recall.retrieve_slr_candidates(parsed, items, vis, "鲁南农网")
        bundle = self.tel.resolve_slr_bundle(items, "2026-12-02T10:00:00Z")
        plan = self.ranker.rank_slr_candidates(rec, items, bundle, 5, "subj-audit", "layer_a", "2026-12-02T10:00:00Z")
        return self.svc.issue_slr_receipt(
            parsed, vis, plan, self.cat.current_slr_cat_gen(), bundle.slr_tel_gen, "2026-12-02T10:00:00Z", export_path
        )

    def test_atomic_receipt_export_and_reload(self) -> None:
        """TRAP-26: 原子 JSON 导出回执且重建数据库连接后可完整回读。"""
        out_file = Path(self._tmp.name) / "receipt_export.json"
        slip = self._issue_sample(export_path=out_file)
        self.assertTrue(out_file.is_file())
        exported = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(exported["receipt_id"], slip.slr_receipt_id)
        reopened = SolarGridLedger(self.db_path)
        try:
            reloaded = TariffGuideAuditService(reopened.connection).load_slr_receipt(slip.slr_receipt_id)
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded.slr_edition_digest, slip.slr_edition_digest)
        finally:
            reopened.close()

    def test_stale_receipt_rejected_after_mutation(self) -> None:
        """TRAP-35: 上游词典变更推进世代后，沿用旧回执提交反馈立即触发陈旧异常。"""
        slip = self._issue_sample()
        self.lex.upsert_slr_rule(
            {
                "rule_id": "L-MUT-01",
                "source": "变更验证词",
                "canonical": "新版标准词",
                "priority": 12,
                "equiv_group": "grp-mut",
                "eff_start": "2026-01-01T00:00:00Z",
                "eff_end": "2027-01-01T00:00:00Z",
            },
            "2026-12-02T10:30:00Z",
        )
        chk = self.svc.verify_slr_receipt(slip.slr_receipt_id)
        self.assertFalse(chk.slr_valid)
        self.assertIn("lexicon", chk.slr_mismatched)
        with self.assertRaises(TariffGuideStaleReceiptError):
            self.svc.submit_slr_feedback(slip.slr_receipt_id, "stale-note", "2026-12-02T10:35:00Z")

    def test_edition_vector_propagation(self) -> None:
        """TRAP-53: 限制项更新推进 restriction 世代并反映在四维版本向量中。"""
        ed0 = self.svc.read_slr_editions()
        self.rest.set_slr_restriction(
            {
                "item_id": "SLR-1201",
                "reason": "SLR_PROP_TEST",
                "win_start": "2026-05-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:20:00Z",
        )
        ed1 = self.svc.read_slr_editions()
        self.assertEqual(ed1.slr_res_g, ed0.slr_res_g + 1)

    def test_feedback_accepted_on_live_receipt(self) -> None:
        slip = self._issue_sample()
        res = self.svc.submit_slr_feedback(slip.slr_receipt_id, "confirm_ok", "2026-12-02T10:05:00Z")
        self.assertTrue(res["accepted"])
        self.assertEqual(res["feedback_count"], 1)

    def test_missing_receipt_returns_not_found(self) -> None:
        chk = self.svc.verify_slr_receipt("SPL-MISSING-000")
        self.assertFalse(chk.slr_valid)
        self.assertEqual(chk.slr_block_reason, "SLR_RECEIPT_NOT_FOUND")

    def test_receipt_digest_deterministic(self) -> None:
        s1 = self._issue_sample()
        s2 = self._issue_sample()
        self.assertEqual(s1.slr_edition_digest, s2.slr_edition_digest)
        self.assertEqual(s1.slr_receipt_id, s2.slr_receipt_id)

    def test_suspension_window_invalidates_receipt(self) -> None:
        """TRAP-58: 停办规则窗口生效后，引用该方案的旧回执在核验入口被拒（世代未漂移）。"""
        self.rest.set_slr_restriction(
            {
                "item_id": "SLR-1201",
                "reason": "SUBSIDY_PROGRAM_DISCONTINUED",
                "win_start": "2026-12-03T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T08:00:00Z",
        )
        slip = self._issue_sample()
        self.assertIn("SLR-1201", slip.slr_item_ids)

        early = self.svc.verify_slr_receipt(slip.slr_receipt_id, slr_at="2026-12-02T23:00:00Z")
        self.assertTrue(early.slr_valid)

        chk = self.svc.verify_slr_receipt(slip.slr_receipt_id, slr_at="2026-12-04T00:00:00Z")
        self.assertFalse(chk.slr_valid)
        self.assertEqual(chk.slr_block_reason, "SLR_RECEIPT_PLAN_SUSPENDED")
        self.assertIn("SLR-1201", chk.slr_suspended)
        self.assertEqual(chk.slr_mismatched, ())
        self.assertEqual(chk.slr_bound_ed, chk.slr_live_ed)

        with self.assertRaises(TariffGuideStaleReceiptError):
            self.svc.submit_slr_feedback(slip.slr_receipt_id, "late-confirm", "2026-12-04T00:30:00Z")


if __name__ == "__main__":
    unittest.main()
