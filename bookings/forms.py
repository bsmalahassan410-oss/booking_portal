from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Service


class ServiceForm(forms.ModelForm):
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

    def full_clean(self):
        super().full_clean()
        # أي حقل فيه خطأ ياخد إطار أحمر (class is-invalid من Bootstrap)
        for name in self.errors:
            if name in self.fields:
                widget = self.fields[name].widget
                widget.attrs['class'] = widget.attrs.get('class', '') + ' is-invalid'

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
