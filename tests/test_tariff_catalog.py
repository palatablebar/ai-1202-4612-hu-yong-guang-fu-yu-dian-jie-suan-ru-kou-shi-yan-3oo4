"""M2 结算方案目录增量单元测试（覆盖 TRAP-05 / TRAP-23）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from solarrebate.db_store import SolarGridLedger
from solarrebate.seed_loader import load_slr_baseline_seed
from solarrebate.tariff_catalog.service import TariffGuideCatalogConflictError, TariffGuideCatalogService


class TestTariffGuideCatalog(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = SolarGridLedger(Path(self._tmp.name) / "solarrebate.sqlite3")
        load_slr_baseline_seed(self.store.connection)
        self.svc = TariffGuideCatalogService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_stage_isolates_dirty_rows(self) -> None:
        """TRAP-05: 暂存批次自动隔离缺编号或非法坏行，同时保留合法行且不改在线目录。"""
        before_ids = {it.plan_id for it in self.svc.list_slr_items()}
        rows = [{'item_id': 'SLR-1206', 'title': '户用分布式光伏余电上网结算 语音播报账单页', 'zone': '鲁南农网', 'code': 'PV-VOICE-CTRL', 'tags': ['户用分布式光伏余电上网结算', '语音', '对照组', '余电'], 'base_metric': 0.007, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'arm': 'control', 'layer': 'rebate_flow', 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}, {'item_id': 'SLR-BAD', 'title': '缺费率坏方案', 'zone': '', 'code': '', 'tags': [], 'base_metric': -0.2, 'base_score': 0.1}]
        summary = self.svc.stage_slr_batch("batch-dirty-01", rows, "2026-12-02T11:00:00Z")
        self.assertEqual(summary.slr_accepted_n, 1)
        self.assertEqual(len(summary.slr_rejected_rows), 1)
        after_ids = {it.plan_id for it in self.svc.list_slr_items()}
        self.assertEqual(before_ids, after_ids)

    def test_optimistic_lock_and_monotonic_restore(self) -> None:
        """TRAP-23: 发布与回滚强制校验预期世代，回滚后目录世代继续单调递增。"""
        valid_rows = [{'item_id': 'SLR-1206', 'title': '户用分布式光伏余电上网结算 语音播报账单页', 'zone': '鲁南农网', 'code': 'PV-VOICE-CTRL', 'tags': ['户用分布式光伏余电上网结算', '语音', '对照组', '余电'], 'base_metric': 0.007, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'arm': 'control', 'layer': 'rebate_flow', 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self.svc.stage_slr_batch("batch-v2", valid_rows, "2026-12-02T11:00:00Z")
        with self.assertRaises(TariffGuideCatalogConflictError):
            self.svc.publish_slr_batch("batch-v2", expected_gen := 99, "2026-12-02T11:01:00Z")
        pub = self.svc.publish_slr_batch("batch-v2", 1, "2026-12-02T11:02:00Z")
        self.assertEqual(pub.slr_generation, 2)
        with self.assertRaises(TariffGuideCatalogConflictError):
            self.svc.restore_slr_generation(1, 1, "2026-12-02T11:03:00Z")
        rest = self.svc.restore_slr_generation(1, 2, "2026-12-02T11:04:00Z")
        self.assertEqual(rest.slr_generation, 3)
        self.assertEqual(self.svc.current_slr_cat_gen(), 3)

    def test_publish_updates_active_catalog_and_snapshot(self) -> None:
        valid_rows = [{'item_id': 'SLR-1206', 'title': '户用分布式光伏余电上网结算 语音播报账单页', 'zone': '鲁南农网', 'code': 'PV-VOICE-CTRL', 'tags': ['户用分布式光伏余电上网结算', '语音', '对照组', '余电'], 'base_metric': 0.007, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'arm': 'control', 'layer': 'rebate_flow', 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        new_id = valid_rows[0]["item_id"]
        self.svc.stage_slr_batch("batch-live", valid_rows, "2026-12-02T11:00:00Z")
        ed = self.svc.publish_slr_batch("batch-live", 1, "2026-12-02T11:05:00Z")
        self.assertEqual(ed.slr_generation, 2)
        ids = {it.plan_id for it in self.svc.list_slr_items()}
        self.assertIn(new_id, ids)

    def test_publish_empty_batch_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.publish_slr_batch("non-existent-batch", 1, "2026-12-02T11:05:00Z")

    def test_restore_missing_generation_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.restore_slr_generation(999, 1, "2026-12-02T11:05:00Z")

    def test_stage_empty_batch_id_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.stage_slr_batch("   ", [], "2026-12-02T11:05:00Z")


if __name__ == "__main__":
    unittest.main()
