import hashlib
import math
from typing import Dict, List, Sequence, Tuple

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.plan_recall.contracts import TariffGuideRecallHit
from solarrebate.bucket_health.contracts import TariffGuideResolvedSignal
from solarrebate.traffic_splitter.contracts import TariffGuideRankedEntry


def slr_stable_softmax(slr_logits: Sequence[float], slr_temp: float = 1.0) -> List[float]:
    if not slr_logits:
        return []
    slr_t = max(1e-6, float(slr_temp))
    slr_sc = [float(x) / slr_t for x in slr_logits]
    slr_pk = max(slr_sc)
    slr_ex = [math.exp(x - slr_pk) for x in slr_sc]
    slr_dn = sum(slr_ex)
    if slr_dn <= 0.0:
        return [1.0 / len(slr_logits) for _ in slr_logits]
    return [v / slr_dn for v in slr_ex]


def slr_hash_bucket_arm(slr_subj: str, slr_layer: str, slr_salt: str = "slr-exp-v1", slr_pct: int = 50) -> str:
    slr_dig = hashlib.sha256(f"{slr_layer}:{slr_salt}:{slr_subj}".encode("utf-8")).hexdigest()
    slr_slot = int(slr_dig[:8], 16) % 100
    return "treatment" if slr_slot < slr_pct else "control"


def slr_select_entries(
    slr_hits: Sequence[TariffGuideRecallHit],
    slr_imap: Dict[str, TariffGuideCatalogItem],
    slr_smap: Dict[str, TariffGuideResolvedSignal],
    slr_limit: int,
    slr_subj: str = "anon",
    slr_layer: str = "slr_layer",
    slr_tripped: bool = False,
) -> Tuple[List[TariffGuideRankedEntry], str]:
    slr_raw_arm = slr_hash_bucket_arm(slr_subj, slr_layer)
    slr_eff_arm = "control" if slr_tripped else slr_raw_arm
    slr_fhits = [h for h in slr_hits if str(slr_imap[h.plan_id].slr_meta.get("arm", slr_eff_arm)) == slr_eff_arm]
    slr_pool = slr_fhits if slr_fhits else list(slr_hits)
    slr_lgs = [(h.slr_rrf * 30.0) + slr_imap[h.plan_id].slr_base_score for h in slr_pool]
    slr_prs = slr_stable_softmax(slr_lgs, slr_temp=1.0)
    slr_res: List[TariffGuideRankedEntry] = []
    for slr_idx, slr_hit in enumerate(slr_pool[:slr_limit]):
        tariff_plan = slr_imap[slr_hit.plan_id]
        slr_sig = slr_smap[slr_hit.plan_id]
        slr_rsn = "SLR_BREAKER_CONTROL_FALLBACK" if slr_tripped else f"SLR_ROUTED_{slr_eff_arm.upper()}"
        slr_res.append(
            TariffGuideRankedEntry(
                plan_id=tariff_plan.plan_id,
                rebate_title=tariff_plan.rebate_title,
                grid_county=tariff_plan.grid_county,
                slr_score=slr_lgs[slr_idx],
                slr_prob=slr_prs[slr_idx],
                slr_sig_val=slr_sig.slr_canon_val,
                slr_sig_src=slr_sig.slr_src_kind,
                slr_fb_reason=slr_sig.slr_fb_reason,
                slr_dec_reason=slr_rsn,
                slr_exp_arm=slr_eff_arm,
            )
        )
    slr_res.sort(key=lambda e: (-e.slr_score, e.plan_id))
    return slr_res, slr_eff_arm

