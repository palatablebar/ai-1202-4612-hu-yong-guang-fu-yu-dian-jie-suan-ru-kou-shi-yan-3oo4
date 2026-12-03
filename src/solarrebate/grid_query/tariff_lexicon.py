import re
import unicodedata
from typing import Dict, List, Sequence, Tuple

from solarrebate.grid_query.contracts import (
    TariffGuideOverlapWarning,
    TariffGuideTermRule,
    TariffGuideTokenSpan,
)

_SLR_TOKEN_RE = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff][0-9a-zA-Z\u4e00-\u9fff._/-]*")


def slr_project_nfkc_offsets(rebate_query: str) -> Tuple[List[Tuple[int, int]], str, List[str]]:
    slr_spans: List[Tuple[int, int]] = []
    slr_chars: List[str] = []
    slr_pos = 0
    slr_len = len(rebate_query)
    while slr_pos < slr_len:
        slr_end = slr_pos + 1
        while slr_end < slr_len and unicodedata.combining(rebate_query[slr_end]):
            slr_end += 1
        slr_cluster = rebate_query[slr_pos:slr_end]
        slr_nfkc = unicodedata.normalize("NFKC", slr_cluster)
        slr_bare = "".join(ch for ch in slr_nfkc if not unicodedata.combining(ch))
        slr_low = slr_bare.lower()
        for slr_ch in slr_low:
            slr_chars.append(slr_ch)
            slr_spans.append((slr_pos, slr_end))
        slr_pos = slr_end
    return slr_spans, "".join(slr_chars), slr_chars


def slr_detect_rule_overlaps(slr_rules: Sequence[TariffGuideTermRule]) -> List[TariffGuideOverlapWarning]:
    slr_grouped: Dict[str, List[TariffGuideTermRule]] = {}
    for slr_rule in slr_rules:
        _, slr_k, _ = slr_project_nfkc_offsets(slr_rule.slr_alias_src)
        slr_grouped.setdefault(slr_k.strip(), []).append(slr_rule)
    slr_warns: List[TariffGuideOverlapWarning] = []
    for slr_src in sorted(slr_grouped):
        slr_ord = sorted(slr_grouped[slr_src], key=lambda r: (r.slr_eff_start, r.slr_eff_end, r.slr_rule_id))
        for slr_i in range(len(slr_ord)):
            slr_l = slr_ord[slr_i]
            for slr_j in range(slr_i + 1, len(slr_ord)):
                slr_r = slr_ord[slr_j]
                if slr_r.slr_eff_start < slr_l.slr_eff_end and slr_l.slr_eff_start < slr_r.slr_eff_end:
                    if slr_l.slr_canon_dst != slr_r.slr_canon_dst:
                        slr_warns.append(
                            TariffGuideOverlapWarning(
                                slr_alias_src=slr_src,
                                slr_first_rule=slr_l.slr_rule_id,
                                slr_second_rule=slr_r.slr_rule_id,
                                slr_ov_start=max(slr_l.slr_eff_start, slr_r.slr_eff_start),
                                slr_ov_end=min(slr_l.slr_eff_end, slr_r.slr_eff_end),
                            )
                        )
    return slr_warns


def slr_build_equivalence_classes(slr_rules: Sequence[TariffGuideTermRule]) -> Dict[str, Tuple[str, ...]]:
    slr_parent: Dict[str, str] = {}

    def slr_find(slr_node: str) -> str:
        while slr_parent[slr_node] != slr_node:
            slr_parent[slr_node] = slr_parent[slr_parent[slr_node]]
            slr_node = slr_parent[slr_node]
        return slr_node

    def slr_unite(slr_a: str, slr_b: str) -> None:
        slr_parent.setdefault(slr_a, slr_a)
        slr_parent.setdefault(slr_b, slr_b)
        slr_ra, slr_rb = slr_find(slr_a), slr_find(slr_b)
        if slr_ra != slr_rb:
            if slr_ra < slr_rb:
                slr_parent[slr_rb] = slr_ra
            else:
                slr_parent[slr_ra] = slr_rb

    for slr_rule in sorted(slr_rules, key=lambda r: r.slr_rule_id):
        _, slr_sn, _ = slr_project_nfkc_offsets(slr_rule.slr_alias_src)
        _, slr_cn, _ = slr_project_nfkc_offsets(slr_rule.slr_canon_dst)
        slr_sc, slr_cc = slr_sn.strip(), slr_cn.strip()
        if slr_sc and slr_cc:
            slr_unite(slr_sc, slr_cc)
            if slr_rule.slr_equiv_grp:
                slr_unite(slr_rule.slr_equiv_grp.lower(), slr_cc)

    slr_buckets: Dict[str, List[str]] = {}
    for slr_node in sorted(slr_parent):
        slr_buckets.setdefault(slr_find(slr_node), []).append(slr_node)
    slr_classes: Dict[str, Tuple[str, ...]] = {}
    for slr_members in slr_buckets.values():
        slr_sorted_m = tuple(sorted(set(slr_members)))
        slr_classes[slr_sorted_m[0]] = slr_sorted_m
    return slr_classes


def slr_select_best_rules(slr_rules: Sequence[TariffGuideTermRule], slr_at: str) -> Dict[str, TariffGuideTermRule]:
    slr_active: Dict[str, List[TariffGuideTermRule]] = {}
    for slr_rule in slr_rules:
        if slr_rule.slr_eff_start <= slr_at < slr_rule.slr_eff_end:
            _, slr_ns, _ = slr_project_nfkc_offsets(slr_rule.slr_alias_src)
            slr_key = slr_ns.strip()
            if slr_key:
                slr_active.setdefault(slr_key, []).append(slr_rule)
    slr_chosen: Dict[str, TariffGuideTermRule] = {}
    for slr_key, slr_cands in slr_active.items():
        slr_ranked = sorted(slr_cands, key=lambda r: (-r.slr_rule_prio, r.slr_rule_id))
        slr_chosen[slr_key] = slr_ranked[0]
    return slr_chosen


def slr_rewrite_with_spans(
    rebate_query: str,
    slr_active_map: Dict[str, TariffGuideTermRule],
) -> Tuple[str, str, List[TariffGuideTokenSpan], List[str]]:
    slr_cspans, slr_norm_txt, _ = slr_project_nfkc_offsets(rebate_query)
    slr_tok_spans: List[TariffGuideTokenSpan] = []
    slr_parts: List[str] = []
    slr_exp: List[str] = []
    slr_seen = set()

    for slr_m in _SLR_TOKEN_RE.finditer(slr_norm_txt):
        slr_ns, slr_ne = slr_m.start(), slr_m.end()
        if slr_ns >= len(slr_cspans) or slr_ne - 1 >= len(slr_cspans):
            continue
        slr_os = slr_cspans[slr_ns][0]
        slr_oe = slr_cspans[slr_ne - 1][1]
        slr_surf = rebate_query[slr_os:slr_oe]
        slr_tn = slr_m.group(0)
        slr_hit_rule = slr_active_map.get(slr_tn)
        if slr_hit_rule is None:
            for slr_sk in sorted(slr_active_map, key=lambda k: (-len(k), k)):
                if slr_sk in slr_tn:
                    slr_hit_rule = slr_active_map[slr_sk]
                    break
        if slr_hit_rule is not None:
            _, slr_cn, _ = slr_project_nfkc_offsets(slr_hit_rule.slr_canon_dst)
            slr_rw = slr_cn.strip()
            slr_rid = slr_hit_rule.slr_rule_id
        else:
            slr_rw = slr_tn
            slr_rid = ""
        slr_tok_spans.append(
            TariffGuideTokenSpan(
                slr_surface=slr_surf,
                slr_normalized=slr_tn,
                slr_orig_start=slr_os,
                slr_orig_end=slr_oe,
                slr_rewritten=slr_rw,
                slr_rule_id=slr_rid,
            )
        )
        slr_parts.append(slr_rw)
        for slr_w in slr_rw.split():
            if slr_w and slr_w not in slr_seen:
                slr_seen.add(slr_w)
                slr_exp.append(slr_w)
        if slr_tn and slr_tn not in slr_seen:
            slr_seen.add(slr_tn)
            slr_exp.append(slr_tn)

    return slr_norm_txt, " ".join(slr_parts), slr_tok_spans, slr_exp


def slr_merge_dialog_context(slr_cur_terms: List[str], slr_history: List[str]) -> Tuple[str, ...]:
    slr_extra: List[str] = []
    for slr_hint in slr_history[:2]:
        slr_clean = slr_hint.strip()
        if slr_clean and slr_clean not in slr_cur_terms:
            slr_extra.append(slr_clean)
    return tuple(slr_extra)

