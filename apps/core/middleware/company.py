# apps/core/middleware/company.py
from apps.companies.models import Company

class CompanyMiddleware:
    """Attach the company to every request"""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        company_id = request.headers.get("X-COMPANY-ID")
        if company_id:
            try:
                request.company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                request.company = None
        else:
            request.company = None

        return self.get_response(request)
