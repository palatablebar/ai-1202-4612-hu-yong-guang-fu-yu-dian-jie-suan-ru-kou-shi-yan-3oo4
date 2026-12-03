"""M3 并网资格与停办拦截单元测试（覆盖 TRAP-19 / TRAP-43）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from solarrebate.db_store import SolarGridLedger
from solarrebate.seed_loader import load_slr_baseline_seed
from solarrebate.tariff_catalog.service import TariffGuideCatalogService
from solarrebate.eligibility_fence.service import TariffGuideRestrictionService


class TestTariffGuideRestriction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = SolarGridLedger(Path(self._tmp.name) / "solarrebate.sqlite3")
        load_slr_baseline_seed(self.store.connection)
        self.cat = TariffGuideCatalogService(self.store.connection)
        self.svc = TariffGuideRestrictionService(self.store.connection)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def test_half_open_window_boundary(self) -> None:
        """TRAP-19: 左闭右开有效窗 [start, end) 在起点生效、终点精确释放。"""
        self.svc.set_slr_restriction(
            {
                "item_id": "SLR-1201",
                "reason": "SLR_WINDOW_TEST",
                "win_start": "2026-12-02T11:00:00Z",
                "win_end": "2026-12-02T12:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:50:00Z",
        )
        items = self.cat.list_slr_items()
        vis_start = self.svc.evaluate_slr_items(items, "2026-12-02T11:00:00Z", None)
        vis_end = self.svc.evaluate_slr_items(items, "2026-12-02T12:00:00Z", None)
        self.assertNotIn("SLR-1201", vis_start.slr_visible_ids)
        self.assertIn("SLR-1201", vis_end.slr_visible_ids)

    def test_restriction_survives_catalog_restore(self) -> None:
        """TRAP-43: 独立禁售约束不随目录回滚至旧世代而复活已禁售项。"""
        valid_rows = [{'item_id': 'SLR-1206', 'title': '户用分布式光伏余电上网结算 语音播报账单页', 'zone': '鲁南农网', 'code': 'PV-VOICE-CTRL', 'tags': ['户用分布式光伏余电上网结算', '语音', '对照组', '余电'], 'base_metric': 0.007, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'arm': 'control', 'layer': 'rebate_flow', 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self.cat.stage_slr_batch("b-r1", valid_rows, "2026-12-02T11:00:00Z")
        self.cat.publish_slr_batch("b-r1", 1, "2026-12-02T11:05:00Z")
        self.svc.set_slr_restriction(
            {
                "item_id": "SLR-1201",
                "reason": "SLR_PERSISTENT_HOLD",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T11:06:00Z",
        )
        self.cat.restore_slr_generation(1, 2, "2026-12-02T11:07:00Z")
        vis = self.svc.evaluate_slr_items(self.cat.list_slr_items(), "2026-12-02T11:08:00Z", None)
        self.assertNotIn("SLR-1201", vis.slr_visible_ids)
        self.assertNotIn("SLR-1204", vis.slr_visible_ids)

    def test_set_restriction_increments_generation(self) -> None:
        g0 = self.svc.current_slr_rest_gen()
        res = self.svc.set_slr_restriction(
            {
                "item_id": "SLR-1201",
                "reason": "SLR_TEMP_BLOCK",
                "win_start": "2026-02-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "suspended": True,
            },
            "2026-12-02T10:00:00Z",
        )
        self.assertEqual(res["restriction_generation"], g0 + 1)

    def test_release_restriction_restores_visibility(self) -> None:
        self.svc.set_slr_restriction(
            {
                "item_id": "SLR-1204",
                "reason": "SLR_RELEASED",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": False,
            },
            "2026-12-02T10:00:00Z",
        )
        vis = self.svc.evaluate_slr_items(self.cat.list_slr_items(), "2026-12-02T10:10:00Z", None)
        self.assertIn("SLR-1204", vis.slr_visible_ids)

    def test_grant_expiry_and_revocation(self) -> None:
        self.svc.upsert_slr_grant(
            {
                "user_id": "auditor-temp",
                "tenant": "default",
                "role": "reviewer",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2026-12-31T00:00:00Z",
                "revoked": True,
            },
            "2026-12-02T10:00:00Z",
        )
        grant = self.svc.get_slr_grant("auditor-temp")
        self.assertIsNotNone(grant)
        vis = self.svc.evaluate_slr_items(self.cat.list_slr_items(), "2026-12-02T10:05:00Z", "auditor-temp")
        self.assertTrue(vis.slr_all_masked)
        self.assertEqual(len(vis.slr_visible_ids), 0)

    def test_invalid_restriction_window_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.svc.set_slr_restriction(
                {
                    "item_id": "SLR-1201",
                    "win_start": "2026-12-10T00:00:00Z",
                    "win_end": "2026-12-01T00:00:00Z",
                },
                "2026-12-02T10:00:00Z",
            )


if __name__ == "__main__":
    unittest.main()
