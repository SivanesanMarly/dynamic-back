from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

@receiver(user_logged_in)
def set_default_company(sender, request, user, **kwargs):
    uc = user.usercompany_set.first()
    if uc:
        request.session.setdefault("active_company_id", uc.company_id)
