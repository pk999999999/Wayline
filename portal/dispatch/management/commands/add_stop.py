from django.core.management.base import BaseCommand, CommandError

from dispatch.models import Stop, Workspace


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("workspace")
        parser.add_argument("name")
        parser.add_argument("latitude", type=float)
        parser.add_argument("longitude", type=float)
    def handle(self, workspace, name, latitude, longitude, **options):
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise CommandError("Coordinates out of range.")
        org = Workspace.objects.get(name=workspace)
        Stop.objects.update_or_create(workspace=org, name=name, defaults={"latitude":latitude,"longitude":longitude})
        self.stdout.write("Stop saved.")
