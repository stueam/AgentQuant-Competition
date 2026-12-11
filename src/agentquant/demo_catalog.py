from importlib.resources import files

from .contracts import Catalog, CatalogEntry

DATASET_ID = "synthetic-v1"
YEAR_DATASET_ID = "synthetic-year-v1"
OFFICIAL_DATASET_ID = "synthetic-official-v1"
RULES_VERSION = "demo-v1"
CATALOG = Catalog(
    datasets=(CatalogEntry(id=DATASET_ID, name="人工样例 · 4 个交易日"), CatalogEntry(id=YEAR_DATASET_ID, name="人工演示行情 · 一年")),
    baselines=(
        CatalogEntry(id="cash", name="维持空仓"),
        CatalogEntry(id="factor-rank", name="因子排序 · 单股半仓"),
        CatalogEntry(id="buy-and-hold", name="买入持有 · 单股半仓"),
    ),
)


DATASETS = {
    DATASET_ID: "synthetic-v1.json",
    OFFICIAL_DATASET_ID: "synthetic-official-v1.json",
    YEAR_DATASET_ID: None,
}


def dataset_bytes(dataset_id: str) -> bytes:
    if dataset_id == YEAR_DATASET_ID:
        from .preview_data import year_dataset_bytes
        return year_dataset_bytes()
    return files("agentquant").joinpath(DATASETS[dataset_id]).read_bytes()
