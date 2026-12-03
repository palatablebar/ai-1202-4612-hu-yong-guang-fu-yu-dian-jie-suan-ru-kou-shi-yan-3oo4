from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TariffGuideRestrictionRule:
    plan_id: str
    slr_block_reason: str
    slr_win_start: str
    slr_win_end: str
    slr_is_blocked: bool

    def serialize_slr_restriction(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "reason_code": self.slr_block_reason,
            "win_start": self.slr_win_start,
            "win_end": self.slr_win_end,
            "suspended": self.slr_is_blocked,
        }


@dataclass(frozen=True)
class TariffGuideAccessGrant:
    slr_user_id: str
    slr_tenant: str
    slr_role: str
    slr_win_start: str
    slr_win_end: str
    slr_revoked: bool

    def serialize_slr_grant(self) -> Dict[str, Any]:
        return {
            "user_id": self.slr_user_id,
            "tenant": self.slr_tenant,
            "role": self.slr_role,
            "win_start": self.slr_win_start,
            "win_end": self.slr_win_end,
            "revoked": self.slr_revoked,
        }


@dataclass(frozen=True)
class TariffGuideGateDecision:
    plan_id: str
    slr_allowed: bool
    slr_block_reason: str

    def serialize_slr_decision(self) -> Dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "allowed": self.slr_allowed,
            "reason_code": self.slr_block_reason,
        }


@dataclass(frozen=True)
class TariffGuideVisibilitySnapshot:
    slr_rest_gen: int
    slr_visible_ids: Tuple[str, ...] = field(default_factory=tuple)
    slr_blocked: Tuple[TariffGuideGateDecision, ...] = field(default_factory=tuple)
    slr_all_masked: bool = False
    slr_mask_reason: str = ""

    def serialize_slr_visibility(self) -> Dict[str, Any]:
        return {
            "restriction_generation": self.slr_rest_gen,
            "visible_ids": list(self.slr_visible_ids),
            "blocked": [b.serialize_slr_decision() for b in self.slr_blocked],
            "all_masked": self.slr_all_masked,
            "mask_reason": self.slr_mask_reason,
        }
