"""端到端集成测试：覆盖 HTTP API、CLI 子命令、乐观锁、回滚、陈旧回执 409 与重启持久化。"""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, Dict, Tuple

from solarrebate.cli import run_slr_cli
from solarrebate.db_store import SolarGridLedger
from solarrebate.http_app import create_slr_http_server
from solarrebate.pipeline import RebateRouterPipeline
from solarrebate.seed_loader import load_slr_baseline_seed


class TestTariffGuideEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "solarrebate_e2e.sqlite3"
        self.store = SolarGridLedger(self.db_path)
        load_slr_baseline_seed(self.store.connection)
        self.pipe = RebateRouterPipeline(self.store)
        self.server = create_slr_http_server("127.0.0.1", 0, self.pipe)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)
        self.store.close()
        self._tmp.cleanup()

    def _http(self, method: str, path: str, body: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return int(resp.status), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return int(err.code), json.loads(err.read().decode("utf-8"))

    def test_http_healthz_routes_and_query(self) -> None:
        st, hz = self._http("GET", "/healthz")
        self.assertEqual(st, 200)
        self.assertEqual(hz["status"], "ok")
        self.assertEqual(hz["journal_mode"], "wal")

        st, rt = self._http("GET", "/routes")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(rt["routes"]), 10)

        st, qr = self._http(
            "POST",
            "/api/v1/rebates",
            {'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'},
        )
        self.assertEqual(st, 200)
        self.assertGreaterEqual(len(qr["settlement_guides"]), 1)
        self.assertTrue(bool(qr["receipt"]["receipt_id"]))

    def test_http_stage_publish_restore_and_conflict(self) -> None:
        rows = [{'item_id': 'SLR-1206', 'title': '户用分布式光伏余电上网结算 语音播报账单页', 'zone': '鲁南农网', 'code': 'PV-VOICE-CTRL', 'tags': ['户用分布式光伏余电上网结算', '语音', '对照组', '余电'], 'base_metric': 0.007, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'arm': 'control', 'layer': 'rebate_flow', 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}, {'item_id': 'SLR-BAD', 'title': '缺费率坏方案', 'zone': '', 'code': '', 'tags': [], 'base_metric': -0.2, 'base_score': 0.1}]
        st, stg = self._http("POST", "/api/v1/catalog/stage", {"batch_id": "e2e-b1", "rows": rows, "at": "2026-12-02T11:00:00Z"})
        self.assertEqual(st, 200)
        self.assertEqual(stg["accepted_count"], 1)
        self.assertEqual(len(stg["rejected"]), 1)

        st_bad, _ = self._http("POST", "/api/v1/catalog/publish", {"batch_id": "e2e-b1", "expected_generation": 9, "at": "2026-12-02T11:01:00Z"})
        self.assertEqual(st_bad, 409)

        st_ok, pub = self._http("POST", "/api/v1/catalog/publish", {"batch_id": "e2e-b1", "expected_generation": 1, "at": "2026-12-02T11:02:00Z"})
        self.assertEqual(st_ok, 200)
        self.assertEqual(pub["generation"], 2)

        st_res, rest = self._http("POST", "/api/v1/catalog/restore", {"target_generation": 1, "expected_generation": 2, "at": "2026-12-02T11:03:00Z"})
        self.assertEqual(st_res, 200)
        self.assertEqual(rest["generation"], 3)

    def test_http_stale_receipt_returns_409_and_reload_persists(self) -> None:
        st, qr = self._http("POST", "/api/v1/rebates", {'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'})
        self.assertEqual(st, 200)
        rid = qr["receipt"]["receipt_id"]

        st_v1, v1 = self._http("GET", f"/api/v1/receipts/{rid}")
        self.assertEqual(st_v1, 200)
        self.assertTrue(v1["valid"])

        self._http(
            "POST",
            "/api/v1/lexicon",
            {
                "rule_id": "L-E2E-01",
                "source": "联调别名",
                "canonical": "联调规范词",
                "priority": 15,
                "equiv_group": "e2e-grp",
                "at": "2026-12-02T11:10:00Z",
            },
        )
        st_fb, fb = self._http("POST", f"/api/v1/receipts/{rid}/feedback", {"note": "stale", "at": "2026-12-02T11:11:00Z"})
        self.assertEqual(st_fb, 409)
        self.assertFalse(fb["check"]["valid"])

    def test_http_restriction_survives_restore(self) -> None:
        rows = [{'item_id': 'SLR-1206', 'title': '户用分布式光伏余电上网结算 语音播报账单页', 'zone': '鲁南农网', 'code': 'PV-VOICE-CTRL', 'tags': ['户用分布式光伏余电上网结算', '语音', '对照组', '余电'], 'base_metric': 0.007, 'base_score': 0.9, 'exposure_pos': 2, 'is_new': True, 'arm': 'control', 'layer': 'rebate_flow', 'window_start': '2026-01-01T00:00:00Z', 'window_end': '2027-06-01T00:00:00Z'}]
        self._http("POST", "/api/v1/catalog/stage", {"batch_id": "e2e-b2", "rows": rows, "at": "2026-12-02T11:00:00Z"})
        self._http("POST", "/api/v1/catalog/publish", {"batch_id": "e2e-b2", "expected_generation": 1, "at": "2026-12-02T11:01:00Z"})
        self._http(
            "POST",
            "/api/v1/restrictions",
            {
                "item_id": "SLR-1201",
                "reason": "SLR_E2E_HOLD",
                "win_start": "2026-01-01T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
                "at": "2026-12-02T11:02:00Z",
            },
        )
        self._http("POST", "/api/v1/catalog/restore", {"target_generation": 1, "expected_generation": 2, "at": "2026-12-02T11:03:00Z"})
        st, qr = self._http("POST", "/api/v1/rebates", {'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'})
        self.assertEqual(st, 200)
        returned_ids = {item["plan_id"] for item in qr["settlement_guides"]}
        self.assertNotIn("SLR-1201", returned_ids)

    def test_cli_status_query_and_dirty_demo(self) -> None:
        cli_db = str(Path(self._tmp.name) / "cli_demo.sqlite3")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = run_slr_cli(["--db", cli_db, "status"])
        self.assertEqual(rc, 0)
        st_data = json.loads(buf.getvalue())
        self.assertEqual(st_data["editions"]["catalog"], 1)

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = run_slr_cli(["--db", cli_db, "demo-dirty"])
        self.assertEqual(rc2, 0)
        dirty_out = json.loads(buf2.getvalue())
        self.assertGreaterEqual(len(dirty_out["stage_isolation"]["rejected"]), 1)

    def test_archetype_specific_flow(self) -> None:
        if "experiment" == "experiment":
            late_q = dict({'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'})
            late_q["at"] = "2026-12-02T20:00:00Z"
            st, qr = self._http("POST", "/api/v1/rebates", late_q)
            self.assertEqual(st, 200)
            self.assertTrue(qr["breaker_tripped"])
            self.assertEqual(qr["experiment_arm"], "control")
        elif "experiment" == "dialog_rag":
            revoked_q = dict({'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'})
            revoked_q["user_id"] = "guest-expired"
            st, qr = self._http("POST", "/api/v1/rebates", revoked_q)
            self.assertEqual(st, 200)
            self.assertEqual(len(qr["settlement_guides"]), 0)
            self.assertTrue(bool(qr["grounded_answer"]))
        else:
            st, ed = self._http("GET", "/api/v1/editions")
            self.assertEqual(st, 200)
            self.assertEqual(ed["editions"]["lexicon"], 1)

    def test_reopen_store_persists_editions_and_receipts(self) -> None:
        st, qr = self._http("POST", "/api/v1/rebates", {'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'})
        self.assertEqual(st, 200)
        rid = qr["receipt"]["receipt_id"]
        reopened = SolarGridLedger(self.db_path)
        try:
            pipe2 = RebateRouterPipeline(reopened)
            chk = pipe2.verify_slr_receipt(rid)
            self.assertTrue(chk["valid"])
        finally:
            reopened.close()

    def test_http_bad_request_and_not_found_handled(self) -> None:
        st404, _ = self._http("GET", "/api/v1/does-not-exist")
        self.assertEqual(st404, 404)
        st400, _ = self._http("POST", "/api/v1/catalog/stage", {"batch_id": "bad", "rows": "not-a-list"})
        self.assertEqual(st400, 400)

    def test_http_receipt_rejected_after_suspension_takes_effect(self) -> None:
        self._http(
            "POST",
            "/api/v1/restrictions",
            {
                "item_id": "SLR-1201",
                "reason": "SUBSIDY_PROGRAM_DISCONTINUED",
                "win_start": "2026-12-03T00:00:00Z",
                "win_end": "2027-01-01T00:00:00Z",
                "suspended": True,
                "at": "2026-12-02T08:00:00Z",
            },
        )
        st, qr = self._http("POST", "/api/v1/rebates", {'text': '屋顶卖电核对 余电', 'at': '2026-12-02T10:00:00Z', 'zone': '鲁南农网', 'subject_id': 'meter-7041'})
        self.assertEqual(st, 200)
        rid = qr["receipt"]["receipt_id"]
        self.assertIn("SLR-1201", qr["receipt"]["item_ids"])

        st_ok, v_ok = self._http("GET", f"/api/v1/receipts/{rid}?at=2026-12-02T23:00:00Z")
        self.assertEqual(st_ok, 200)
        self.assertTrue(v_ok["valid"])

        st_bad, v_bad = self._http("GET", f"/api/v1/receipts/{rid}?at=2026-12-04T00:00:00Z")
        self.assertEqual(st_bad, 409)
        self.assertFalse(v_bad["valid"])
        self.assertEqual(v_bad["reason_code"], "SLR_RECEIPT_PLAN_SUSPENDED")
        self.assertIn("SLR-1201", v_bad["suspended_plan_ids"])

        st_fb, fb = self._http("POST", f"/api/v1/receipts/{rid}/feedback", {"note": "late", "at": "2026-12-04T00:30:00Z"})
        self.assertEqual(st_fb, 409)
        self.assertEqual(fb["check"]["reason_code"], "SLR_RECEIPT_PLAN_SUSPENDED")


if __name__ == "__main__":
    unittest.main()
