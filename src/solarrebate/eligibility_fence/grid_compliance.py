from typing import Dict, List, Optional, Sequence, Tuple

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.eligibility_fence.contracts import (
    TariffGuideAccessGrant,
    TariffGuideGateDecision,
    TariffGuideRestrictionRule,
)


def slr_in_half_open(slr_at: str, slr_start: str, slr_end: str) -> bool:
    return slr_start <= slr_at < slr_end


def slr_verify_user_acl(
    tariff_plan: TariffGuideCatalogItem,
    slr_grant: Optional[TariffGuideAccessGrant],
    slr_at: str,
) -> Optional[str]:
    if slr_grant is not None and slr_grant.slr_revoked:
        return "SLR_OPERATOR_SUSPENDED"
    return None


def slr_evaluate_visibility(
    tariff_plans: Sequence[TariffGuideCatalogItem],
    slr_rules: Sequence[TariffGuideRestrictionRule],
    slr_at: str,
    slr_grant: Optional[TariffGuideAccessGrant] = None,
) -> Tuple[List[str], List[TariffGuideGateDecision], bool, str]:
    slr_by_id: Dict[str, List[TariffGuideRestrictionRule]] = {}
    for slr_rule in slr_rules:
        slr_by_id.setdefault(slr_rule.plan_id, []).append(slr_rule)

    slr_vis: List[str] = []
    slr_blk: List[TariffGuideGateDecision] = []

    for tariff_plan in sorted(tariff_plans, key=lambda x: x.plan_id):
        slr_irules = sorted(slr_by_id.get(tariff_plan.plan_id, []), key=lambda r: (r.slr_win_start, r.slr_block_reason))
        slr_hit_reason: Optional[str] = None
        for slr_rule in slr_irules:
            if slr_rule.slr_is_blocked and slr_in_half_open(slr_at, slr_rule.slr_win_start, slr_rule.slr_win_end):
                slr_hit_reason = slr_rule.slr_block_reason
                break
        if slr_hit_reason is not None:
            slr_blk.append(TariffGuideGateDecision(tariff_plan.plan_id, False, slr_hit_reason))
            continue

        if not slr_in_half_open(slr_at, tariff_plan.slr_win_start, tariff_plan.slr_win_end):
            slr_blk.append(TariffGuideGateDecision(tariff_plan.plan_id, False, "SLR_OUTSIDE_EFFECTIVE_WINDOW"))
            continue

        slr_acl_err = slr_verify_user_acl(tariff_plan, slr_grant, slr_at)
        if slr_acl_err is not None:
            slr_blk.append(TariffGuideGateDecision(tariff_plan.plan_id, False, slr_acl_err))
            continue

        slr_vis.append(tariff_plan.plan_id)

    if not tariff_plans:
        return [], slr_blk, False, "SLR_CORPUS_EMPTY"
    if not slr_vis:
        slr_top = slr_blk[0].slr_block_reason if slr_blk else "SLR_ALL_MASKED"
        return [], slr_blk, True, slr_top
    return slr_vis, slr_blk, False, ""
