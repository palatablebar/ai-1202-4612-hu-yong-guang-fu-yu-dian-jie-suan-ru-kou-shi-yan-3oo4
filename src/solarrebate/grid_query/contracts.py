from dataclasses import dataclass, field
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class TariffGuideTermRule:
    slr_rule_id: str
    slr_alias_src: str
    slr_canon_dst: str
    slr_rule_prio: int
    slr_equiv_grp: str
    slr_eff_start: str
    slr_eff_end: str

    def serialize_slr_rule(self) -> Dict[str, Any]:
        return {
            "rule_id": self.slr_rule_id,
            "source_phrase": self.slr_alias_src,
            "canonical_phrase": self.slr_canon_dst,
            "priority": self.slr_rule_prio,
            "equiv_group": self.slr_equiv_grp,
            "eff_start": self.slr_eff_start,
            "eff_end": self.slr_eff_end,
        }


@dataclass(frozen=True)
class TariffGuideTokenSpan:
    slr_surface: str
    slr_normalized: str
    slr_orig_start: int
    slr_orig_end: int
    slr_rewritten: str
    slr_rule_id: str = ""

    def serialize_slr_span(self) -> Dict[str, Any]:
        return {
            "surface": self.slr_surface,
            "normalized": self.slr_normalized,
            "orig_start": self.slr_orig_start,
            "orig_end": self.slr_orig_end,
            "rewritten": self.slr_rewritten,
            "rule_id": self.slr_rule_id,
        }


@dataclass(frozen=True)
class TariffGuideOverlapWarning:
    slr_alias_src: str
    slr_first_rule: str
    slr_second_rule: str
    slr_ov_start: str
    slr_ov_end: str

    def serialize_slr_overlap(self) -> Dict[str, Any]:
        return {
            "source_phrase": self.slr_alias_src,
            "first_rule_id": self.slr_first_rule,
            "second_rule_id": self.slr_second_rule,
            "overlap_start": self.slr_ov_start,
            "overlap_end": self.slr_ov_end,
        }


@dataclass(frozen=True)
class TariffGuideParsedQuery:
    rebate_query: str
    slr_norm_query: str
    slr_rewritten_query: str
    slr_lex_gen: int
    slr_spans: Tuple[TariffGuideTokenSpan, ...] = field(default_factory=tuple)
    slr_terms: Tuple[str, ...] = field(default_factory=tuple)
    slr_equiv_map: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    slr_overlaps: Tuple[TariffGuideOverlapWarning, ...] = field(default_factory=tuple)
    slr_carryover: Tuple[str, ...] = field(default_factory=tuple)

    def serialize_slr_query(self) -> Dict[str, Any]:
        return {
            "raw_text": self.rebate_query,
            "normalized_text": self.slr_norm_query,
            "rewritten_text": self.slr_rewritten_query,
            "lexicon_generation": self.slr_lex_gen,
            "spans": [sp.serialize_slr_span() for sp in self.slr_spans],
            "expanded_terms": list(self.slr_terms),
            "equivalence_classes": {k: list(v) for k, v in self.slr_equiv_map.items()},
            "overlaps": [ow.serialize_slr_overlap() for ow in self.slr_overlaps],
            "context_carryover": list(self.slr_carryover),
        }
