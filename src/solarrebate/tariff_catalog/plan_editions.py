import json
from typing import Any, Dict, List, Sequence, Tuple

from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem, TariffGuideRejectedRow

_SLR_EMPTY_SENTINELS = {"", "-", "n/a", "null", "none", "未知"}


def slr_validate_stage_rows(
    slr_raw_batch: Sequence[Dict[str, Any]],
) -> Tuple[List[TariffGuideCatalogItem], List[TariffGuideRejectedRow]]:
    slr_ok: List[TariffGuideCatalogItem] = []
    slr_bad: List[TariffGuideRejectedRow] = []
    slr_seen_keys = set()

    for slr_idx, slr_rec in enumerate(slr_raw_batch):
        if not isinstance(slr_rec, dict):
            slr_bad.append(TariffGuideRejectedRow(slr_idx, "", "SLR_MALFORMED_ROW", "rebate row must be dict"))
            continue
        slr_iid = str(slr_rec.get("plan_id", slr_rec.get("item_id", ""))).strip()
        slr_ttl = str(slr_rec.get("title", slr_rec.get("rebate_title", ""))).strip()
        slr_zn = str(slr_rec.get("grid_county", slr_rec.get("zone", ""))).strip()
        slr_cd = str(slr_rec.get("spec_code", slr_rec.get("code", ""))).strip()

        if slr_iid.lower() in _SLR_EMPTY_SENTINELS:
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_MISSING_ID", "missing plan_id"))
            continue
        if slr_iid in slr_seen_keys:
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_DUPLICATE_BATCH_ID", "duplicate plan_id"))
            continue
        if slr_ttl.lower() in _SLR_EMPTY_SENTINELS or slr_zn.lower() in _SLR_EMPTY_SENTINELS or slr_cd.lower() in _SLR_EMPTY_SENTINELS:
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_MISSING_REQUIRED_FIELD", "rebate title/zone/code missing"))
            continue

        slr_rtags = slr_rec.get("tags", [])
        if not isinstance(slr_rtags, list) or not [t for t in slr_rtags if str(t).strip()]:
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_EMPTY_TAGS", "rebate tags empty"))
            continue
        slr_tags = tuple(str(t).strip() for t in slr_rtags if str(t).strip())

        try:
            slr_mv = float(slr_rec.get("settle_error_rate", slr_rec.get("base_metric", -1.0)))
            slr_sv = float(slr_rec.get("slr_base_score", slr_rec.get("base_score", -1.0)))
            slr_ep = max(1, int(slr_rec.get("exposure_pos", 1)))
        except (TypeError, ValueError):
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_INVALID_NUMERIC", "invalid settle_error_rate or score"))
            continue

        if slr_mv < 0.0:
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_NEGATIVE_METRIC", f"settle_error_rate {slr_mv} < 0"))
            continue
        if not (0.0 <= slr_sv <= 1.0):
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_SCORE_OUT_OF_RANGE", f"slr_base_score {slr_sv} out of range"))
            continue

        slr_ws = str(slr_rec.get("window_start", "2026-01-01T00:00:00Z")).strip()
        slr_we = str(slr_rec.get("window_end", "2027-06-01T00:00:00Z")).strip()
        if slr_we <= slr_ws:
            slr_bad.append(TariffGuideRejectedRow(slr_idx, slr_iid, "SLR_INVALID_WINDOW", "slr_win_end <= slr_win_start"))
            continue

        slr_std_keys = {
            "plan_id", "item_id", "title", "rebate_title", "grid_county", "zone",
            "spec_code", "code", "tags", "settle_error_rate", "base_metric",
            "slr_base_score", "base_score", "exposure_pos", "is_new",
            "window_start", "window_end", "extra_meta",
        }
        slr_meta = dict(slr_rec.get("extra_meta", {})) if isinstance(slr_rec.get("extra_meta"), dict) else {}
        for slr_mk, slr_mv2 in slr_rec.items():
            if slr_mk not in slr_std_keys:
                slr_meta[slr_mk] = slr_mv2

        slr_seen_keys.add(slr_iid)
        slr_ok.append(
            TariffGuideCatalogItem(
                plan_id=slr_iid,
                rebate_title=slr_ttl,
                grid_county=slr_zn,
                rebate_code=slr_cd,
                slr_tags=slr_tags,
                settle_error_rate=slr_mv,
                slr_base_score=slr_sv,
                rebate_exp_pos=slr_ep,
                rebate_is_new=bool(slr_rec.get("is_new", False)),
                slr_win_start=slr_ws,
                slr_win_end=slr_we,
                slr_meta=slr_meta,
            )
        )
    return slr_ok, slr_bad


def slr_serialize_catalog(tariff_plans: Sequence[TariffGuideCatalogItem]) -> str:
    slr_ord = sorted(tariff_plans, key=lambda x: x.plan_id)
    return json.dumps([it.serialize_slr_item() for it in slr_ord], ensure_ascii=False, sort_keys=True)


def slr_deserialize_catalog(slr_blob: str) -> List[TariffGuideCatalogItem]:
    slr_raw = json.loads(slr_blob)
    slr_out: List[TariffGuideCatalogItem] = []
    for slr_e in slr_raw:
        slr_out.append(
            TariffGuideCatalogItem(
                plan_id=str(slr_e["plan_id"]),
                rebate_title=str(slr_e["title"]),
                grid_county=str(slr_e["grid_county"]),
                rebate_code=str(slr_e["spec_code"]),
                slr_tags=tuple(slr_e["tags"]),
                settle_error_rate=float(slr_e["settle_error_rate"]),
                slr_base_score=float(slr_e["slr_base_score"]),
                rebate_exp_pos=int(slr_e.get("exposure_pos", 1)),
                rebate_is_new=bool(slr_e.get("is_new", False)),
                slr_win_start=str(slr_e["window_start"]),
                slr_win_end=str(slr_e["window_end"]),
                slr_meta=dict(slr_e.get("extra_meta", {})),
            )
        )
    return slr_out
