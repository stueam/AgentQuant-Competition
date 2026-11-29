from .contracts import Catalog, CatalogEntry

DATASET_ID = "synthetic-v1"
RULES_VERSION = "demo-v1"
EXECUTION_DATASET_ID = "synthetic-execution-v1"
EXECUTION_RULES_VERSION = "daily-demo-v1"
DATASET_RULES = {DATASET_ID: RULES_VERSION, EXECUTION_DATASET_ID: EXECUTION_RULES_VERSION}
VALIDATION_DATASET_ID = "competition-validation-v1"
TEST_DATASET_ID = "competition-test-v1"
TRAINING_DATASET_ID = "competition-training-v1"
DATASET_RULES.update({VALIDATION_DATASET_ID: EXECUTION_RULES_VERSION, TEST_DATASET_ID: EXECUTION_RULES_VERSION})
DATASET_RULES[TRAINING_DATASET_ID] = EXECUTION_RULES_VERSION
CATALOG = Catalog(
    datasets=(
        CatalogEntry(id=DATASET_ID, name="原始人工样例 · 4 个交易日"),
        CatalogEntry(id=EXECUTION_DATASET_ID, name="成交边界人工样例 · 7 个交易日"),
    ),
    baselines=(
        CatalogEntry(id="cash", name="维持空仓"),
        CatalogEntry(id="buy-hold", name="买入持有 · 首个可选标的半仓"),
        CatalogEntry(id="factor-rank", name="因子排序 · 单股半仓"),
    ),
)
