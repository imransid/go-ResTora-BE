# tenants/management/commands/issue_terminal.py
"""Issue an API token for a POS terminal.

Examples
--------
Bootstrap everything in one shot (creates Company + Restaurant + Terminal):

    python manage.py issue_terminal \\
        --company "KFC Corporation" --company-slug kfc \\
        --restaurant "Marina" --restaurant-slug kfc-marina \\
        --name "Front Counter"

Add a terminal to an existing restaurant:

    python manage.py issue_terminal --restaurant-slug kfc-marina --name "Bar"
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from tenants.models import Company, Restaurant, Terminal


class Command(BaseCommand):
    help = "Issue a new API token for a POS terminal"

    def add_arguments(self, parser):
        # Restaurant lookup (the one required field). If the restaurant slug
        # exists, we use it. If not, --restaurant + --company are also needed
        # so we can create it.
        parser.add_argument(
            "--restaurant-slug", required=True,
            help="Slug of the restaurant (e.g. 'kfc-marina'). Created if missing.",
        )
        parser.add_argument(
            "--restaurant",
            help="Display name (only used when creating a new restaurant).",
        )
        parser.add_argument(
            "--company-slug",
            help="Slug of the company (only used when creating a new restaurant).",
        )
        parser.add_argument(
            "--company",
            help="Company display name (only used when creating a new company).",
        )
        parser.add_argument(
            "--name", required=True,
            help="Terminal display name, e.g. 'Front Counter'",
        )

    def handle(self, *args, **opts):
        restaurant_slug = opts["restaurant_slug"]

        # If the restaurant already exists, we're just adding a terminal to it.
        try:
            restaurant = Restaurant.objects.select_related("company").get(
                slug=restaurant_slug
            )
        except Restaurant.DoesNotExist:
            restaurant = self._create_restaurant(opts)

        # Issue the terminal
        terminal, plaintext = Terminal.issue_token(restaurant, opts["name"])

        # Pretty output
        self.stdout.write(self.style.SUCCESS("✓ Terminal issued."))
        self.stdout.write("")
        self.stdout.write(f"  Company:    {restaurant.company.name}")
        self.stdout.write(f"  Restaurant: {restaurant.name}")
        self.stdout.write(f"  Terminal:   {terminal.name}")
        self.stdout.write(f"  ID:         {terminal.id}")
        self.stdout.write("")
        self.stdout.write(self.style.WARNING("  Token (copy NOW — not shown again):"))
        self.stdout.write(f"    {plaintext}")
        self.stdout.write("")
        self.stdout.write("Paste this into the POS app: Settings → Sync → API key.")

    @transaction.atomic
    def _create_restaurant(self, opts):
        """The restaurant slug wasn't found — create the restaurant (and the
        company, if needed). All required flags must be present."""
        for required in ("restaurant", "company_slug", "company"):
            if not opts.get(required):
                raise CommandError(
                    f"Restaurant '{opts['restaurant_slug']}' doesn't exist. "
                    f"To create it, pass --restaurant, --company-slug, and --company."
                )

        # get_or_create: if the company with this slug already exists, use it.
        # Otherwise create a fresh one. Either way, you can add new restaurants
        # to existing companies without re-creating them.
        company, _ = Company.objects.get_or_create(
            slug=opts["company_slug"],
            defaults={"name": opts["company"]},
        )

        restaurant = Restaurant.objects.create(
            company=company,
            slug=opts["restaurant_slug"],
            name=opts["restaurant"],
        )
        return restaurant