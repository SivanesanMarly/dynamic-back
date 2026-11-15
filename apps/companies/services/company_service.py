from django.shortcuts import get_object_or_404
from apps.companies.models import Company, Address
from django.utils import timezone

class CompanyService:

    @staticmethod
    def get_all_companies(include_deleted=False):
        qs = Company.objects.all()
        if not include_deleted:
            qs = qs.filter(is_deleted=False)
        return qs.order_by('name')

    @staticmethod
    def get_company(pk):
        return get_object_or_404(Company, pk=pk, is_deleted=False)

    @staticmethod
    def create_company(data, created_by=None):
        addresses_data = data.pop("addresses", [])

        company = Company.objects.create(
            name=data.get("name"),
            company_prefix=data.get("company_prefix") or None,
            gst_no=data.get("gst_no", ""),
            email=data.get("email", ""),
            phone=data.get("phone", ""),
            email_purchase_order=data.get("email_purchase_order", ""),
            email_proforma_invoice=data.get("email_proforma_invoice", ""),
            email_sales_invoice=data.get("email_sales_invoice", ""),
            email_delivery=data.get("email_delivery", ""),
            is_active=data.get("is_active", True),
            is_default=data.get("is_default", False),
            created_by=created_by
        )

        for addr in addresses_data:
            Address.objects.create(company=company, **addr)

        return company

    @staticmethod
    def update_company(pk, data, updated_by=None):
        company = get_object_or_404(Company, pk=pk, is_deleted=False)
        addresses_data = data.pop("addresses", [])

        # Update main company fields
        company.name = data.get("name", company.name)
        company.company_prefix = data.get("company_prefix") or None if "company_prefix" in data else company.company_prefix
        company.gst_no = data.get("gst_no", company.gst_no)
        company.email = data.get("email", company.email)
        company.phone = data.get("phone", company.phone)
        company.email_purchase_order   = data.get("email_purchase_order",   company.email_purchase_order)
        company.email_proforma_invoice = data.get("email_proforma_invoice", company.email_proforma_invoice)
        company.email_sales_invoice    = data.get("email_sales_invoice",    company.email_sales_invoice)
        company.email_delivery         = data.get("email_delivery",         company.email_delivery)
        company.is_active = data.get("is_active", company.is_active)
        company.is_default = data.get("is_default", company.is_default)
        if updated_by:
            company.updated_by = updated_by
        company.save()

        # Update addresses
        for addr in addresses_data:
            addr_id = addr.get("id")
            # Handle default switch
            if addr.get("is_default"):
                Address.objects.filter(company=company, is_default=True).update(is_default=False)

            if addr_id:
                # Update existing address
                address_obj = Address.objects.filter(pk=addr_id, company=company).first()
                if address_obj:
                    for key, value in addr.items():
                        if key != "id":
                            setattr(address_obj, key, value)
                    address_obj.save()
            else:
                # Create new address
                Address.objects.create(company=company, **addr)

        return company

    @staticmethod
    def soft_delete_company(pk, deleted_by=None):
        company = get_object_or_404(Company, pk=pk, is_deleted=False)
        company.is_deleted = True
        company.is_active = False
        company.deleted_at = timezone.now()
        if deleted_by:
            company.deleted_by = deleted_by
        company.save()
        return company