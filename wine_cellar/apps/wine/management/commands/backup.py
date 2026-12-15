import json
import math

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from wine_cellar.backup.maintenance import (
    MaintenanceError,
    get_maintenance_state,
    recover_interrupted_operation,
)
from wine_cellar.backup.restore import recover_restore, restore_backup
from wine_cellar.backup.service import configured_directory, create_backup


class Command(BaseCommand):
    help = "Create, restore, or recover a portable backup."

    def add_arguments(self, parser):
        parser.add_argument(
            "action", choices=["create", "restore", "status", "recover"]
        )
        parser.add_argument("archive", nargs="?", help="ZIP file to restore.")
        parser.add_argument(
            "--yes", action="store_true", help="Confirm replacement of current data."
        )
        parser.add_argument(
            "--timeout",
            type=float,
            default=120,
            help="Seconds to wait for active writes to finish (default: 120).",
        )
        parser.add_argument(
            "--operation-id",
            help="The operation ID shown by 'backup status'; required for recovery.",
        )

    def handle(self, *args, **options):
        timeout = options["timeout"]
        if not math.isfinite(timeout) or timeout < 0:
            raise CommandError("Timeout must be finite and nonnegative")
        try:
            if options["action"] != "restore" and options["archive"]:
                raise CommandError("An archive is only valid for restore")
            if options["action"] == "restore":
                if not options["archive"] or not options["yes"]:
                    raise CommandError(
                        "Restore requires an archive and --yes to replace current data"
                    )
                if options["operation_id"]:
                    raise CommandError("--operation-id is only valid for recovery")
                recovery = restore_backup(options["archive"], timeout=timeout)
                self.stdout.write(f"Restore complete. Recovery backup: {recovery}")
                return
            if options["action"] == "create":
                if options["operation_id"]:
                    raise CommandError("--operation-id is only valid for recovery")
                self.stdout.write(str(create_backup(timeout=timeout)))
                return

            directory = configured_directory("BACKUP_COORDINATION_DIR")
            state = get_maintenance_state(directory)
            if options["action"] == "status":
                if options["operation_id"]:
                    raise CommandError("--operation-id is only valid for recovery")
                self.stdout.write(
                    json.dumps(state, sort_keys=True)
                    if state is not None
                    else "No maintenance operation."
                )
                return
            if not options["operation_id"]:
                raise CommandError(
                    "Recovery requires --operation-id from backup status"
                )
            if state is None:
                raise CommandError("There is no interrupted backup to recover")
            if state["operation"] == "restore":
                if not options["yes"]:
                    raise CommandError(
                        "Restore recovery requires --yes to replace current data"
                    )
                recover_restore(options["operation_id"])
                self.stdout.write("Interrupted restore rolled back.")
            else:
                recover_interrupted_operation(directory, options["operation_id"])
                self.stdout.write("Interrupted backup cleared.")
        except (ValueError, MaintenanceError, DatabaseError, OSError) as exc:
            raise CommandError(f"Backup failed: {exc}") from exc
