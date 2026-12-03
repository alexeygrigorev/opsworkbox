"""Generate due tasks from the persistent database once a minute."""

import os
import time

import django


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()

    from django.db import close_old_connections
    from work.recurrence import generate_due_tasks

    while True:
        close_old_connections()
        count = generate_due_tasks()
        if count:
            print(f"Generated {count} recurring task(s).")
        time.sleep(60)


if __name__ == "__main__":
    main()
