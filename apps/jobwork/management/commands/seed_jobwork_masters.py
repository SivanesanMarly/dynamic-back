from django.core.management.base import BaseCommand

from apps.companies.models import Company
from apps.jobwork.services.setup import run_setup


class Command(BaseCommand):
    help = (
        "Creates the job work permissions, the 4 default categories for every company "
        "(only when a company has none) and grants the permissions to 'admin' roles."
    )

    def handle(self, *args, **options):
        for company in Company.objects.all():
            result = run_setup(company)
            self.stdout.write(
                f"[{company}] permissions created: {len(result['permissions_created'])}, "
                f"categories created: {len(result['categories_created'])}, "
                f"admin roles updated: {result['admin_roles_updated']}"
            )
        self.stdout.write(self.style.SUCCESS("Job work setup done."))
