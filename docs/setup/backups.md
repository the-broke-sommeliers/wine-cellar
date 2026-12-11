# Backups

It is recommended to make periodic backups and ideally also before major version upgrades.

## Portable ZIP backups

A superuser can open **Manage backups** in Django admin to create and download
a ZIP, or upload and inspect one before confirming a restore. The Celery worker
must be running. Restoring replaces **all users, application data and media**.
Users must sign in again using accounts from the backup.

Alternatively, create a ZIP from the command line:

```sh
docker compose -f docker-compose.prod.yml exec -T web python manage.py backup create
```

Backups are stored in the `backup_volume` Docker volume at
`/home/app/backups`. Protect them: they include password hashes and other
private information. Arrange retention and off-host copies separately; for
example, give Restic access to this volume. Configuration, Redis queues and
sessions are not included. Pending tasks from before a restore are discarded.

To restore a trusted ZIP, first place it in the backup volume and then run:

```sh
docker compose -f docker-compose.prod.yml exec web python manage.py backup restore /home/app/backups/your-backup.zip --yes
```

The application version and migrations must match. A recovery ZIP is created
automatically before replacement. Backups and restores temporarily block
application requests and tasks; stop external database and media writers too.
Ensure the web, worker and Beat services share the configured coordination
volume and have been recreated with the updated image and Compose file.

If a restore is interrupted, first confirm the worker or command is no longer
running. Find the operation ID with `python manage.py backup status` in the
web container, then run `python manage.py backup recover --operation-id <id>
--yes` there to roll back. Maintenance remains active if recovery fails; fix
the error and retry. Keep the recovery ZIP until recovery succeeds.

The existing database and media backup procedure remains available below.

## Backup

### Database Backup
To create a backup of your database you can run the following command

???+ Info 
    Either the whole compose or at least the `db` container must be up and running to be able to use `exec`.

=== "Docker"
    ```sh
    docker compose -f docker-compose.prod.yml exec db pg_dump -U django -d django > wine-cellar-postgres-backup-$(date +%F).sql
    ```

=== "Podman"
    ```sh
    podman-compose -f docker-compose.prod.yml exec db pg_dump -U django -d django > wine-cellar-postgres-backup-$(date +%F).sql
    ```



### Media Backup
To backup the user uploaded media the easiest way is to just make a backup or copy of the volume. In a default configuration the
path should be

=== "Docker"
    ```sh
    /var/lib/docker/volumes/wine-cellar_media_volume/_data
    ```

=== "Podman"
    ```sh
    /var/lib/containers/storage/volumes/wine-cellar_media_volume/_data/
    ```

If that path doesn't exist you can use the `inspect` command to find the correct one:

=== "Docker"
    ```sh
    docker volume inspect wine-cellar_media_volume      
    ```

=== "Podman"
    ```sh
    podman volume inspect wine-cellar_media_volume      
    ```

## Restore

Before attempting to restore make sure your database backup is valid. To do so open the `sql` file and check that it starts with something similar to:

```sql
--
-- PostgreSQL database dump
--

-- Dumped from database version 16.11 (Debian 16.11-1.pgdg13+1)
-- Dumped by pg_dump version 16.11 (Debian 16.11-1.pgdg13+1)
```

### Restore Database

#### Stop Containers
We only want the db container to run for this step.

=== "Docker"
    ```sh
    docker compose -f docker-compose.prod.yml down
    docker compose -f docker-compose.prod.yml up -d db
    ```

=== "Podman"
    ```sh
    podman-compose -f docker-compose.prod.yml down 
    podman-compose -f docker-compose.prod.yml up -d db
    ```

#### Recreate empty database

=== "Docker"
    ```sh
    docker compose -f docker-compose.prod.yml exec db psql -U django -d postgres -c "DROP DATABASE django;"
    docker compose -f docker-compose.prod.yml exec db psql -U django -d postgres -c "CREATE DATABASE django;"
    ```

=== "Podman"
    ```sh
    podman-compose -f docker-compose.prod.yml exec db psql -U django -d postgres -c "DROP DATABASE django;"
    podman-compose -f docker-compose.prod.yml exec db psql -U django -d postgres -c "CREATE DATABASE django;"
    ```

#### Restore database

=== "Docker"
    ```sh
    docker compose -f docker-compose.prod.yml exec -T db psql -U django -d django < wine-cellar-postgres-backup-<date>.sql
    ```

=== "Podman"
    ```sh
    podman-compose -f docker-compose.prod.yml exec -T db psql -U django -d django < wine-cellar-postgres-backup-<date>.sql
    ```

### Restore Media Folder
Copy the backup of the media folder to the media volume. Make sure the folder has the correct permissions.

### Restart

=== "Docker"
    ```sh
    docker compose -f docker-compose.prod.yml down
    docker compose -f docker-compose.prod.yml up -d
    ```

=== "Podman"
    ```sh
    podman-compose -f docker-compose.prod.yml down 
    podman-compose -f docker-compose.prod.yml up -d
    ```