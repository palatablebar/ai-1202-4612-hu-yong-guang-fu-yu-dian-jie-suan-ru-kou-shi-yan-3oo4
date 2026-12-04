import math
import re
from typing import Dict, List, Sequence, Tuple

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.plan_recall.contracts import TariffGuideRecallHit, TariffGuideRecallResult

_SLR_DOC_TOK_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff]+")


def slr_doc_tokens(tariff_plan: TariffGuideCatalogItem) -> List[str]:
    slr_pass = str(tariff_plan.slr_meta.get("passage", ""))
    slr_comb = f"{tariff_plan.rebate_title} {tariff_plan.rebate_code} {' '.join(tariff_plan.slr_tags)} {slr_pass}".lower()
    slr_base = _SLR_DOC_TOK_RE.findall(slr_comb)
    slr_pcs = list(slr_base)
    for slr_tk in slr_base:
        if any("\u4e00" <= ch <= "\u9fff" for ch in slr_tk) and len(slr_tk) >= 2:
            for slr_bi in range(len(slr_tk) - 1):
                slr_pcs.append(slr_tk[slr_bi:slr_bi + 2])
    return slr_pcs


def slr_query_subterms(slr_terms: Sequence[str]) -> List[str]:
    slr_out: List[str] = []
    slr_seen = set()
    for slr_tm in slr_terms:
        slr_cl = slr_tm.lower().strip()
        if slr_cl and slr_cl not in slr_seen:
            slr_seen.add(slr_cl)
            slr_out.append(slr_cl)
        if any("\u4e00" <= ch <= "\u9fff" for ch in slr_cl) and len(slr_cl) >= 2:
            for slr_bi in range(len(slr_cl) - 1):
                slr_bg = slr_cl[slr_bi:slr_bi + 2]
                if slr_bg not in slr_seen:
                    slr_seen.add(slr_bg)
                    slr_out.append(slr_bg)
    return slr_out


def slr_bm25_scores(
    tariff_plans: Sequence[TariffGuideCatalogItem],
    slr_qterms: Sequence[str],
    slr_bscale: float = 1.0,
) -> Tuple[Dict[str, float], Dict[str, Tuple[str, ...]]]:
    slr_ndocs = len(tariff_plans)
    if slr_ndocs == 0:
        return {}, {}
    slr_exp_q = slr_query_subterms(slr_qterms)
    slr_tok_map = {it.plan_id: slr_doc_tokens(it) for it in tariff_plans}
    slr_avg = sum(len(t) for t in slr_tok_map.values()) / float(slr_ndocs)
    if slr_avg <= 0.0:
        return {}, {}
    slr_df: Dict[str, int] = {}
    for slr_tlist in slr_tok_map.values():
        for slr_ut in set(slr_tlist):
            slr_df[slr_ut] = slr_df.get(slr_ut, 0) + 1

    slr_scores: Dict[str, float] = {}
    slr_m_map: Dict[str, Tuple[str, ...]] = {}
    for tariff_plan in tariff_plans:
        slr_dtoks = slr_tok_map[tariff_plan.plan_id]
        slr_dlen = len(slr_dtoks)
        slr_tf: Dict[str, int] = {}
        for slr_t in slr_dtoks:
            slr_tf[slr_t] = slr_tf.get(slr_t, 0) + 1
        slr_tot = 0.0
        slr_matched: List[str] = []
        slr_blob = f"{tariff_plan.rebate_title} {tariff_plan.rebate_code} {' '.join(tariff_plan.slr_tags)} {tariff_plan.slr_meta.get('passage', '')}".lower()
        for slr_qt in slr_exp_q:
            slr_fr = slr_tf.get(slr_qt, 0)
            if slr_fr == 0 and slr_qt in slr_blob:
                slr_fr = 1
            if slr_fr > 0:
                slr_matched.append(slr_qt)
                slr_dfv = slr_df.get(slr_qt, 1)
                slr_idf = math.log(1.0 + (slr_ndocs - slr_dfv + 0.5) / (slr_dfv + 0.5))
                slr_den = slr_fr + 1.5 * (0.25 + 0.75 * (slr_dlen / slr_avg))
                slr_tot += slr_idf * (slr_fr * 2.5) / slr_den
        if slr_tot > 0.0:
            slr_scores[tariff_plan.plan_id] = slr_tot * slr_bscale
            slr_m_map[tariff_plan.plan_id] = tuple(sorted(set(slr_matched)))
    return slr_scores, slr_m_map


def slr_secondary_channel_score(
    tariff_plan: TariffGuideCatalogItem,
    slr_qterms: Sequence[str],
    slr_tzone: str,
    slr_sscale: float = 1.0,
) -> Tuple[float, str]:
    slr_cl = tariff_plan.rebate_code.lower()
    slr_tt = " ".join(tariff_plan.slr_tags).lower()
    slr_ph = 0.50 if any(t and (t in slr_cl or slr_cl.startswith(t)) for t in slr_qterms) else 0.0
    slr_th = sum(1 for t in slr_qterms if t and t in slr_tt)
    slr_co = slr_th / float(max(1, len(slr_qterms)))
    slr_zb = 0.35 if (slr_tzone and tariff_plan.grid_county == slr_tzone) else 0.0
    return (slr_ph + 0.5 * slr_co + slr_zb) * slr_sscale, "slr_experiment_channel"


def slr_ips_weight(slr_exp_pos: int) -> float:
    slr_p = max(1, int(slr_exp_pos))
    slr_prop = 1.0 / math.log2(slr_p + 1.0)
    return min(2.0, 1.0 / slr_prop)


def _slr_dual_pass(
    slr_vis_items: Sequence[TariffGuideCatalogItem],
    slr_qterms: Sequence[str],
    slr_tzone: str,
    slr_bscale: float,
    slr_sscale: float,
    slr_tier: int,
) -> List[TariffGuideRecallHit]:
    slr_pool = [it for it in slr_vis_items if not slr_tzone or it.grid_county == slr_tzone]
    if not slr_pool:
        return []
    slr_bmap, slr_mmap = slr_bm25_scores(slr_pool, slr_qterms, slr_bscale=slr_bscale)
    if not slr_bmap:
        return []
    slr_smap: Dict[str, float] = {}
    slr_nmap: Dict[str, str] = {}
    for tariff_plan in slr_pool:
        if tariff_plan.plan_id in slr_bmap:
            slr_sv, slr_nt = slr_secondary_channel_score(tariff_plan, slr_qterms, slr_tzone, slr_sscale=slr_sscale)
            slr_smap[tariff_plan.plan_id] = slr_sv
            slr_nmap[tariff_plan.plan_id] = slr_nt

    slr_bord = sorted(slr_bmap, key=lambda iid: (-slr_bmap[iid], iid))
    slr_sord = sorted(slr_smap, key=lambda iid: (-slr_smap[iid], iid))
    slr_brk = {iid: idx + 1 for idx, iid in enumerate(slr_bord)}
    slr_srk = {iid: idx + 1 for idx, iid in enumerate(slr_sord)}
    slr_imap = {it.plan_id: it for it in slr_pool}

    slr_out: List[TariffGuideRecallHit] = []
    for slr_iid in slr_bord:
        slr_ra = slr_brk[slr_iid]
        slr_rb = slr_srk.get(slr_iid, len(slr_sord) + 1)
        slr_rrf = (1.0 / (60.0 + slr_ra)) + (1.0 / (60.0 + slr_rb))
        slr_iw = slr_ips_weight(slr_imap[slr_iid].rebate_exp_pos)
        slr_out.append(
            TariffGuideRecallHit(
                plan_id=slr_iid,
                slr_bm25=slr_bmap[slr_iid],
                slr_sec_raw=slr_smap.get(slr_iid, 0.0),
                slr_rrf=slr_rrf * (0.85 + 0.15 * slr_iw),
                slr_ips=slr_iw,
                slr_matched=slr_mmap.get(slr_iid, ()),
                slr_ch_note=slr_nmap.get(slr_iid, "slr_rrf"),
                slr_tier=slr_tier,
            )
        )
    slr_out.sort(key=lambda h: (-h.slr_rrf, h.plan_id))
    return slr_out


def slr_execute_recall(
    slr_vis_items: Sequence[TariffGuideCatalogItem],
    slr_qterms: Sequence[str],
    slr_tzone: str = "",
    slr_all_masked: bool = False,
    slr_mreason: str = "",
    slr_bscale: float = 1.0,
    slr_sscale: float = 1.0,
) -> TariffGuideRecallResult:
    if slr_all_masked:
        return TariffGuideRecallResult(
            slr_status=slr_mreason or "SLR_ALL_MASKED",
            slr_tier_used=0,
            slr_trace=("slr:all_candidates_masked",),
            slr_hits=(),
        )
    if not slr_vis_items:
        return TariffGuideRecallResult(
            slr_status="SLR_CORPUS_EMPTY",
            slr_tier_used=0,
            slr_trace=("slr:visible_corpus_empty",),
            slr_hits=(),
        )
    slr_trc: List[str] = ["slr:tier0_strict_visible_recall"]
    slr_rhits = _slr_dual_pass(slr_vis_items, slr_qterms, slr_tzone, slr_bscale, slr_sscale, slr_tier=0)

    if not slr_rhits and slr_tzone:
        slr_trc.append("slr:tier1_cross_county_relaxed")
        slr_rhits = _slr_dual_pass(slr_vis_items, slr_qterms, "", slr_bscale, slr_sscale, slr_tier=1)

    if not slr_rhits:
        slr_trc.append("slr:zero_relevant_hits")
        return TariffGuideRecallResult(
            slr_status="SLR_ZERO_RELEVANT_HITS",
            slr_tier_used=0,
            slr_trace=tuple(slr_trc),
            slr_hits=(),
        )
    slr_tu = slr_rhits[0].slr_tier
    slr_code = "SLR_RELAXED_OK" if slr_tu > 0 else "SLR_OK"
    return TariffGuideRecallResult(
        slr_status=slr_code,
        slr_tier_used=slr_tu,
        slr_trace=tuple(slr_trc),
        slr_hits=tuple(slr_rhits),
    )
