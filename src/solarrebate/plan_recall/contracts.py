from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TariffGuideRecallHit:
    plan_id: str
    slr_bm25: float
    slr_sec_raw: float
    slr_rrf: float
    slr_ips: float
    slr_matched: Tuple[str, ...]
    slr_ch_note: str
    slr_tier: int = 0

    def serialize_slr_hit(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "bm25_raw": round(self.slr_bm25, 6),
            "secondary_raw": round(self.slr_sec_raw, 6),
            "rrf_score": round(self.slr_rrf, 6),
            "ips_weight": round(self.slr_ips, 6),
            "matched_terms": list(self.slr_matched),
            "channel_note": self.slr_ch_note,
            "relaxation_tier": self.slr_tier,
        }


@dataclass(frozen=True)
class TariffGuideRecallResult:
    slr_status: str
    slr_tier_used: int
    slr_trace: Tuple[str, ...] = field(default_factory=tuple)
    slr_hits: Tuple[TariffGuideRecallHit, ...] = field(default_factory=tuple)

    def serialize_slr_recall(self) -> Dict[str, Any]:
        return {
            "status_code": self.slr_status,
            "relaxation_tier": self.slr_tier_used,
            "relaxation_trace": list(self.slr_trace),
            "hits": [h.serialize_slr_hit() for h in self.slr_hits],
        }
