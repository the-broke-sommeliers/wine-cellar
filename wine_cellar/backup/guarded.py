import os
import sys

from django.conf import settings

from wine_cellar.backup.maintenance import wait_for_application_write


def main():
    command = sys.argv[1:]
    if not command:
        raise SystemExit("A command to guard is required")
    directory = settings.BACKUP_COORDINATION_DIR
    if not directory:
        os.execvp(command[0], command)
    with wait_for_application_write(directory) as writer_fd:
        os.set_inheritable(writer_fd, True)
        os.execvp(command[0], command)


if __name__ == "__main__":
    raise SystemExit(main())
