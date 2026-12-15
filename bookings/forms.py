import io
import re

from django import forms
from django.core.files.base import ContentFile
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps

from .models import EGYPT_MOBILE_REGEX, Booking, Service, ServiceProvider


class InvalidClassMixin:
    """أي حقل فيه خطأ ياخد إطار أحمر (class is-invalid من Bootstrap)"""

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            if name in self.fields:
                widget = self.fields[name].widget
                widget.attrs['class'] = widget.attrs.get('class', '') + ' is-invalid'


class ServiceForm(InvalidClassMixin, forms.ModelForm):
    """فورم إضافة خدمة من لوحة تحكم صاحب الخدمة.
    ModelForm بيبني الحقول والتحقق تلقائياً من موديل Service."""

    class Meta:
        model = Service
        fields = ['name', 'name_ar', 'price', 'duration_minutes']
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 100}),
            'name_ar': forms.TextInput(attrs={'class': 'form-control', 'maxlength': 100, 'dir': 'rtl'}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'step': '0.01'}),
            'duration_minutes': forms.NumberInput(attrs={'class': 'form-control', 'min': 5, 'max': 600, 'step': 5}),
        }

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if not name:
            raise forms.ValidationError(_("This field is required."))
        return name

    def clean_price(self):
        price = self.cleaned_data['price']
        if price < 0:
            raise forms.ValidationError(_("Price cannot be negative."))
        return price

    def clean_duration_minutes(self):
        minutes = self.cleaned_data['duration_minutes']
        if not 5 <= minutes <= 600:
            raise forms.ValidationError(_("Duration must be between 5 and 600 minutes."))
        return minutes


class PaymentSettingsForm(InvalidClassMixin, forms.ModelForm):
    """أرقام التحويل والواتساب بتاعة صاحب الخدمة"""

    class Meta:
        model = ServiceProvider
        fields = ['vodafone_cash_number', 'instapay_address', 'whatsapp_number']
        widgets = {
            'vodafone_cash_number': forms.TextInput(
                attrs={'class': 'form-control', 'dir': 'ltr', 'inputmode': 'numeric'}),
            'instapay_address': forms.TextInput(attrs={'class': 'form-control', 'dir': 'ltr'}),
            'whatsapp_number': forms.TextInput(
                attrs={'class': 'form-control', 'dir': 'ltr', 'inputmode': 'numeric'}),
        }


class PaymentForm(InvalidClassMixin, forms.Form):
    """بيانات التحويل اللي العميل بيبعتها: الطريقة، والرقم اللي حوّل منه، وصورة الإيصال"""
    MAX_UPLOAD_MB = 5
    MAX_PIXELS = 40_000_000
    MAX_SIDE = 1600  # بنصغّر الصورة عشان مساحة السيرفر

    payment_method = forms.ChoiceField(
        label=_("Payment method"), widget=forms.Select(attrs={'class': 'form-select'}))
    transfer_from = forms.CharField(
        label=_("Number or address you transferred from"), max_length=50,
        widget=forms.TextInput(attrs={'class': 'form-control', 'dir': 'ltr'}))
    receipt = forms.ImageField(
        label=_("Screenshot of the transfer"),
        widget=forms.FileInput(attrs={'class': 'form-control', 'accept': 'image/*'}))

    def __init__(self, *args, provider, **kwargs):
        super().__init__(*args, **kwargs)
        # بنعرض الطرق اللي صاحب الخدمة كاتب بياناتها بس
        available = {
            Booking.METHOD_VODAFONE: provider.vodafone_cash_number,
            Booking.METHOD_INSTAPAY: provider.instapay_address,
        }
        self.fields['payment_method'].choices = [
            (value, label) for value, label in Booking.METHOD_CHOICES if available[value]]

    def clean_receipt(self):
        upload = self.cleaned_data['receipt']
        if upload.size > self.MAX_UPLOAD_MB * 1024 * 1024:
            raise forms.ValidationError(_("The image is too large (5 MB maximum)."))
        # بنفتح الصورة ونحفظها من جديد JPEG: كده أي حاجة مخفية جوه الملف بتتشال،
        # وبيانات الموبايل (زي المكان) بتتمسح، والحجم بيصغر
        try:
            upload.seek(0)
            image = Image.open(upload)
            if image.width * image.height > self.MAX_PIXELS:
                raise forms.ValidationError(_("The image is too large (5 MB maximum)."))
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((self.MAX_SIDE, self.MAX_SIDE))
            buffer = io.BytesIO()
            image.save(buffer, 'JPEG', quality=80)
        except (OSError, ValueError, Image.DecompressionBombError):
            raise forms.ValidationError(_("Please upload a valid image."))
        return ContentFile(buffer.getvalue(), name='receipt.jpg')

    def clean(self):
        data = super().clean()
        sender = data.get('transfer_from')
        if (sender and data.get('payment_method') == Booking.METHOD_VODAFONE
                and not re.fullmatch(EGYPT_MOBILE_REGEX, sender)):
            self.add_error('transfer_from', _("Enter a valid Egyptian mobile number (11 digits)."))
        return data
