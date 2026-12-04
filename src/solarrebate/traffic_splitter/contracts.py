from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TariffGuideRankedEntry:
    plan_id: str
    rebate_title: str
    grid_county: str
    slr_score: float
    slr_prob: float
    slr_sig_val: float
    slr_sig_src: str
    slr_fb_reason: str
    slr_dec_reason: str
    slr_ood: bool = False
    slr_exp_arm: str = ""
    slr_cold_start: bool = False
    slr_quote: str = ""
    slr_qstart: int = -1
    slr_qend: int = -1
    slr_members: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_slr_entry(self) -> Dict[str, Any]:
        slr_out: Dict[str, Any] = {
            "plan_id": self.plan_id,
            "title": self.rebate_title,
            "grid_county": self.grid_county,
            "final_score": round(self.slr_score, 6),
            "calibrated_prob": round(self.slr_prob, 6),
            "signal": {
                "value": round(self.slr_sig_val, 6),
                "unit": "ratio",
                "source": self.slr_sig_src,
                "fallback_reason": self.slr_fb_reason,
            },
            "decision_reason": self.slr_dec_reason,
            "ood_rejected": self.slr_ood,
            "cold_start": self.slr_cold_start,
        }
        if self.slr_exp_arm:
            slr_out["assigned_arm"] = self.slr_exp_arm
        if self.slr_quote:
            slr_out["citation"] = {
                "quote": self.slr_quote,
                "start": self.slr_qstart,
                "end": self.slr_qend,
            }
        if self.slr_members:
            slr_out["cluster_members"] = list(self.slr_members)
        return slr_out


@dataclass(frozen=True)
class TariffGuideRankingPlan:
    slr_outcome_code: str
    slr_entries: Tuple[TariffGuideRankedEntry, ...] = field(default_factory=tuple)
    slr_quotas: Dict[str, int] = field(default_factory=dict)
    slr_exp_arm: str = ""
    slr_tripped: bool = False
    slr_trip_msg: str = ""
    slr_answer: str = ""

    def serialize_slr_plan(self) -> Dict[str, Any]:
        return {
            "outcome_code": self.slr_outcome_code,
            "settlement_guides": [e.serialize_slr_entry() for e in self.slr_entries],
            "quota_allocation": dict(self.slr_quotas),
            "experiment_arm": self.slr_exp_arm,
            "breaker_tripped": self.slr_tripped,
            "breaker_reason": self.slr_trip_msg,
            "grounded_answer": self.slr_answer,
        }
