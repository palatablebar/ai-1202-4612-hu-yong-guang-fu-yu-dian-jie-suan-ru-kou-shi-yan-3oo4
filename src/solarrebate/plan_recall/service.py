from typing import Sequence

from solarrebate.grid_query.contracts import TariffGuideParsedQuery
from solarrebate.tariff_catalog.contracts import TariffGuideCatalogItem
from solarrebate.eligibility_fence.contracts import TariffGuideVisibilitySnapshot
from solarrebate.plan_recall.contracts import TariffGuideRecallResult
from solarrebate.plan_recall.tariff_recall import slr_execute_recall


class TariffGuideRecallService:
    def retrieve_slr_candidates(
        self,
        slr_parsed: TariffGuideParsedQuery,
        tariff_plans: Sequence[TariffGuideCatalogItem],
        slr_vis: TariffGuideVisibilitySnapshot,
        slr_tzone: str = "",
        slr_bscale: float = 1.0,
        slr_sscale: float = 1.0,
    ) -> TariffGuideRecallResult:
        slr_vset = set(slr_vis.slr_visible_ids)
        slr_vitems = [it for it in tariff_plans if it.plan_id in slr_vset]
        return slr_execute_recall(
            slr_vis_items=slr_vitems,
            slr_qterms=slr_parsed.slr_terms,
            slr_tzone=slr_tzone,
            slr_all_masked=slr_vis.slr_all_masked,
            slr_mreason=slr_vis.slr_mask_reason,
            slr_bscale=slr_bscale,
            slr_sscale=slr_sscale,
        )
