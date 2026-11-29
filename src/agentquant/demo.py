"""Composition for the synthetic fixture and built-in strategies."""

import argparse
from functools import cache
from importlib.resources import files
from pathlib import Path

from pydantic import ValidationError

from .contracts import EvaluationResult, RunSpec, StrategyParameters
from .demo_catalog import DATASET_RULES, EXECUTION_DATASET_ID, EXECUTION_RULES_VERSION, RULES_VERSION
from .evaluator import Dataset, EvaluationError, Rules, evaluate
from .sdk import Decision, Keep, Snapshot, StrategyContext, Target, Weight

RULES = Rules(
    version=RULES_VERSION, initial_cash="100000.00", fee_bps=2, lot_size=100,
    execution_model="legacy_next_open_sequential",
)
EXECUTION_RULES = Rules(
    version=EXECUTION_RULES_VERSION, initial_cash="100000.00", fee_bps=2, lot_size=100,
    min_commission="5.00", sell_tax_bps=5, max_participation_bps=1000,
)
RULESETS = {RULES.version: RULES, EXECUTION_RULES.version: EXECUTION_RULES}


class CashStrategy:
    def __init__(self, parameters: StrategyParameters | None = None) -> None:
        self.parameters = parameters or StrategyParameters()
        self.day_count = 0

    def initialize(self, context: StrategyContext) -> None:
        pass

    def on_day(self, snapshot: Snapshot) -> Decision:
        return Keep()


class FactorRankStrategy(CashStrategy):
    def on_day(self, snapshot: Snapshot) -> Decision:
        self.day_count += 1
        if (self.day_count - 1) % self.parameters.rebalance_days:
            return Keep()
        ranked = {
            row.asset_id: row.values[self.parameters.factor]
            for row in snapshot.factors
            if row.asset_id in snapshot.eligible_assets and row.values.get(self.parameters.factor) is not None
        }
        if not ranked:
            return Keep()
        selected = sorted(ranked, key=lambda asset: ranked[asset], reverse=not self.parameters.ascending)[:self.parameters.top_k]
        allocation = self.parameters.exposure_bps // len(selected)
        return Target(weights=tuple(Weight(asset_id=asset, weight_bps=allocation) for asset in selected))


class BuyHoldStrategy(CashStrategy):
    def initialize(self, context: StrategyContext) -> None:
        self.asset_id: str | None = None

    def on_day(self, snapshot: Snapshot) -> Decision:
        if snapshot.positions:
            return Keep()
        if self.asset_id is None:
            self.asset_id = next(iter(snapshot.eligible_assets), None)
        if self.asset_id not in snapshot.eligible_assets:
            return Keep()
        return Target(weights=(Weight(asset_id=self.asset_id, weight_bps=self.parameters.exposure_bps),))


BASELINES = {"cash": CashStrategy, "buy-hold": BuyHoldStrategy, "factor-rank": FactorRankStrategy}


@cache
def load_dataset(dataset_id: str) -> Dataset:
    if dataset_id not in DATASET_RULES:
        raise EvaluationError("DATA_INVALID", "未知样例数据版本")
    try:
        dataset = Dataset.model_validate_json(files("agentquant").joinpath(f"{dataset_id}.json").read_bytes())
    except (OSError, ValidationError) as error:
        raise EvaluationError("DATA_INVALID", "样例数据读取或校验失败") from error
    if dataset.id != dataset_id:
        raise EvaluationError("DATA_INVALID", "数据文件 ID 与运行清单不一致")
    return dataset


def run(spec: RunSpec) -> EvaluationResult:
    if DATASET_RULES.get(spec.dataset_id) != spec.rules_version:
        raise EvaluationError("RULES_INVALID", "数据与规则版本不匹配")
    if spec.baseline_id not in BASELINES:
        raise EvaluationError("STRATEGY_ERROR", "未知内置策略")
    return evaluate(
        load_dataset(spec.dataset_id), BASELINES[spec.baseline_id](spec.parameters),
        RULESETS[spec.rules_version], spec.seed,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a bundled AgentQuant baseline.")
    parser.add_argument("--baseline", choices=tuple(BASELINES), default="factor-rank")
    parser.add_argument("--dataset", choices=tuple(DATASET_RULES), default=EXECUTION_DATASET_ID)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output", type=Path, help="Write the full result as JSON.")
    args = parser.parse_args()
    result = evaluate(
        load_dataset(args.dataset), BASELINES[args.baseline](),
        RULESETS[DATASET_RULES[args.dataset]], args.seed,
    )
    encoded = result.model_dump_json(indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
