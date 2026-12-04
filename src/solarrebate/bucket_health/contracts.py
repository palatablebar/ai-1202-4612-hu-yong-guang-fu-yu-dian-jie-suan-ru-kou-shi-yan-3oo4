from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass(frozen=True)
class TariffGuideTelemetryPoint:
    plan_id: str
    slr_obs_val: float
    slr_obs_unit: str
    slr_schema_ver: str
    slr_sampled_at: str
    slr_arrived_at: str
    slr_exp_arm: str = ""
    slr_arm_impr: int = 0
    slr_arm_fail: int = 0

    def serialize_slr_point(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "raw_value": self.slr_obs_val,
            "unit": self.slr_obs_unit,
            "schema_ver": self.slr_schema_ver,
            "sampled_at": self.slr_sampled_at,
            "ingested_at": self.slr_arrived_at,
            "arm": self.slr_exp_arm,
            "exposures": self.slr_arm_impr,
            "failures": self.slr_arm_fail,
        }


@dataclass(frozen=True)
class TariffGuideResolvedSignal:
    plan_id: str
    slr_canon_val: float
    slr_obs_unit: str
    slr_zscore: float
    slr_src_kind: str
    slr_schema_ver: str
    slr_fb_reason: str = ""
    slr_decay: float = 1.0
    slr_exposures: int = 0

    def serialize_slr_signal(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "canonical_value": round(self.slr_canon_val, 6),
            "unit": self.slr_obs_unit,
            "z_score": round(self.slr_zscore, 6),
            "source_kind": self.slr_src_kind,
            "schema_ver": self.slr_schema_ver,
            "fallback_reason": self.slr_fb_reason,
            "decay_factor": round(self.slr_decay, 6),
            "exposures": self.slr_exposures,
        }


@dataclass(frozen=True)
class TariffGuideGuardrailSummary:
    slr_ctrl_n: int = 0
    slr_trt_n: int = 0
    slr_trt_fail: int = 0
    slr_chi2: float = 0.0
    slr_fail_rate: float = 0.0
    slr_breached: bool = False
    slr_breach_msg: str = ""

    def serialize_slr_guardrail(self) -> Dict[str, Any]:
        return {
            "control_exposures": self.slr_ctrl_n,
            "treatment_exposures": self.slr_trt_n,
            "treatment_failures": self.slr_trt_fail,
            "srm_chi2": round(self.slr_chi2, 6),
            "failure_rate": round(self.slr_fail_rate, 6),
            "breached": self.slr_breached,
            "breach_reason": self.slr_breach_msg,
        }


@dataclass(frozen=True)
class TariffGuideSignalBundle:
    slr_tel_gen: int
    slr_active_schema: str
    slr_signals: Dict[str, TariffGuideResolvedSignal] = field(default_factory=dict)
    slr_guardrail: TariffGuideGuardrailSummary = field(default_factory=TariffGuideGuardrailSummary)

    def serialize_slr_bundle(self) -> Dict[str, Any]:
        return {
            "telemetry_generation": self.slr_tel_gen,
            "active_schema": self.slr_active_schema,
            "signals": {k: v.serialize_slr_signal() for k, v in sorted(self.slr_signals.items())},
            "guardrail": self.slr_guardrail.serialize_slr_guardrail(),
        }
