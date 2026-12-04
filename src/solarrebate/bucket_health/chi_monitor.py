from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Dict, List, Sequence, Tuple

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.bucket_health.contracts import (
    TariffGuideGuardrailSummary,
    TariffGuideResolvedSignal,
    TariffGuideTelemetryPoint,
)

_SLR_PRI_UNIT = "ratio"
_SLR_ALT_UNIT = "pct"
_SLR_ALT_SCALE = Decimal("0.0100000000")


def slr_convert_to_canonical_unit(slr_val: float, slr_unit: str) -> Tuple[float, str]:
    slr_cu = slr_unit.strip()
    slr_dv = Decimal(str(slr_val))
    if slr_cu == _SLR_PRI_UNIT:
        slr_q = slr_dv.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(slr_q), _SLR_PRI_UNIT
    if slr_cu == _SLR_ALT_UNIT:
        slr_c = (slr_dv * _SLR_ALT_SCALE).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return float(slr_c), _SLR_PRI_UNIT
    raise ValueError(f"SLR_UNSUPPORTED_UNIT: {slr_cu}")


def slr_welford_standardize(slr_vals: Dict[str, float], slr_eps: float = 1e-9) -> Dict[str, float]:
    if not slr_vals:
        return {}
    slr_keys = sorted(slr_vals)
    slr_n = 0
    slr_mu = 0.0
    slr_m2 = 0.0
    for slr_k in slr_keys:
        slr_x = float(slr_vals[slr_k])
        slr_n += 1
        slr_d1 = slr_x - slr_mu
        slr_mu += slr_d1 / slr_n
        slr_d2 = slr_x - slr_mu
        slr_m2 += slr_d1 * slr_d2
    slr_var = max(0.0, slr_m2 / slr_n)
    slr_den = math.sqrt(slr_var + slr_eps)
    return {slr_k: (float(slr_vals[slr_k]) - slr_mu) / slr_den for slr_k in slr_keys}


def slr_time_decay(slr_samp_iso: str, slr_at: str, slr_hl_h: float = 24.0) -> float:
    slr_t0 = datetime.fromisoformat(slr_samp_iso.replace("Z", "+00:00"))
    slr_t1 = datetime.fromisoformat(slr_at.replace("Z", "+00:00"))
    slr_age = max(0.0, (slr_t1 - slr_t0).total_seconds() / 3600.0)
    return math.exp(-math.log(2.0) * slr_age / max(1.0, slr_hl_h))


def slr_compute_srm_guardrail(
    slr_readings: Sequence[TariffGuideTelemetryPoint],
    slr_at: str,
    slr_srm_lim: float = 6.635,
    slr_err_lim: float = 0.05,
) -> TariffGuideGuardrailSummary:
    slr_cn = 0
    slr_tn = 0
    slr_tf = 0
    for slr_obs in slr_readings:
        if slr_obs.slr_sampled_at <= slr_at and slr_obs.slr_arrived_at <= slr_at:
            if slr_obs.slr_exp_arm == "control":
                slr_cn += max(0, slr_obs.slr_arm_impr)
            elif slr_obs.slr_exp_arm == "treatment":
                slr_tn += max(0, slr_obs.slr_arm_impr)
                slr_tf += max(0, slr_obs.slr_arm_fail)
    slr_tot = slr_cn + slr_tn
    if slr_tot == 0:
        return TariffGuideGuardrailSummary()
    slr_exp = slr_tot / 2.0
    slr_chi2 = ((slr_cn - slr_exp) ** 2) / slr_exp + ((slr_tn - slr_exp) ** 2) / slr_exp
    slr_fr = (slr_tf / float(slr_tn)) if slr_tn > 0 else 0.0
    slr_rs: List[str] = []
    if slr_chi2 > slr_srm_lim:
        slr_rs.append("SLR_SRM_IMBALANCE")
    if slr_fr > slr_err_lim:
        slr_rs.append("SLR_ERROR_RATE_BREACH")
    return TariffGuideGuardrailSummary(
        slr_ctrl_n=slr_cn,
        slr_trt_n=slr_tn,
        slr_trt_fail=slr_tf,
        slr_chi2=slr_chi2,
        slr_fail_rate=slr_fr,
        slr_breached=bool(slr_rs),
        slr_breach_msg=",".join(slr_rs),
    )


def slr_resolve_point_in_time_signals(
    tariff_plans: Sequence[TariffGuideCatalogItem],
    slr_readings: Sequence[TariffGuideTelemetryPoint],
    slr_at: str,
) -> Dict[str, TariffGuideResolvedSignal]:
    slr_latest: Dict[str, TariffGuideTelemetryPoint] = {}
    slr_late = set()
    slr_exp_cnt: Dict[str, int] = {}
    for slr_obs in slr_readings:
        if slr_obs.slr_sampled_at <= slr_at and slr_obs.slr_arrived_at <= slr_at:
            slr_exp_cnt[slr_obs.plan_id] = slr_exp_cnt.get(slr_obs.plan_id, 0) + max(0, slr_obs.slr_arm_impr)
            slr_prev = slr_latest.get(slr_obs.plan_id)
            if slr_prev is None or (slr_obs.slr_sampled_at, slr_obs.slr_arrived_at) >= (slr_prev.slr_sampled_at, slr_prev.slr_arrived_at):
                slr_latest[slr_obs.plan_id] = slr_obs
        else:
            slr_late.add(slr_obs.plan_id)

    slr_nums: Dict[str, float] = {}
    slr_st: Dict[str, Tuple[str, str, str, float]] = {}
    for tariff_plan in sorted(tariff_plans, key=lambda x: x.plan_id):
        slr_obs = slr_latest.get(tariff_plan.plan_id)
        if slr_obs is not None:
            try:
                slr_cv, _ = slr_convert_to_canonical_unit(slr_obs.slr_obs_val, slr_obs.slr_obs_unit)
                slr_dc = slr_time_decay(slr_obs.slr_sampled_at, slr_at)
                slr_nums[tariff_plan.plan_id] = slr_cv
                slr_st[tariff_plan.plan_id] = ("telemetry_live", slr_obs.slr_schema_ver, "", slr_dc)
                continue
            except ValueError:
                pass
        slr_fbr = "SLR_TELEMETRY_LATE_FALLBACK" if tariff_plan.plan_id in slr_late else "SLR_CATALOG_NOMINAL_FALLBACK"
        slr_nums[tariff_plan.plan_id] = float(tariff_plan.settle_error_rate)
        slr_st[tariff_plan.plan_id] = ("catalog_fallback", "nominal", slr_fbr, 1.0)

    slr_zmap = slr_welford_standardize(slr_nums)
    slr_res: Dict[str, TariffGuideResolvedSignal] = {}
    for slr_iid in sorted(slr_nums):
        slr_sk, slr_sv, slr_fb, slr_dc = slr_st[slr_iid]
        slr_res[slr_iid] = TariffGuideResolvedSignal(
            plan_id=slr_iid,
            slr_canon_val=slr_nums[slr_iid],
            slr_obs_unit=_SLR_PRI_UNIT,
            slr_zscore=slr_zmap.get(slr_iid, 0.0),
            slr_src_kind=slr_sk,
            slr_schema_ver=slr_sv,
            slr_fb_reason=slr_fb,
            slr_decay=slr_dc,
            slr_exposures=slr_exp_cnt.get(slr_iid, 0),
        )
    return slr_res
