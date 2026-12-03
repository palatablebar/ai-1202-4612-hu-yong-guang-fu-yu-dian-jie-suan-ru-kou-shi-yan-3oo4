import hashlib
import json
import os
from pathlib import Path
from typing import Dict, List, Sequence

from solarrebate.experiment_audit.contracts import TariffGuideEditionVector, TariffGuideReceiptCheck


def slr_compute_edition_digest(slr_editions: TariffGuideEditionVector, slr_iids: Sequence[str], slr_outc: str) -> str:
    slr_body = json.dumps(
        {"editions": slr_editions.serialize_slr_editions(), "items": list(slr_iids), "outcome": slr_outc, "pkg": "solarrebate"},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(slr_body.encode("utf-8")).hexdigest()[:24]


def slr_build_receipt_id(slr_at: str, rebate_query: str, slr_dig: str) -> str:
    slr_seed = f"{slr_at}|{rebate_query}|{slr_dig}|SPL"
    return "SPL-" + hashlib.sha256(slr_seed.encode("utf-8")).hexdigest()[:12].upper()


def slr_compare_editions(
    slr_receipt_id: str,
    slr_bound: TariffGuideEditionVector,
    slr_live: TariffGuideEditionVector,
) -> TariffGuideReceiptCheck:
    slr_bm = slr_bound.serialize_slr_editions()
    slr_lm = slr_live.serialize_slr_editions()
    slr_diffs: List[str] = [sl for sl in ("lexicon", "catalog", "restriction", "telemetry") if slr_bm[sl] != slr_lm[sl]]
    if slr_diffs:
        return TariffGuideReceiptCheck(
            slr_receipt_id=slr_receipt_id,
            slr_valid=False,
            slr_block_reason="SLR_STALE_EDITION_MISMATCH",
            slr_mismatched=tuple(slr_diffs),
            slr_bound_ed=slr_bm,
            slr_live_ed=slr_lm,
        )
    return TariffGuideReceiptCheck(
        slr_receipt_id=slr_receipt_id,
        slr_valid=True,
        slr_block_reason="SLR_RECEIPT_VALID",
        slr_mismatched=(),
        slr_bound_ed=slr_bm,
        slr_live_ed=slr_lm,
    )


def slr_atomic_write_json(slr_dst: Path, slr_payload: Dict[str, object]) -> Path:
    slr_dst.parent.mkdir(parents=True, exist_ok=True)
    slr_tmp = slr_dst.with_suffix(slr_dst.suffix + ".tmp")
    slr_tmp.write_text(json.dumps(slr_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(slr_tmp, slr_dst)
    return slr_dst
