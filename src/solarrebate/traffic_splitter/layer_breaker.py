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


_SLR_ERR_LOGIT_WEIGHT = 5.0
_SLR_COLD_START_MIN_EXPOSURES = 100


def slr_is_cold_start(tariff_plan: TariffGuideCatalogItem, slr_sig: TariffGuideResolvedSignal) -> bool:
    """新上线方案在实测回传不足时视为冷启动：无有效遥测或累计曝光低于阈值。"""
    if not tariff_plan.rebate_is_new:
        return False
    if slr_sig.slr_src_kind != "telemetry_live":
        return True
    return slr_sig.slr_exposures < _SLR_COLD_START_MIN_EXPOSURES


def slr_apply_cold_start_guard(slr_entries: List[TariffGuideRankedEntry]) -> List[TariffGuideRankedEntry]:
    """冷启动保护：冷启动新页不得排在同县已验证方案之前，但保留在结果中继续累积曝光。"""
    slr_guarded = list(slr_entries)
    slr_i = 0
    while slr_i < len(slr_guarded):
        slr_ent = slr_guarded[slr_i]
        if slr_ent.slr_cold_start:
            slr_last_peer = -1
            for slr_j, slr_peer in enumerate(slr_guarded):
                if not slr_peer.slr_cold_start and slr_peer.grid_county == slr_ent.grid_county:
                    slr_last_peer = slr_j
            if slr_last_peer > slr_i:
                slr_guarded.insert(slr_last_peer, slr_guarded.pop(slr_i))
                continue
        slr_i += 1
    return slr_guarded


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
    slr_lgs = [
        (h.slr_rrf * 30.0)
        + slr_imap[h.plan_id].slr_base_score
        - _SLR_ERR_LOGIT_WEIGHT * slr_smap[h.plan_id].slr_canon_val * slr_smap[h.plan_id].slr_decay
        for h in slr_pool
    ]
    slr_prs = slr_stable_softmax(slr_lgs, slr_temp=1.0)
    slr_res: List[TariffGuideRankedEntry] = []
    for slr_idx, slr_hit in enumerate(slr_pool[:slr_limit]):
        tariff_plan = slr_imap[slr_hit.plan_id]
        slr_sig = slr_smap[slr_hit.plan_id]
        slr_cold = slr_is_cold_start(tariff_plan, slr_sig)
        slr_rsn = "SLR_BREAKER_CONTROL_FALLBACK" if slr_tripped else f"SLR_ROUTED_{slr_eff_arm.upper()}"
        if slr_cold:
            slr_rsn = f"{slr_rsn}|SLR_COLD_START_GUARDED"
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
                slr_cold_start=slr_cold,
            )
        )
    slr_res.sort(key=lambda e: (-e.slr_score, e.slr_sig_val, e.plan_id))
    slr_res = slr_apply_cold_start_guard(slr_res)
    return slr_res, slr_eff_arm

