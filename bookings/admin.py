from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _, ngettext

from .models import ServiceProvider, Service, TimeSlot, Booking


@admin.register(ServiceProvider)
class ServiceProviderAdmin(admin.ModelAdmin):
    list_display = ('business_name', 'business_name_ar', 'user', 'slug')
    search_fields = ('business_name', 'business_name_ar', 'user__username', 'slug')
    prepopulated_fields = {'slug': ('business_name',)}


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ('name', 'name_ar', 'provider', 'price', 'duration_minutes')
    list_filter = ('provider',)
    search_fields = ('name', 'name_ar')
    list_select_related = ('provider',)


@admin.register(TimeSlot)
class TimeSlotAdmin(admin.ModelAdmin):
    # التحقق من التداخل ووقت النهاية بيحصل تلقائياً من TimeSlot.clean() في models.py
    list_display = ('provider', 'date', 'start_time', 'end_time', 'is_booked')
    list_filter = ('is_booked', 'provider', 'date')
    date_hierarchy = 'date'
    ordering = ('-date', 'start_time')
    list_select_related = ('provider',)
    # حالة "محجوز" بتتغير من الحجز نفسه بس، عشان ماتتلخبطش مع جدول الحجوزات
    readonly_fields = ('is_booked',)


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ('customer_name', 'customer_phone', 'service', 'slot', 'status', 'created_at')
    list_filter = ('status', 'slot__provider', 'created_at')
    search_fields = ('customer_name', 'customer_phone')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_select_related = ('slot__provider', 'service')
    actions = ['confirm_selected_bookings', 'reject_selected_bookings', 'cancel_selected_bookings']
    # الإيصال بيتفتح من لينك محمي، مش من لينك عام
    exclude = ('receipt',)

    def get_readonly_fields(self, request, obj=None):
        # بعد إنشاء الحجز: مينفعش نغيّر الميعاد أو الحالة باليد
        # (الإلغاء بيتم من الأكشن، عشان الميعاد يرجع متاح صح)
        if obj is not None:
            return ('slot', 'status', 'amount', 'payment_method', 'transfer_from', 'receipt_link', 'created_at')
        return ('status', 'amount', 'payment_method', 'transfer_from', 'receipt_link', 'created_at')

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # عند إضافة حجز جديد: نعرض المواعيد الفاضية بس
        if db_field.name == 'slot':
            kwargs['queryset'] = TimeSlot.objects.filter(is_booked=False).select_related('provider')
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description=_("Transfer receipt"))
    def receipt_link(self, obj):
        if not obj.receipt:
            return '-'
        return format_html('<a href="{}" target="_blank">{}</a>',
                           reverse('booking_receipt', args=[obj.pk]), _("View receipt"))

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change and obj.is_confirmed:
            # حجز جديد من الأدمن: نعلّم الميعاد إنه محجوز
            TimeSlot.objects.filter(pk=obj.slot_id).update(is_booked=True)

    @admin.action(description=_("Confirm selected bookings"), permissions=['change'])
    def confirm_selected_bookings(self, request, queryset):
        count = sum(booking.confirm() for booking in queryset)
        self.message_user(request, _("Confirmed: %(count)d") % {'count': count}, messages.SUCCESS)

    @admin.action(description=_("Reject selected bookings"), permissions=['change'])
    def reject_selected_bookings(self, request, queryset):
        count = sum(booking.reject() for booking in queryset)
        self.message_user(request, _("Rejected: %(count)d") % {'count': count}, messages.SUCCESS)

    @admin.action(description=_("Cancel selected bookings"), permissions=['change'])
    def cancel_selected_bookings(self, request, queryset):
        count = sum(booking.cancel() for booking in queryset)
        self.message_user(
            request,
            ngettext("%(count)d booking cancelled.", "%(count)d bookings cancelled.", count) % {'count': count},
            messages.SUCCESS,
        )
