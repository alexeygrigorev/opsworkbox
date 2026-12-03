from django.core.management.base import BaseCommand

from work.automatic_cards import generate_automatic_cards
from work.recurrence import generate_due_tasks


class Command(BaseCommand):
    help = "Create due tasks from active recurring schedules."

    def handle(self, *args, **options):
        created = generate_due_tasks()
        self.stdout.write(f"Created {created} recurring task(s).")
        cards = generate_automatic_cards()
        if cards:
            self.stdout.write(f"Created {cards} automatic card(s).")
