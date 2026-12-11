# Backup and restore plan

## Goal

Provide a simple, portable backup that works with PostgreSQL and SQLite. A
backup can restore into the same database engine or move data between them.

This document tracks the portable backup implementation and the remaining
deployment verification.

## Where to restart

**Implemented:** portable backup creation and destructive restore through the
command line and the superuser-only Django admin page, automatic pre-restore
recovery backups, interrupted-restore recovery, and coordination of requests
and Celery tasks.

**Verified:** focused SQLite and PostgreSQL tests, both cross-database restore
directions, and admin upload and restore with a real Celery worker. The final
production images and deployment configuration still need an end-to-end smoke
test before release.

## Scope

- Create backups manually from the command line or the Django admin panel.
- Save backups as ZIP files in a persistent backup directory accessible to
  external tools such as Restic.
- Let a superuser download a backup or upload one to restore it.
- Replace the entire destination's application data on restore, not just one
  user's data.
- Do not add a built-in backup schedule. Operators can schedule the command
  externally, for example with cron.

## Backup contents

Use the same versioned archive format for both database engines:

- Portable application records, including users, permissions, wine collections,
  storage and history.
- Uploaded images and other application media.
- A manifest with the archive format, creation time, application version and
  migration information.

Do not include environment files, deployment configuration, secret keys,
Redis queues or active sessions. Operators must configure the destination
separately. Document that pending tasks are not transferred and that users
will need to log in again.

The archive contains sensitive data, including password hashes and possibly
third-party account information. Keep it private; do not serve it as a static
or media file.

## Django admin

Add a custom page within the existing Django admin, for example
`/admin/backups/`. Only superusers can access any backup action; being a staff
user alone is not sufficient.

In Django admin, open **Manage backups**. A superuser can start a backup, see
its status, download completed ZIP files, and upload a ZIP for inspection.
Inspection runs in the worker and checks the archive structure and checksums,
application version and migrations. It does not validate the database contents
or restore data. A compatible upload is kept privately until restored or
discarded. Select **Restore this backup**, review the warning, and explicitly
confirm to start the restore. A recovery ZIP is created automatically first.
The worker must be running; a job can remain queued if the worker or broker is
unavailable. The page keeps operation records on the shared coordination
storage and reports a running job as interrupted if its worker exits. Check
worker logs for errors.

The read-only status endpoint remains available during backup for a logged-in
superuser using Django's default database-backed sessions. During and after
restore, the initiating page can poll its own job using a short-lived,
session-cookie-bound token, even after restored sessions are cleared. Other
application pages remain unavailable during maintenance. Refresh after a
backup completes to see the new file.

Before restoring, display an explicit confirmation that **all existing users,
data and uploads on the destination will be replaced**. The restored users
and permissions take effect, so the current administrator may need to log in
using an account from the backup.

Use CSRF protection, explicit authorization checks for every operation, and
an auditable record of who initiated each operation and whether it succeeded.
Do not log archive contents or credentials.

## Command line

The backup command is available after building an image containing this branch
and recreating the application processes:

```sh
docker compose -f docker-compose.prod.yml exec web python manage.py backup create
```

Restore a trusted ZIP that is accessible inside the container (for example,
copy it into the persistent backup directory first). This **replaces all
destination users, data and media**:

```sh
docker compose -f docker-compose.prod.yml exec web python manage.py backup restore /home/app/backups/your-backup.zip --yes
```

Both entry points use the same validation, maintenance and recovery
safeguards. For an external scheduler, use `docker compose exec -T` for
`backup create` so it does not require an interactive terminal.

Backup creation temporarily returns HTTP 503 for normal requests and waits for
active tasks and requests to finish. The admin backup status endpoint remains
available to authenticated superusers. The default wait is 120 seconds; use
`--timeout` to change it for the command-line backup. Do not run external
database or media writers during a backup.

If a backup process is interrupted, maintenance can remain active. Run
`python manage.py backup status` in the same container to find its operation
ID. After confirming the backup is no longer running, run
`python manage.py backup recover --operation-id <id>` in that container.
Recovery refuses an active operation. An interrupted backup may leave a
private `.backup-work-*` directory; inspect it before removing it.

If a restore fails or is interrupted, maintenance may remain active. Check
`backup status` for its operation ID and confirm the worker or command that
started it has stopped. Then run
`python manage.py backup recover --operation-id <id> --yes` in the same
deployment. This rolls back the destination from the automatic recovery ZIP
(or clears a restore interrupted before replacement began). If rollback fails,
maintenance remains active; resolve the error and retry. Keep the recovery ZIP
and restore journal until recovery succeeds.

Uploads for inspection are staged privately in the backup directory. A
compatible inspected upload remains there until restored or explicitly
discarded; failed or incompatible inspections remove it. An interrupted upload
or inspection can leave an `.inspection-upload-*` or `.inspection-<id>.zip`
file; confirm it is no longer in use before removing it. Allow disk space for
the upload, extracted data, recovery ZIP and temporary database fixture. The
compressed upload limit is 10 GiB plus 256 MiB of ZIP overhead. Uploads close
to that limit have not been tested; deployment and proxy timeouts may need
adjustment for large files.

## Storage and deployment

- Use a configurable, persistent backup directory outside the media and static
  directories. Explain how to expose it to a host backup tool.
- The PostgreSQL deployment needs persistent storage accessible to the process
  creating the archive and access to its existing media volume.
- The production Compose file mounts a Docker-managed `backup_volume` at
  `/home/app/backups` for the web, Celery worker and Beat. The worker needs
  writable media for restore.
  Recreate the web, worker and Beat after updating their image and Compose
  configuration. Restic must be given access to the backup volume.
- Before enabling `BACKUP_COORDINATION_DIR`, configure the same shared,
  lock-capable directory in every web, Celery worker and Beat process. It is disabled
  by default outside those deployment configurations; enabling it on only some
  processes does not make backups safe. Update and recreate all web and worker
  processes together before relying on backups or restores. Stop any external
  database or media writers separately. Tasks queued against the old state are
  discarded after restore; Redis queues are not included in the ZIP.
- Preserve existing deployments: introduce any new mount or setting without
  changing how their existing database and media are stored. Clearly report
  missing configuration or insufficient permissions.
- Publish only complete ZIP files; clean up incomplete temporary files. Do not
  silently delete old backups. Document disk-space requirements and that users
  must manage retention and off-host copies.
- Current archive limits are 100,000 entries and 10 GiB uncompressed. The
  database fixture and ZIP both require temporary space during backup.
- The existing deployment entrypoints bootstrap the configured `ADMIN_USER` if
  that username is absent on restart. Review the destination's bootstrap
  credentials when moving to a backup with different users.

## Consistency and maintenance

Briefly pause application changes during backup so database records and
uploaded files represent the same state. Restore also requires maintenance
mode.

- Coordinate all web processes and Celery workers, including requests and tasks
  already running. Prevent new writes and wait for active writes to finish
  before taking the snapshot or restoring.
- Use a shared, durable maintenance/operation lock with timeouts and a recovery
  procedure for interrupted operations. All web and worker processes must use
  the same shared, lock-capable directory. Concurrent backup and restore
  attempts must not overlap.
- Keep admin status available without relying on an ordinary request remaining
  open. Backup status checks the superuser's database-backed session; the
  initiating restore page uses a signed, session-cookie-bound status token.
- Fail safely if the application cannot establish a consistent state. External
  database or media writers must also be stopped by the operator.
- Do not require mounting the Docker socket into the application to control
  containers.

## Restore safety and portability

1. Validate the archive format, manifest, size, content and migration
   compatibility before modifying the destination. Initially require matching
   application versions and migrations.
2. Reject unsafe paths, symlinks, duplicate or unexpected entries, and
   oversized or corrupt archives. Extract only into a private staging area.
3. Create a recovery backup of the current destination automatically before
   replacement, and stop if it fails.
4. Stage and verify the imported database data and media before replacement.
   Handle PostgreSQL and SQLite differences, including IDs, foreign keys and
   sequences. Review the existing migration script and fixture-import logic
   for reuse, but do not assume their current destructive import is safe for
   an online restore.
5. Coordinate database and media replacement, record progress durably, and
   provide a tested recovery procedure for errors, restarts or power loss.
   Database and filesystem changes are not automatically one atomic operation.
   Prevent queued or waiting tasks from the previous destination state from
   executing against restored data before maintenance mode is lifted.
6. Report success or failure clearly and leave maintenance mode only when the
   deployment is in a known safe state.

## Implementation and verification

Before release, build and smoke-test both final production images with their
actual Compose wiring, including an admin restore and interrupted recovery.
Verify available disk space and permissions, proxy limits for large uploads,
and off-host backup and retention procedures. Review these operational
instructions for the published setup documentation. The final image build
could not be verified in the current environment: the shared Docker VM has
only about 553 MiB free, and an earlier build failed for lack of space.
