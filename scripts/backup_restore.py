"""CLI for SQLite WAL backup and non-destructive restore (`docs/backend/storage_and_recovery.md`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from aegis.storage.backup import create_backup, restore_backup_non_destructive


def main() -> int:
    parser = argparse.ArgumentParser(description="Project AEGIS backup and non-destructive restore tool.")
    sub = parser.add_subparsers(dest="command", required=True)

    b_p = sub.add_parser("backup", help="Create online SQLite + artifact backup snapshot.")
    b_p.add_argument("--data-dir", required=True, help="Live AEGIS data directory containing aegis.db and artifacts/.")
    b_p.add_argument("--backup-dir", required=True, help="Destination backup directory.")

    r_p = sub.add_parser("restore", help="Restore snapshot cleanly without deleting existing user files.")
    r_p.add_argument("--backup-dir", required=True, help="Backup directory containing backup_manifest.json.")
    r_p.add_argument("--target-data-dir", required=True, help="Target data directory to restore into.")

    args = parser.parse_args()
    if args.command == "backup":
        data_root = Path(args.data_dir)
        out = create_backup(
            db_path=data_root / "aegis.db",
            artifacts_dir=data_root / "artifacts",
            backup_dir=args.backup_dir,
        )
        print(json.dumps(out, indent=2))
        return 0

    out = restore_backup_non_destructive(
        backup_dir=args.backup_dir,
        target_data_dir=args.target_data_dir,
    )
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
