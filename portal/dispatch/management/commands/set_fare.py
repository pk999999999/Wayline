from django.core.management.base import BaseCommand, CommandError

from dispatch.models import Fare, Workspace


class Command(BaseCommand):
    help = "Set one directional, fixed INR fare for a workspace."

    def add_arguments(self, parser):
        for name in ("workspace", "pickup", "destination", "category"):
            parser.add_argument(name)
        parser.add_argument("rupees", type=int)

    def handle(self, workspace, pickup, destination, category, rupees, **options):
        pickup, destination, category = pickup.strip(), destination.strip(), category.strip()
        if (
            not 1 <= rupees <= 1000000
            or not 1 <= len(category) <= 32
            or pickup.casefold() == destination.casefold()
            or any(not 3 <= len(s) <= 180 for s in (pickup, destination))
        ):
            raise CommandError("Check route names, category and INR amount.")
        org = Workspace.objects.get(name=workspace)
        Fare.objects.update_or_create(
            workspace=org,
            pickup=pickup,
            destination=destination,
            category=category,
            defaults={"rupees": rupees},
        )
        self.stdout.write("Fare saved.")
