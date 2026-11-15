# core/mixins/company_scope.py

from rest_framework.exceptions import PermissionDenied


class CompanyScopeMixin:
    def get_company(self):
        company = getattr(self.request, "company", None)

        if not company:
            raise PermissionDenied("Company not specified or invalid")

        if not self.request.user.companies.filter(id=company.id).exists():
            raise PermissionDenied("You do not belong to this company")

        return company

    def inject_company_filter(self, filters: dict):
        company = self.get_company()
        filters["company"] = company.id
        return filters