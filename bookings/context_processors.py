from django.conf import settings
from django.utils.translation import gettext as _

from .whatsapp import whatsapp_url


def support(request):
    """لينك واتساب الدعم العام: متاح لكل الصفحات (الزرار العائم في base.html)"""
    return {
        'support_whatsapp_url': whatsapp_url(
            settings.SUPPORT_WHATSAPP, _("Hello, I need help with the booking website.")),
    }
