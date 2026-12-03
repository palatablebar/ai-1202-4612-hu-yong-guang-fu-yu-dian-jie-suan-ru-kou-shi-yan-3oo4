import sqlite3
from typing import Any, Dict, List, Sequence

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.bucket_health.contracts import TariffGuideSignalBundle, TariffGuideTelemetryPoint
from solarrebate.bucket_health.chi_monitor import (
    slr_compute_srm_guardrail,
    slr_convert_to_canonical_unit,
    slr_resolve_point_in_time_signals,
)


class TariffGuideTelemetryService:
    def __init__(self, slr_conn: sqlite3.Connection) -> None:
        self._slr_conn = slr_conn

    def current_slr_tel_gen(self) -> int:
        slr_row = self._slr_conn.execute(
            "SELECT slr_generation FROM slr_edition_ledger WHERE slr_domain_slot = ?",
            ("telemetry",),
        ).fetchone()
        return int(slr_row[0]) if slr_row else 1

    def active_slr_schema(self) -> str:
        slr_row = self._slr_conn.execute(
            "SELECT slr_state_json FROM slr_runtime_state WHERE slr_state_key = ?",
            ("slr_telemetry_schema",),
        ).fetchone()
        return str(slr_row[0]) if slr_row else "v2"

    def list_slr_points(self) -> List[TariffGuideTelemetryPoint]:
        slr_rows = self._slr_conn.execute(
            "SELECT plan_id, slr_obs_val, slr_obs_unit, slr_schema_ver, slr_sampled_at, slr_arrived_at, slr_exp_arm, slr_arm_impr, slr_arm_fail "
            "FROM slr_telemetry_feed ORDER BY slr_sampled_at ASC, slr_arrived_at ASC"
        ).fetchall()
        return [
            TariffGuideTelemetryPoint(
                plan_id=r[0],
                slr_obs_val=float(r[1]),
                slr_obs_unit=r[2],
                slr_schema_ver=r[3],
                slr_sampled_at=r[4],
                slr_arrived_at=r[5],
                slr_exp_arm=r[6],
                slr_arm_impr=int(r[7]),
                slr_arm_fail=int(r[8]),
            )
            for r in slr_rows
        ]

    def ingest_slr_point(self, slr_payload: Dict[str, Any], slr_at: str) -> Dict[str, Any]:
        slr_tid = str(slr_payload.get("plan_id", slr_payload.get("item_id", ""))).strip()
        slr_u = str(slr_payload.get("unit", "ratio")).strip()
        slr_sv = str(slr_payload.get("schema_ver", "v2")).strip()
        slr_sa = str(slr_payload.get("sampled_at", slr_at)).strip()
        slr_ia = str(slr_payload.get("ingested_at", slr_at)).strip()
        slr_rv = float(slr_payload.get("value", slr_payload.get("raw_value", 0.0)))
        slr_cv, slr_cu = slr_convert_to_canonical_unit(slr_rv, slr_u)
        slr_arm = str(slr_payload.get("arm", "")).strip()
        slr_exp = int(slr_payload.get("exposures", 0))
        slr_fl = int(slr_payload.get("failures", 0))
        if not slr_tid:
            raise ValueError("SLR_MISSING_TELEMETRY_ID")
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT INTO slr_telemetry_feed "
                "(plan_id, slr_obs_val, slr_obs_unit, slr_schema_ver, slr_sampled_at, slr_arrived_at, slr_exp_arm, slr_arm_impr, slr_arm_fail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (slr_tid, slr_rv, slr_u, slr_sv, slr_sa, slr_ia, slr_arm, slr_exp, slr_fl),
            )
            self._slr_conn.execute(
                "INSERT INTO slr_runtime_state (slr_state_key, slr_state_json, slr_updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(slr_state_key) DO UPDATE SET slr_state_json=excluded.slr_state_json, slr_updated_at=excluded.slr_updated_at",
                ("slr_telemetry_schema", slr_sv, slr_at),
            )
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = slr_generation + 1, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_at, "telemetry"),
            )
        return {
            "plan_id": slr_tid,
            "canonical_value": slr_cv,
            "canonical_unit": slr_cu,
            "schema_ver": slr_sv,
            "telemetry_generation": self.current_slr_tel_gen(),
        }

    def resolve_slr_bundle(self, tariff_plans: Sequence[TariffGuideCatalogItem], slr_at: str) -> TariffGuideSignalBundle:
        slr_readings = self.list_slr_points()
        slr_res = slr_resolve_point_in_time_signals(tariff_plans, slr_readings, slr_at)
        slr_grd = slr_compute_srm_guardrail(slr_readings, slr_at)
        return TariffGuideSignalBundle(
            slr_tel_gen=self.current_slr_tel_gen(),
            slr_active_schema=self.active_slr_schema(),
            slr_signals=slr_res,
            slr_guardrail=slr_grd,
        )
