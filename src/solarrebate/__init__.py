"""户用光伏余电结算入口实验后端服务包。"""

from solarrebate.db_store import SolarGridLedger, resolve_slr_db_path
from solarrebate.pipeline import RebateRouterPipeline
from solarrebate.seed_loader import load_slr_baseline_seed, load_slr_dirty_bundle

PACKAGE_NAME = "solarrebate"
SERVICE_TITLE = "户用光伏余电结算入口实验"
DEFAULT_PORT = 18251
DEFAULT_ENDPOINT = "/api/v1/rebates"
METRIC_FIELD = "settle_error_rate"
METRIC_UNIT = "ratio"
ALT_METRIC_UNIT = "pct"
ZONE_FIELD = "grid_county"
ARCHETYPE_MODE = "experiment"
RESULT_COLLECTION_KEY = "settlement_guides"


def describe_slr_package() -> dict[str, object]:
    """返回服务包元信息，便于自检与路由清单核对。"""
    return {
        "package": PACKAGE_NAME,
        "title": SERVICE_TITLE,
        "port": DEFAULT_PORT,
        "endpoint": DEFAULT_ENDPOINT,
        "metric": METRIC_FIELD,
        "unit": METRIC_UNIT,
        "zone_field": ZONE_FIELD,
        "mode": ARCHETYPE_MODE,
    }


__all__ = [
    "ARCHETYPE_MODE",
    "DEFAULT_ENDPOINT",
    "DEFAULT_PORT",
    "METRIC_FIELD",
    "METRIC_UNIT",
    "PACKAGE_NAME",
    "RESULT_COLLECTION_KEY",
    "SERVICE_TITLE",
    "ZONE_FIELD",
    "SolarGridLedger",
    "RebateRouterPipeline",
    "describe_slr_package",
    "load_slr_baseline_seed",
    "load_slr_dirty_bundle",
    "resolve_slr_db_path",
]
