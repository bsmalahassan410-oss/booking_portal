from django.db import models, transaction
from django.db.models import Q
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.utils.translation import get_language, gettext_lazy as _


class ServiceProvider(models.Model):
    """صاحب الخدمة (المدرس، الكوتش، المصور...)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, verbose_name=_("User"))
    business_name = models.CharField(_("Business name (English)"), max_length=100)
    business_name_ar = models.CharField(_("Business name (Arabic)"), max_length=100, blank=True)
    bio = models.TextField(_("Bio (English)"), blank=True)
    bio_ar = models.TextField(_("Bio (Arabic)"), blank=True)
    slug = models.SlugField(_("Link (slug)"), unique=True)  # ده اللي هيبقى في اللينك

    class Meta:
        verbose_name = _("Service provider")
        verbose_name_plural = _("Service providers")

    def __str__(self):
        return self.business_name

    @property
    def display_name(self):
        if get_language() == 'ar' and self.business_name_ar:
            return self.business_name_ar
        return self.business_name

    @property
    def display_bio(self):
        if get_language() == 'ar' and self.bio_ar:
            return self.bio_ar
        return self.bio


class Service(models.Model):
    """الخدمة اللي بيقدمها صاحب الخدمة"""
    provider = models.ForeignKey(
        ServiceProvider, on_delete=models.CASCADE, related_name='services',
        verbose_name=_("Service provider"),
    )
    name = models.CharField(_("Service name (English)"), max_length=100)
    name_ar = models.CharField(_("Service name (Arabic)"), max_length=100, blank=True)
    price = models.DecimalField(_("Price (EGP)"), max_digits=8, decimal_places=2)
    duration_minutes = models.PositiveIntegerField(_("Duration (minutes)"), default=60)

    class Meta:
        verbose_name = _("Service")
        verbose_name_plural = _("Services")

    def __str__(self):
        return f"{self.name} - {self.provider.business_name}"

    @property
    def display_name(self):
        if get_language() == 'ar' and self.name_ar:
            return self.name_ar
        return self.name


class TimeSlot(models.Model):
    """المواعيد اللي صاحب الخدمة بيحددها"""
    provider = models.ForeignKey(
        ServiceProvider, on_delete=models.CASCADE, related_name='slots',
        verbose_name=_("Service provider"),
    )
    date = models.DateField(_("Date"))
    start_time = models.TimeField(_("Start time"))
    end_time = models.TimeField(_("End time"))
    is_booked = models.BooleanField(_("Booked"), default=False)  # ← أهم حقل

    class Meta:
        unique_together = ('provider', 'date', 'start_time')
        verbose_name = _("Appointment")
        verbose_name_plural = _("Appointments")

    def __str__(self):
        return f"{self.provider.business_name} | {self.date} {self.start_time}"

    def overlapping_slots(self):
        """المواعيد التانية لنفس صاحب الخدمة في نفس اليوم اللي بتتداخل مع الميعاد ده"""
        return (
            TimeSlot.objects.filter(
                provider_id=self.provider_id,
                date=self.date,
                start_time__lt=self.end_time,
                end_time__gt=self.start_time,
            )
            .exclude(pk=self.pk)
        )

    def clean(self):
        """تحقق بيشتغل في أي فورم (لوحة الأدمن مثلاً)، مش في لوحة التحكم بس"""
        super().clean()
        if self.start_time is None or self.end_time is None or self.date is None:
            return  # Django هيطلع رسالة "الحقل مطلوب" لوحده
        if self.end_time <= self.start_time:
            raise ValidationError({'end_time': _("End time must be after start time.")})
        if self.provider_id and self.overlapping_slots().exists():
            raise ValidationError(_("This appointment overlaps with an existing one."))


class Booking(models.Model):
    """الحجز نفسه - بيربط العميل بالميعاد"""
    STATUS_CONFIRMED = 'confirmed'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_CONFIRMED, _("Confirmed")),
        (STATUS_CANCELLED, _("Cancelled")),
    ]
    # ForeignKey بدل OneToOneField: الميعاد ممكن يبقى له أكتر من حجز في السجل
    # (حجوزات اتلغت)، لكن حجز "مؤكد" واحد بس (شوف الـ constraint تحت)
    slot = models.ForeignKey(
        TimeSlot, on_delete=models.CASCADE, related_name='bookings',
        verbose_name=_("Appointment"),
    )
    service = models.ForeignKey(
        Service, on_delete=models.PROTECT, related_name='bookings',
        verbose_name=_("Service"),
    )
    customer_name = models.CharField(_("Customer name"), max_length=100)
    customer_phone = models.CharField(_("Mobile number"), max_length=20)
    status = models.CharField(_("Status"), max_length=20, choices=STATUS_CHOICES, default=STATUS_CONFIRMED)
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("Booking")
        verbose_name_plural = _("Bookings")
        constraints = [
            # منع الحجز المزدوج على مستوى قاعدة البيانات:
            # مينفعش يبقى فيه حجزين "مؤكدين" لنفس الميعاد
            models.UniqueConstraint(
                fields=['slot'],
                condition=Q(status='confirmed'),
                name='one_confirmed_booking_per_slot',
            ),
        ]

    def __str__(self):
        return f"{self.customer_name} → {self.slot}"

    def clean(self):
        """الخدمة لازم تكون تابعة لنفس صاحب الميعاد"""
        super().clean()
        if self.slot_id and self.service_id and self.service.provider_id != self.slot.provider_id:
            raise ValidationError({'service': _("This service does not belong to the appointment's provider.")})

    @property
    def is_confirmed(self):
        return self.status == self.STATUS_CONFIRMED

    def cancel(self):
        """إلغاء الحجز: الحجز يفضل في السجل بحالة "ملغي"، والميعاد يرجع متاح"""
        if not self.is_confirmed:
            return
        with transaction.atomic():
            self.status = self.STATUS_CANCELLED
            self.save(update_fields=['status'])
            TimeSlot.objects.filter(pk=self.slot_id).update(is_booked=False)
