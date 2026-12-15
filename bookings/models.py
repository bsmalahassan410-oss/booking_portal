import datetime
import uuid

from django.db import models, transaction
from django.db.models import Q
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.utils import timezone
from django.utils.translation import get_language, gettext_lazy as _

# رقم موبايل مصري: 11 رقم يبدأ بـ 010 أو 011 أو 012 أو 015
EGYPT_MOBILE_REGEX = r'01[0125][0-9]{8}'
validate_egypt_mobile = RegexValidator(
    rf'^{EGYPT_MOBILE_REGEX}\Z', _("Enter a valid Egyptian mobile number (11 digits).")
)


class ServiceProvider(models.Model):
    """صاحب الخدمة (المدرس، الكوتش، المصور...)"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, verbose_name=_("User"))
    business_name = models.CharField(_("Business name (English)"), max_length=100)
    business_name_ar = models.CharField(_("Business name (Arabic)"), max_length=100, blank=True)
    bio = models.TextField(_("Bio (English)"), blank=True)
    bio_ar = models.TextField(_("Bio (Arabic)"), blank=True)
    slug = models.SlugField(_("Link (slug)"), unique=True)  # ده اللي هيبقى في اللينك
    # بيانات الدفع والتواصل (كلها اختيارية، وصاحب الخدمة بيعدّلها من لوحة التحكم)
    vodafone_cash_number = models.CharField(
        _("Vodafone Cash number"), max_length=11, blank=True, validators=[validate_egypt_mobile])
    instapay_address = models.CharField(_("InstaPay address or number"), max_length=50, blank=True)
    whatsapp_number = models.CharField(
        _("WhatsApp number"), max_length=11, blank=True, validators=[validate_egypt_mobile])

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

    @property
    def accepts_payment(self):
        """لو مفيش أي رقم تحويل، الحجز بيروح للمراجعة على طول من غير صفحة الدفع"""
        return bool(self.vodafone_cash_number or self.instapay_address)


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


def receipt_path(instance, filename):
    """اسم عشوائي للإيصال (اسم الملف الأصلي مابيتحفظش)"""
    return f'receipts/{uuid.uuid4().hex}.jpg'


class Booking(models.Model):
    """الحجز نفسه - بيربط العميل بالميعاد.

    دورة الحجز:
    في انتظار الدفع -> قيد المراجعة -> مؤكد (وممكن يتلغي بعدها)
                                    -> مرفوض
                    -> انتهت المهلة (لو مادفعش خلال HOLD_MINUTES)
    """
    STATUS_AWAITING = 'awaiting_payment'
    STATUS_PENDING = 'pending'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_REJECTED = 'rejected'
    STATUS_CANCELLED = 'cancelled'
    STATUS_EXPIRED = 'expired'
    STATUS_CHOICES = [
        (STATUS_AWAITING, _("Awaiting payment")),
        (STATUS_PENDING, _("Under review")),
        (STATUS_CONFIRMED, _("Confirmed")),
        (STATUS_REJECTED, _("Rejected")),
        (STATUS_CANCELLED, _("Cancelled")),
        (STATUS_EXPIRED, _("Expired")),
    ]
    # الحالات اللي الميعاد فيها محجوز ومحدش تاني يقدر ياخده
    ACTIVE_STATUSES = (STATUS_AWAITING, STATUS_PENDING, STATUS_CONFIRMED)

    METHOD_VODAFONE = 'vodafone_cash'
    METHOD_INSTAPAY = 'instapay'
    METHOD_CHOICES = [
        (METHOD_VODAFONE, _("Vodafone Cash")),
        (METHOD_INSTAPAY, _("InstaPay")),
    ]

    # الميعاد بيفضل محجوز للعميل المدة دي لحد ما يحوّل ويرفع الإيصال
    HOLD_MINUTES = 30

    # رقم عشوائي في لينك متابعة الحجز، عشان محدش يخمّن لينك حجز حد تاني
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    # الميعاد ممكن يبقى له أكتر من حجز في السجل (اتلغت أو اترفضت)،
    # لكن حجز "شغال" واحد بس (شوف الـ constraint تحت)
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
    # السعر وقت الحجز، عشان لو سعر الخدمة اتغير بعدها المبلغ المطلوب مايتغيرش
    amount = models.DecimalField(_("Amount (EGP)"), max_digits=8, decimal_places=2, null=True, blank=True)
    payment_method = models.CharField(_("Payment method"), max_length=20, choices=METHOD_CHOICES, blank=True)
    transfer_from = models.CharField(_("Transferred from"), max_length=50, blank=True)
    receipt = models.ImageField(_("Transfer receipt"), upload_to=receipt_path, blank=True)
    created_at = models.DateTimeField(_("Created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("Booking")
        verbose_name_plural = _("Bookings")
        constraints = [
            # منع الحجز المزدوج على مستوى قاعدة البيانات:
            # مينفعش يبقى فيه حجزين "شغالين" لنفس الميعاد
            models.UniqueConstraint(
                fields=['slot'],
                condition=Q(status__in=('awaiting_payment', 'pending', 'confirmed')),
                name='one_active_booking_per_slot',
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

    @property
    def is_pending(self):
        return self.status == self.STATUS_PENDING

    @property
    def is_active(self):
        return self.status in self.ACTIVE_STATUSES

    @property
    def hold_expires_at(self):
        return self.created_at + datetime.timedelta(minutes=self.HOLD_MINUTES)

    def _move(self, from_statuses, to_status):
        """تغيير الحالة بشرط إنها لسه زي ما إحنا فاكرين، عشان لو اتنين داسوا
        في نفس اللحظة (تأكيد ورفض مثلاً) واحد بس اللي يتنفذ. بيرجع True لو اتغيرت."""
        with transaction.atomic():
            changed = Booking.objects.filter(pk=self.pk, status__in=from_statuses).update(status=to_status)
            if changed and to_status not in self.ACTIVE_STATUSES:
                TimeSlot.objects.filter(pk=self.slot_id).update(is_booked=False)
        if changed:
            self.status = to_status
        return bool(changed)

    def confirm(self):
        """صاحب الخدمة راجع التحويل وأكد الحجز"""
        return self._move([self.STATUS_PENDING], self.STATUS_CONFIRMED)

    def reject(self):
        """التحويل ماوصلش أو الإيصال غلط: الميعاد يرجع متاح"""
        return self._move([self.STATUS_PENDING], self.STATUS_REJECTED)

    def cancel(self):
        """إلغاء الحجز: الحجز يفضل في السجل بحالة "ملغي"، والميعاد يرجع متاح"""
        return self._move(self.ACTIVE_STATUSES, self.STATUS_CANCELLED)

    def submit_payment(self, payment_method, transfer_from, receipt):
        """العميل بعت بيانات التحويل: الحجز يبقى "قيد المراجعة".
        لو المهلة خلصت والميعاد لسه فاضي، بنرجّعله الميعاد. بيرجع False لو حد تاني أخده."""
        with transaction.atomic():
            slot = TimeSlot.objects.select_for_update().get(pk=self.slot_id)
            current = Booking.objects.select_for_update().get(pk=self.pk)
            if current.status == self.STATUS_EXPIRED:
                if slot.is_booked:
                    return False
                slot.is_booked = True
                slot.save(update_fields=['is_booked'])
            elif current.status != self.STATUS_AWAITING:
                return False
            self.status = self.STATUS_PENDING
            self.payment_method = payment_method
            self.transfer_from = transfer_from
            self.receipt = receipt
            self.save(update_fields=['status', 'payment_method', 'transfer_from', 'receipt'])
        return True

    @classmethod
    def release_expired(cls):
        """الحجوزات اللي ماتدفعتش خلال المهلة: الميعاد بتاعها يرجع متاح.
        بتتنادى لما حد يفتح صفحة الحجز أو لوحة التحكم، فمش محتاجين برنامج شغال طول الوقت."""
        limit = timezone.now() - datetime.timedelta(minutes=cls.HOLD_MINUTES)
        for booking in cls.objects.filter(status=cls.STATUS_AWAITING, created_at__lt=limit):
            booking._move([cls.STATUS_AWAITING], cls.STATUS_EXPIRED)
