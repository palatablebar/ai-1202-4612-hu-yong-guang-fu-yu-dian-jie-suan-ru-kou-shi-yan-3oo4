import sqlite3
from typing import Any, Dict, List, Optional, Sequence

from solarrebate.grid_query.contracts import TariffGuideParsedQuery, TariffGuideTermRule
from solarrebate.grid_query.tariff_lexicon import (
    slr_build_equivalence_classes,
    slr_detect_rule_overlaps,
    slr_merge_dialog_context,
    slr_rewrite_with_spans,
    slr_select_best_rules,
)


class TariffGuideLexiconService:
    def __init__(self, slr_conn: sqlite3.Connection) -> None:
        self._slr_conn = slr_conn

    def current_slr_lex_gen(self) -> int:
        slr_row = self._slr_conn.execute(
            "SELECT slr_generation FROM slr_edition_ledger WHERE slr_domain_slot = ?",
            ("lexicon",),
        ).fetchone()
        return int(slr_row[0]) if slr_row else 1

    def list_slr_rules(self) -> List[TariffGuideTermRule]:
        slr_rows = self._slr_conn.execute(
            "SELECT slr_rule_id, slr_alias_src, slr_canon_dst, slr_rule_prio, slr_equiv_grp, slr_eff_start, slr_eff_end "
            "FROM slr_lexicon_rules ORDER BY slr_rule_prio DESC, slr_rule_id ASC"
        ).fetchall()
        return [
            TariffGuideTermRule(
                slr_rule_id=r[0],
                slr_alias_src=r[1],
                slr_canon_dst=r[2],
                slr_rule_prio=int(r[3]),
                slr_equiv_grp=r[4],
                slr_eff_start=r[5],
                slr_eff_end=r[6],
            )
            for r in slr_rows
        ]

    def upsert_slr_rule(self, slr_payload: Dict[str, Any], slr_at: str) -> Dict[str, Any]:
        slr_rid = str(slr_payload.get("rule_id", "")).strip()
        slr_src = str(slr_payload.get("source", slr_payload.get("source_phrase", ""))).strip()
        slr_dst = str(slr_payload.get("canonical", slr_payload.get("canonical_phrase", ""))).strip()
        if not slr_rid or not slr_src or not slr_dst:
            raise ValueError("SLR_INVALID_LEXICON_RULE")
        slr_prio = int(slr_payload.get("priority", 10))
        slr_grp = str(slr_payload.get("equiv_group", "")).strip()
        slr_es = str(slr_payload.get("eff_start", "2026-01-01T00:00:00Z")).strip()
        slr_ee = str(slr_payload.get("eff_end", "2027-01-01T00:00:00Z")).strip()
        if slr_ee <= slr_es:
            raise ValueError("SLR_INVALID_EFFECTIVE_WINDOW")
        with self._slr_conn:
            self._slr_conn.execute(
                "INSERT INTO slr_lexicon_rules "
                "(slr_rule_id, slr_alias_src, slr_canon_dst, slr_rule_prio, slr_equiv_grp, slr_eff_start, slr_eff_end) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(slr_rule_id) DO UPDATE SET "
                "slr_alias_src=excluded.slr_alias_src, slr_canon_dst=excluded.slr_canon_dst, "
                "slr_rule_prio=excluded.slr_rule_prio, slr_equiv_grp=excluded.slr_equiv_grp, "
                "slr_eff_start=excluded.slr_eff_start, slr_eff_end=excluded.slr_eff_end",
                (slr_rid, slr_src, slr_dst, slr_prio, slr_grp, slr_es, slr_ee),
            )
            self._slr_conn.execute(
                "UPDATE slr_edition_ledger SET slr_generation = slr_generation + 1, slr_updated_at = ? WHERE slr_domain_slot = ?",
                (slr_at, "lexicon"),
            )
        slr_gen = self.current_slr_lex_gen()
        slr_ovs = slr_detect_rule_overlaps(self.list_slr_rules())
        return {
            "rule_id": slr_rid,
            "lexicon_generation": slr_gen,
            "overlap_count": len(slr_ovs),
            "overlaps": [o.serialize_slr_overlap() for o in slr_ovs],
        }

    def parse_slr_request(
        self,
        rebate_query: str,
        slr_at: str,
        slr_history: Optional[Sequence[str]] = None,
    ) -> TariffGuideParsedQuery:
        slr_rules = self.list_slr_rules()
        slr_amap = slr_select_best_rules(slr_rules, slr_at)
        slr_ntxt, slr_rtxt, slr_sp, slr_exp = slr_rewrite_with_spans(rebate_query, slr_amap)
        slr_carry = slr_merge_dialog_context(slr_exp, list(slr_history or ()))
        for slr_ct in slr_carry:
            if slr_ct not in slr_exp:
                slr_exp.append(slr_ct)
        slr_eq = slr_build_equivalence_classes(slr_rules)
        slr_ovs = slr_detect_rule_overlaps(slr_rules)
        return TariffGuideParsedQuery(
            rebate_query=rebate_query,
            slr_norm_query=slr_ntxt,
            slr_rewritten_query=slr_rtxt,
            slr_lex_gen=self.current_slr_lex_gen(),
            slr_spans=tuple(slr_sp),
            slr_terms=tuple(slr_exp),
            slr_equiv_map=slr_eq,
            slr_overlaps=tuple(slr_ovs),
            slr_carryover=slr_carry,
        )
