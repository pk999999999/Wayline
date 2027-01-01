from getpass import getpass

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import (
    CommonPasswordValidator,
    MinimumLengthValidator,
    validate_password,
)
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from dispatch.models import Member, Workspace


class Command(BaseCommand):
    help = "Create a user in a managed workspace."

    def add_arguments(self, parser):
        parser.add_argument("workspace")
        parser.add_argument("username")
        parser.add_argument("--dispatcher", action="store_true")
        parser.add_argument("--vehicle", default="")
        parser.add_argument("--plate", default="")
        parser.add_argument("--service-class", default="")

    @transaction.atomic
    def handle(self, workspace, username, dispatcher, **options):
        vehicle = options["vehicle"].strip()
        plate = options["plate"].strip().upper()
        category = options["service_class"].strip()
        if category and (not vehicle or len(category) > 32):
            raise CommandError("A service class requires a vehicle and at most 32 characters.")
        if (
            bool(vehicle) != bool(plate)
            or (vehicle and dispatcher)
            or len(vehicle) > 80
            or len(plate) > 20
        ):
            raise CommandError(
                "Drivers require both a vehicle and plate and a separate dispatcher account."
            )
        if User.objects.filter(username=username).exists():
            raise CommandError("Username already exists.")
        password = getpass("New member password: ")
        validate_password(
            password, password_validators=[MinimumLengthValidator(12), CommonPasswordValidator()]
        )
        org, _ = Workspace.objects.get_or_create(name=workspace)
        user = User.objects.create_user(username=username, password=password)
        Member.objects.create(
            workspace=org,
            user=user,
            dispatcher=dispatcher,
            vehicle=vehicle,
            plate=plate,
            service_class=category,
        )
        self.stdout.write(f"Member created in workspace {org.pk}.")
