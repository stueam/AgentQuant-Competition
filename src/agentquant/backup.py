"""Create and verify evidence-bearing local database and dataset backups."""

import argparse
import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .datasets import DatasetManifest, read_object, registered_manifests, registry_root
from .jobs import local_database

INVENTORY = "SHA256SUMS"
DATABASE = "jobs.sqlite3"
ARTIFACT_PATH = re.compile(r"datasets/(manifests/[a-z0-9][a-z0-9_-]{0,63}\.json|objects/[0-9a-f]{64})")


def checksum(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def create_backup(destination: Path) -> None:
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    db_copy = destination / DATABASE
    with closing(read_only(local_database())) as source, closing(sqlite3.connect(db_copy)) as copy:
        source.backup(copy)
    db_copy.chmod(0o600)

    files = [db_copy]
    for manifest in registered_manifests():
        relative = Path("manifests") / f"{manifest.id}.json"
        target = destination / "datasets" / relative
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes((registry_root() / relative).read_bytes())
        files.append(target)
        for digest in (manifest.public_sha256, manifest.evaluation_sha256, manifest.quality_report_sha256):
            if digest is None:
                continue
            target = destination / "datasets" / "objects" / digest
            if not target.exists():
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                target.write_bytes(read_object(digest))
                files.append(target)

    inventory = destination / INVENTORY
    inventory.write_text("".join(
        f"{checksum(path)}  {path.relative_to(destination).as_posix()}\n" for path in sorted(files)
    ))
    verify_backup(destination)


def verify_backup(directory: Path) -> None:
    inventory = _read_inventory(directory)
    _verify_manifests(directory, inventory)
    _verify_database(directory, inventory)


def _read_inventory(directory: Path) -> dict[str, str]:
    inventory: dict[str, str] = {}
    for line in (directory / INVENTORY).read_text().splitlines():
        digest, separator, relative = line.partition("  ")
        if (not separator or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or (relative != DATABASE and not ARTIFACT_PATH.fullmatch(relative)) or relative in inventory):
            raise ValueError("invalid backup inventory")
        path = directory / relative
        if not path.resolve().is_relative_to(directory.resolve()) or checksum(path) != digest:
            raise ValueError(f"backup content failed verification: {relative}")
        inventory[relative] = digest
    if DATABASE not in inventory:
        raise ValueError("database missing from backup")
    return inventory


def _verify_manifests(directory: Path, inventory: dict[str, str]) -> None:
    for relative in inventory:
        if relative.startswith("datasets/manifests/"):
            manifest = DatasetManifest.model_validate_json((directory / relative).read_bytes())
            if relative != f"datasets/manifests/{manifest.id}.json":
                raise ValueError("dataset manifest ID does not match backup path")
            for expected in (manifest.public_sha256, manifest.evaluation_sha256, manifest.quality_report_sha256):
                if expected is not None and inventory.get(f"datasets/objects/{expected}") != expected:
                    raise ValueError(f"dataset artifact missing or altered: {manifest.id}")


def _verify_database(directory: Path, inventory: dict[str, str]) -> None:
    with closing(read_only(directory / DATABASE)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("database backup failed integrity checks")
        for version, digest in db.execute(
            """SELECT json_extract(spec, '$.dataset_id'), json_extract(spec, '$.dataset_sha256') FROM runs
               WHERE json_extract(spec, '$.dataset_id') NOT IN ('synthetic-v1', 'synthetic-official-v1')""",
        ):
            if not digest or inventory.get(f"datasets/objects/{digest}") != digest:
                raise ValueError(f"dataset referenced by a run is missing from backup: {version}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or verify a local AgentQuant backup.")
    parser.add_argument("operation", choices=("create", "verify"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    action = create_backup if args.operation == "create" else verify_backup
    action(args.directory)
    print("Backup verified.")


if __name__ == "__main__":
    main()
