from django.core.management.base import BaseCommand

from lpstore import services


class Command(BaseCommand):
    help = "Fetch all LP stores, Jita prices and 7-day volumes now, then rebuild the valuations."

    def add_arguments(self, parser):
        parser.add_argument("--skip-history", action="store_true", help="Skip the slow per-item volume fetch.")
        parser.add_argument("--prices-only", action="store_true", help="Only refresh Jita prices and revalue.")

    def handle(self, *args, **options):
        if options["prices_only"]:
            self.stdout.write(f"Prices: {services.sync_orders()} types")
            self.stdout.write(f"Valuations: {services.compute_valuations()} offers")
            return
        self.stdout.write("Refreshing LP stores, types, Jita orders" + ("" if options["skip_history"] else " and history") + "...")
        result = services.full_refresh(with_history=not options["skip_history"])
        self.stdout.write(self.style.SUCCESS(f"Done: {result}"))
