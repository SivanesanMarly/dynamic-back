from django.core.management.base import BaseCommand
from django.db import transaction
from apps.companies.models import Company
from apps.customers.models import Customer, CustomerAddress, CustomerContact


SEED_DATA = [
    {
        "customer_code": "CUST-001",
        "name": "Tata Steel Limited",
        "legal_name": "Tata Steel Limited",
        "email": "procurement@tatasteel.com",
        "phone": "+91-22-6665-8282",
        "website": "https://www.tatasteel.com",
        "is_tax_registered": True,
        "tax_number": "27AAACT2727Q1ZW",
        "credit_limit": 5000000.00,
        "payment_terms_days": 45,
        "status": "active",
        "notes": "Key strategic customer — steel and metal products.",
        "contacts": [
            {
                "name": "Rajesh Kumar",
                "designation": "Purchase Manager",
                "email": "rajesh.kumar@tatasteel.com",
                "phone": "+91-98201-11111",
                "is_primary": True,
            },
        ],
        "addresses": [
            {
                "address_type": "billing",
                "name": "Tata Steel HQ",
                "address_line1": "Bombay House, 24, Homi Mody Street",
                "address_line2": "",
                "city": "Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "postal_code": "400001",
                "gst_no": "27AAACT2727Q1ZW",
                "is_default": True,
            },
            {
                "address_type": "shipping",
                "name": "Tata Steel Plant — Jamshedpur",
                "address_line1": "Bistupur",
                "address_line2": "",
                "city": "Jamshedpur",
                "state": "Jharkhand",
                "country": "India",
                "postal_code": "831001",
                "gst_no": "",
                "is_default": True,
            },
        ],
    },
    {
        "customer_code": "CUST-002",
        "name": "Larsen & Toubro Infotech",
        "legal_name": "Larsen & Toubro Infotech Ltd",
        "email": "vendor@lntinfotech.com",
        "phone": "+91-22-6776-6776",
        "website": "https://www.ltimindtree.com",
        "is_tax_registered": True,
        "tax_number": "27AABCL0268H1Z9",
        "credit_limit": 2500000.00,
        "payment_terms_days": 30,
        "status": "active",
        "notes": "IT hardware and infrastructure orders.",
        "contacts": [
            {
                "name": "Priya Sharma",
                "designation": "Supply Chain Head",
                "email": "priya.sharma@ltimindtree.com",
                "phone": "+91-98201-22222",
                "is_primary": True,
            },
            {
                "name": "Amit Verma",
                "designation": "Finance Controller",
                "email": "amit.verma@ltimindtree.com",
                "phone": "+91-98201-33333",
                "is_primary": False,
            },
        ],
        "addresses": [
            {
                "address_type": "billing",
                "name": "LTI Corporate Office",
                "address_line1": "L&T Technology Centre, Saki Vihar Road",
                "address_line2": "Powai",
                "city": "Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "postal_code": "400072",
                "gst_no": "27AABCL0268H1Z9",
                "is_default": True,
            },
            {
                "address_type": "shipping",
                "name": "LTI Pune Delivery Hub",
                "address_line1": "Rajiv Gandhi Infotech Park, Phase 1",
                "address_line2": "Hinjawadi",
                "city": "Pune",
                "state": "Maharashtra",
                "country": "India",
                "postal_code": "411057",
                "gst_no": "",
                "is_default": True,
            },
        ],
    },
    {
        "customer_code": "CUST-003",
        "name": "Reliance Retail Ventures",
        "legal_name": "Reliance Retail Ventures Ltd",
        "email": "b2b@relianceretail.com",
        "phone": "+91-22-3555-5000",
        "website": "https://www.relianceretail.com",
        "is_tax_registered": True,
        "tax_number": "27AADCR5048N1ZX",
        "credit_limit": 10000000.00,
        "payment_terms_days": 60,
        "status": "active",
        "notes": "Large volume retail orders — priority account.",
        "contacts": [
            {
                "name": "Sunita Menon",
                "designation": "Category Buyer",
                "email": "sunita.menon@relianceretail.com",
                "phone": "+91-98201-44444",
                "is_primary": True,
            },
        ],
        "addresses": [
            {
                "address_type": "billing",
                "name": "Reliance Retail Head Office",
                "address_line1": "Maker Chambers IV, 222 Nariman Point",
                "address_line2": "",
                "city": "Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "postal_code": "400021",
                "gst_no": "27AADCR5048N1ZX",
                "is_default": True,
            },
            {
                "address_type": "shipping",
                "name": "Reliance Logistics Hub — Bhiwandi",
                "address_line1": "Plot No. 45, MIDC Industrial Area",
                "address_line2": "Bhiwandi",
                "city": "Thane",
                "state": "Maharashtra",
                "country": "India",
                "postal_code": "421302",
                "gst_no": "",
                "is_default": True,
            },
        ],
    },
]


class Command(BaseCommand):
    help = "Seed 3 sample customers with contacts and addresses"

    def add_arguments(self, parser):
        parser.add_argument(
            "--company-id",
            type=int,
            help="Company ID to assign customers to (defaults to first company)",
        )
        parser.add_argument(
            "--skip-existing",
            action="store_true",
            default=True,
            help="Skip customers whose customer_code already exists (default: True)",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        company_id = options.get("company_id")
        if company_id:
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                self.stderr.write(self.style.ERROR(f"Company with id={company_id} not found."))
                return
        else:
            company = Company.objects.first()
            if not company:
                self.stderr.write(self.style.ERROR(
                    "No company found in the database. Create one first."
                ))
                return

        self.stdout.write(f"Seeding customers for company: {self.style.SUCCESS(company.name)}\n")

        created_count = 0
        skipped_count = 0

        for data in SEED_DATA:
            code = data["customer_code"]

            if Customer.objects.filter(customer_code=code).exists():
                self.stdout.write(f"  SKIP  {code} — already exists")
                skipped_count += 1
                continue

            contacts_data = data.pop("contacts", [])
            addresses_data = data.pop("addresses", [])

            customer = Customer.objects.create(company=company, **data)

            for addr in addresses_data:
                CustomerAddress.objects.create(customer=customer, **addr)

            for contact in contacts_data:
                CustomerContact.objects.create(customer=customer, **contact)

            self.stdout.write(
                f"  {self.style.SUCCESS('CREATE')}  {code} — {customer.name} "
                f"({len(addresses_data)} addresses, {len(contacts_data)} contacts)"
            )
            created_count += 1

        self.stdout.write(
            f"\nDone. Created: {self.style.SUCCESS(str(created_count))}  "
            f"Skipped: {skipped_count}"
        )
