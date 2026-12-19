"""Published factor packages and private, content-addressed evaluation inputs."""

import argparse
import os
import re
import tempfile
from collections.abc import Iterator
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints, ValidationError, model_validator

from .contracts import Identifier, Title
from .demo_catalog import DATASET_ID, OFFICIAL_DATASET_ID, DATASETS, dataset_bytes
from .evaluator import Dataset, MarketDataError
from .sdk import Contract, FactorValue

DatasetId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Partition = Literal["training", "validation", "official"]


class FactorColumn(Contract):
    unit: str
    missing: Literal["null"] = "null"
    data_type: Literal["number"] = "number"


class PublishedFactorRow(Contract):
    trading_date: date
    asset_id: Identifier
    available_at: AwareDatetime
    values: dict[str, FactorValue]


class FactorPackage(Contract):
    schema_version: Literal["1"] = "1"
    id: DatasetId
    columns: dict[str, FactorColumn]
    trading_dates: tuple[date, ...]
    rows: tuple[PublishedFactorRow, ...]

    @model_validator(mode="after")
    def check_rows(self) -> "FactorPackage":
        keys = {(row.trading_date, row.asset_id) for row in self.rows}
        if len(keys) != len(self.rows):
            raise ValueError("duplicate public factor keys")
        if tuple(sorted(set(self.trading_dates))) != self.trading_dates:
            raise ValueError("public trading dates must be unique and in order")
        if not {row.trading_date for row in self.rows} <= set(self.trading_dates):
            raise ValueError("public factor date is outside the trading calendar")
        if any(row.values.keys() - self.columns.keys() for row in self.rows):
            raise ValueError("unknown public factor column")
        return self


class SourceBatch(Contract):
    id: Title
    arrived_at: AwareDatetime
    supplied_at: AwareDatetime | None = None
    expected_at: AwareDatetime | None = None
    sha256: Digest


class QualityReport(Contract):
    dataset_id: DatasetId
    status: Literal["passed"]
    checks: Annotated[dict[str, bool], Field(min_length=1)]

    @model_validator(mode="after")
    def check_passed(self) -> "QualityReport":
        if not all(self.checks.values()):
            raise ValueError("every declared check must pass")
        return self


class DatasetManifest(Contract):
    id: DatasetId
    name: Title
    partition: Partition
    schema_version: Literal["1", "3"] = "1"
    source: str
    availability_policy: str
    source_batches: Annotated[tuple[SourceBatch, ...], Field(min_length=1)]
    trading_dates: Annotated[tuple[date, ...], Field(min_length=1)]
    column_dictionary: dict[str, FactorColumn]
    evaluation_sha256: Digest | None = None
    public_sha256: Digest | None = None
    quality_report_sha256: Digest
    eligible_teams: tuple[str, ...] | None = None

    @model_validator(mode="after")
    def check_partition(self) -> "DatasetManifest":
        if tuple(sorted(set(self.trading_dates))) != self.trading_dates:
            raise ValueError("trading dates must be unique and in order")
        if len({batch.id for batch in self.source_batches}) != len(self.source_batches):
            raise ValueError("duplicate source batch IDs")
        if self.id in {DATASET_ID, OFFICIAL_DATASET_ID}:
            raise ValueError("reserved demo dataset ID")
        if (self.partition == "official") == (self.public_sha256 is not None):
            raise ValueError("only training and validation packages are downloadable")
        if self.partition != "training" and self.evaluation_sha256 is None:
            raise ValueError("validation and official datasets require private evaluation snapshots")
        return self

    def permits(self, team: str) -> bool:
        return bool(team and (self.eligible_teams is None or team in self.eligible_teams))


def registry_root() -> Path:
    return Path(os.environ.get("AGENTQUANT_DATA_ROOT", ".agentquant/datasets"))


def load_manifest(dataset_id: str) -> DatasetManifest | None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", dataset_id):
        return None
    path = registry_root() / "manifests" / f"{dataset_id}.json"
    try:
        manifest = DatasetManifest.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValidationError) as error:
        raise MarketDataError(f"invalid manifest for {dataset_id}") from error
    if manifest.id != dataset_id:
        raise MarketDataError("manifest ID differs from its registered dataset ID")
    return manifest


def registered_manifests() -> Iterator[DatasetManifest]:
    directory = registry_root() / "manifests"
    for path in sorted(directory.glob("*.json")):
        manifest = load_manifest(path.stem)
        if manifest is not None:
            yield manifest


def published_manifests(team: str) -> list[DatasetManifest]:
    return [
        manifest for manifest in registered_manifests()
        if manifest.partition in {"training", "validation"} and manifest.permits(team)
    ]

def read_object(checksum: str) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise MarketDataError("invalid dataset object digest")
    try:
        content = (registry_root() / "objects" / checksum).read_bytes()
    except OSError as error:
        raise MarketDataError("dataset object unavailable") from error
    if sha256(content).hexdigest() != checksum:
        raise MarketDataError("dataset object checksum does not match the manifest")
    return content


def evaluation_bytes(dataset_id: str, expected_sha256: str | None) -> bytes:
    if dataset_id in DATASETS:
        return dataset_bytes(dataset_id)
    manifest = load_manifest(dataset_id)
    if (manifest is None or expected_sha256 is None
            or manifest.evaluation_sha256 != expected_sha256):
        raise MarketDataError("registered dataset does not match the locked evaluation snapshot")
    return read_object(expected_sha256)


def demo_factor_package() -> FactorPackage:
    dataset = Dataset.model_validate_json(dataset_bytes(DATASET_ID))
    return FactorPackage(
        id=DATASET_ID, columns={"f001": FactorColumn(unit="dimensionless")},
        trading_dates=tuple(day.trading_date for day in dataset.days),
        rows=tuple(
            PublishedFactorRow(trading_date=day.trading_date, **row.model_dump())
            for day in dataset.days for row in day.factors
        ),
    )


def write_immutable(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as draft:
        draft.write(content)
        draft.flush()
        os.fsync(draft.fileno())
        try:
            os.link(draft.name, path)
        except FileExistsError:
            if path.read_bytes() != content:
                raise ValueError(f"published {path.name} is immutable") from None


def verify_validation_factors(package: FactorPackage, dataset: Dataset) -> None:
    published = {(row.trading_date, row.asset_id): row for row in package.rows}
    for day in dataset.days:
        for row in day.factors:
            public_row = published.pop((day.trading_date, row.asset_id), None)
            values = {column: value for column, value in row.values.items() if column in package.columns}
            if public_row is None or public_row.available_at != row.available_at or public_row.values != values:
                raise ValueError(f"validation factors differ for {day.trading_date} / {row.asset_id}")
    if published:
        raise ValueError("validation factor package contains rows absent from the evaluation snapshot")


def _validated_package(manifest: DatasetManifest, public: bytes) -> FactorPackage:
    package = FactorPackage.model_validate_json(public)
    if package.id != manifest.id or package.columns != manifest.column_dictionary:
        raise ValueError("public data does not match the manifest")
    if package.trading_dates != manifest.trading_dates:
        raise ValueError("public trading-date coverage differs from the manifest")
    return package


def _validated_snapshot(manifest: DatasetManifest, evaluation: bytes) -> Dataset:
    dataset = Dataset.model_validate_json(evaluation)
    if dataset.id != manifest.id or dataset.schema_version != manifest.schema_version:
        raise ValueError("private snapshot does not match the manifest")
    if tuple(day.trading_date for day in dataset.days) != manifest.trading_dates:
        raise ValueError("private trading-date coverage differs from the manifest")
    if dataset.factor_columns != frozenset(manifest.column_dictionary):
        raise ValueError("private factor allowlist differs from the manifest")
    return dataset


def register_dataset(
    manifest: DatasetManifest, *, public: bytes | None, evaluation: bytes | None, quality_report: bytes,
) -> None:
    objects = (
        (manifest.public_sha256, public),
        (manifest.evaluation_sha256, evaluation),
        (manifest.quality_report_sha256, quality_report),
    )
    for checksum, content in objects:
        actual = sha256(content).hexdigest() if content is not None else None
        if actual != checksum:
            raise ValueError("artifact checksum differs from manifest")
    report = QualityReport.model_validate_json(quality_report)
    if report.dataset_id != manifest.id:
        raise ValueError("quality report dataset ID differs from the manifest")
    package = _validated_package(manifest, public) if public is not None else None
    if evaluation is not None:
        dataset = _validated_snapshot(manifest, evaluation)
        if package is not None and manifest.partition == "validation":
            verify_validation_factors(package, dataset)
    root = registry_root()
    for checksum, content in objects:
        if checksum is not None and content is not None:
            write_immutable(root / "objects" / checksum, content)
    write_immutable(root / "manifests" / f"{manifest.id}.json", manifest.model_dump_json().encode())


def main() -> None:
    parser = argparse.ArgumentParser(description="Register an approved, versioned data work package.")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--public", type=Path)
    parser.add_argument("--evaluation", type=Path)
    parser.add_argument("--quality-report", required=True, type=Path)
    args = parser.parse_args()
    register_dataset(
        DatasetManifest.model_validate_json(args.manifest.read_bytes()),
        public=args.public.read_bytes() if args.public else None,
        evaluation=args.evaluation.read_bytes() if args.evaluation else None,
        quality_report=args.quality_report.read_bytes(),
    )


if __name__ == "__main__":
    main()
