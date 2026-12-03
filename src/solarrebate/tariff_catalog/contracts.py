from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TariffGuideCatalogItem:
    plan_id: str
    rebate_title: str
    grid_county: str
    rebate_code: str
    slr_tags: Tuple[str, ...]
    settle_error_rate: float
    slr_base_score: float
    rebate_exp_pos: int
    rebate_is_new: bool
    slr_win_start: str
    slr_win_end: str
    slr_meta: Dict[str, Any] = field(default_factory=dict)

    def serialize_slr_item(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "title": self.rebate_title,
            "grid_county": self.grid_county,
            "spec_code": self.rebate_code,
            "tags": list(self.slr_tags),
            "settle_error_rate": self.settle_error_rate,
            "slr_base_score": self.slr_base_score,
            "exposure_pos": self.rebate_exp_pos,
            "is_new": self.rebate_is_new,
            "window_start": self.slr_win_start,
            "window_end": self.slr_win_end,
            "extra_meta": dict(self.slr_meta),
        }


@dataclass(frozen=True)
class TariffGuideRejectedRow:
    slr_row_idx: int
    slr_cand_id: str
    slr_block_reason: str
    slr_detail: str

    def serialize_slr_rejected(self) -> Dict[str, Any]:
        return {
            "row_index": self.slr_row_idx,
            "candidate_id": self.slr_cand_id,
            "reason_code": self.slr_block_reason,
            "detail": self.slr_detail,
        }


@dataclass(frozen=True)
class TariffGuideStageSummary:
    slr_batch_id: str
    slr_accepted_n: int
    slr_rejected_rows: Tuple[TariffGuideRejectedRow, ...]

    def serialize_slr_stage(self) -> Dict[str, Any]:
        return {
            "batch_id": self.slr_batch_id,
            "accepted_count": self.slr_accepted_n,
            "rejected": [r.serialize_slr_rejected() for r in self.slr_rejected_rows],
        }


@dataclass(frozen=True)
class TariffGuideEditionRecord:
    slr_generation: int
    slr_item_n: int
    slr_source_action: str
    slr_pub_at: str

    def serialize_slr_edition(self) -> Dict[str, Any]:
        return {
            "generation": self.slr_generation,
            "item_count": self.slr_item_n,
            "source_action": self.slr_source_action,
            "published_at": self.slr_pub_at,
        }
