import re
import datetime
from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import render, get_object_or_404, redirect
from django.db import transaction, IntegrityError
from django.db.models import Case, Count, ProtectedError, Q, When
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.utils.translation import gettext as _
from .forms import PaymentForm, PaymentSettingsForm, ServiceForm
from .models import EGYPT_MOBILE_REGEX, ServiceProvider, Service, TimeSlot, Booking
from .whatsapp import whatsapp_url

# الحجوزات اللي العميل مادفعهاش في وقتها مابتتحسبش (مابتمنعش مسح خدمة أو ميعاد)
REAL_BOOKINGS = Count('bookings', filter=~Q(bookings__status=Booking.STATUS_EXPIRED))


def _now_local():
    """التاريخ والوقت الحاليين بتوقيت القاهرة (TIME_ZONE في settings)"""
    now = timezone.localtime()
    return now.date(), now.time()


def _upcoming_slots_filter():
    """فلتر المواعيد اللي لسه ما بدأتش:
    أي يوم بعد النهارده، أو النهارده بس الساعة لسه ما جاتش"""
    today, now_time = _now_local()
    return Q(date__gt=today) | Q(date=today, start_time__gt=now_time)


def _slot_has_started(slot):
    """هل الميعاد ده بدأ أو فات خلاص؟"""
    today, now_time = _now_local()
    return slot.date < today or (slot.date == today and slot.start_time <= now_time)


def home(request):
    # أصحاب الخدمات من قاعدة البيانات (بدل لينك مدرب واحد مكتوب ثابت)
    providers = (
        ServiceProvider.objects
        .annotate(service_count=Count('services', distinct=True))
        .order_by('business_name')
    )
    # البحث: بالاسم (عربي/إنجليزي) أو الوصف أو اسم خدمة
    query = request.GET.get('q', '').strip()
    if query:
        providers = providers.filter(
            Q(business_name__icontains=query) | Q(business_name_ar__icontains=query)
            | Q(bio__icontains=query) | Q(bio_ar__icontains=query)
            | Q(services__name__icontains=query) | Q(services__name_ar__icontains=query)
        ).distinct()
    return render(request, 'home.html', {'providers': providers, 'query': query})


def provider_booking_page(request, slug):
    Booking.release_expired()
    provider = get_object_or_404(ServiceProvider, slug=slug)
    services = provider.services.all()
    # المواعيد المحجوزة بتظهر كمان (من غير زرار حجز ومن غير أي بيانات عن العميل)
    slots = list(
        provider.slots.filter(_upcoming_slots_filter())
        .annotate(confirmed_count=Count('bookings', filter=Q(bookings__status=Booking.STATUS_CONFIRMED)))
        .order_by('date', 'start_time')
    )

    context = {
        'provider': provider,
        'services': services,
        'slots': slots,
        'has_available': any(not slot.is_booked for slot in slots),
        'page_whatsapp_url': whatsapp_url(
            provider.whatsapp_number or settings.SUPPORT_WHATSAPP,
            _("Hello, I have a question about booking an appointment.")),
    }
    return render(request, 'provider_page.html', context)


def book_slot(request, slot_id):
    Booking.release_expired()
    slot = get_object_or_404(TimeSlot, id=slot_id)
    services = slot.provider.services.all()

    if slot.is_booked:
        messages.error(request, _("Sorry, this appointment is already booked."))
        return redirect('provider_booking', slug=slot.provider.slug)

    if _slot_has_started(slot):
        messages.error(request, _("Sorry, this appointment has already passed."))
        return redirect('provider_booking', slug=slot.provider.slug)

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        phone = request.POST.get('phone', '').strip()
        service_id = request.POST.get('service', '')

        # البيانات اللي العميل كتبها، بنرجعها للفورم لو فيه خطأ عشان ما يكتبهاش تاني
        form_data = {'name': name, 'phone': phone, 'service': service_id}
        form_context = {'slot': slot, 'services': services, 'form_data': form_data}

        service = services.filter(id=service_id).first() if service_id.isdigit() else None

        if not name or not re.fullmatch(EGYPT_MOBILE_REGEX, phone):
            messages.error(request, _("Please enter your name and a valid Egyptian mobile number (11 digits)."))
            return render(request, 'booking_form.html', form_context)

        if service is None:
            messages.error(request, _("Please choose a service."))
            return render(request, 'booking_form.html', form_context)

        # خدمة مجانية أو صاحب الخدمة مش كاتب أرقام تحويل: الحجز يروح للمراجعة على طول
        needs_payment = slot.provider.accepts_payment and service.price > 0

        try:
            with transaction.atomic():
                locked = TimeSlot.objects.select_for_update().get(id=slot_id)

                if locked.is_booked:
                    messages.error(request, _("Sorry, this appointment is already booked."))
                    return redirect('provider_booking', slug=locked.provider.slug)

                booking = Booking.objects.create(
                    slot=locked,
                    service=service,
                    customer_name=name,
                    customer_phone=phone,
                    amount=service.price,
                    status=Booking.STATUS_AWAITING if needs_payment else Booking.STATUS_PENDING,
                )
                locked.is_booked = True
                locked.save()
        except IntegrityError:
            # اتنين حجزوا في نفس اللحظة: الداتابيز رفضت التاني
            messages.error(request, _("Sorry, this appointment is already booked."))
            return redirect('provider_booking', slug=slot.provider.slug)

        # نمط Post/Redirect/Get: بنحوّل لصفحة تانية، فلو العميل عمل Refresh مش هيبعت الفورم تاني
        return redirect('booking_payment' if needs_payment else 'booking_status', token=booking.token)

    return render(request, 'booking_form.html', {'slot': slot, 'services': services})


def _booking_message(booking, text):
    """رسالة واتساب جاهزة فيها بيانات الحجز"""
    return text % {
        'id': booking.id,
        'name': booking.customer_name,
        'service': booking.service.display_name,
        'provider': booking.slot.provider.display_name,
        'date': booking.slot.date.strftime('%Y-%m-%d'),
        'time': booking.slot.start_time.strftime('%H:%M'),
    }


def _contact_url(booking, text):
    """واتساب صاحب الخدمة، ولو مش كاتب رقمه يبقى رقم الدعم العام"""
    number = booking.slot.provider.whatsapp_number or settings.SUPPORT_WHATSAPP
    return whatsapp_url(number, _booking_message(booking, text))


def _get_booking_by_token(token):
    return get_object_or_404(
        Booking.objects.select_related('slot__provider', 'service'), token=token)


def booking_payment(request, token):
    """صفحة الدفع: أرقام التحويل + رفع الإيصال"""
    Booking.release_expired()
    booking = _get_booking_by_token(token)
    provider = booking.slot.provider
    can_pay = booking.status in (Booking.STATUS_AWAITING, Booking.STATUS_EXPIRED)
    if not can_pay or not provider.accepts_payment or _slot_has_started(booking.slot):
        return redirect('booking_status', token=token)
    if booking.status == Booking.STATUS_EXPIRED and booking.slot.is_booked:
        return redirect('booking_status', token=token)

    form = PaymentForm(request.POST or None, request.FILES or None, provider=provider)
    if request.method == 'POST' and form.is_valid():
        if not booking.submit_payment(**form.cleaned_data):
            messages.error(request, _("Sorry, the time limit ended and someone else booked this appointment."))
        return redirect('booking_status', token=token)

    return render(request, 'booking_payment.html', {
        'booking': booking,
        'provider': provider,
        'form': form,
        'page_whatsapp_url': _contact_url(booking, _("Hello, I have a question about booking no. %(id)s.")),
    })


def booking_status(request, token):
    """صفحة متابعة الحجز: جاري المراجعة / مؤكد / مرفوض ... اللينك سري (رقم عشوائي)"""
    Booking.release_expired()
    booking = _get_booking_by_token(token)
    can_pay = (
        booking.slot.provider.accepts_payment
        and not _slot_has_started(booking.slot)
        and (booking.status == Booking.STATUS_AWAITING
             or (booking.status == Booking.STATUS_EXPIRED and not booking.slot.is_booked))
    )
    return render(request, 'booking_status.html', {
        'booking': booking,
        'can_pay': can_pay,
        'page_whatsapp_url': _contact_url(booking, _("Hello, I have a question about booking no. %(id)s.")),
        'cancel_whatsapp_url': _contact_url(
            booking, _("Hello, I want to cancel booking no. %(id)s (%(name)s) on %(date)s at %(time)s.")),
    })


@login_required
def provider_dashboard(request):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    Booking.release_expired()
    services = provider.services.annotate(booking_count=REAL_BOOKINGS)
    slots = list(
        provider.slots.annotate(booking_count=REAL_BOOKINGS).order_by('-date', '-start_time')
    )
    for slot in slots:
        # ميعاد فاضي من غير أي حجوزات قديمة = ينفع يتمسح
        slot.has_started = _slot_has_started(slot)
        slot.can_delete = not slot.is_booked and slot.booking_count == 0
        slot.can_edit = slot.can_delete and not slot.has_started
    all_bookings = Booking.objects.filter(slot__provider=provider).exclude(status=Booking.STATUS_EXPIRED)

    # البحث والفلترة في جدول الحجوزات: ?q=اسم أو موبايل  &status=pending/confirmed/...
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '')
    # اللي محتاج مراجعة بيظهر الأول
    bookings = all_bookings.select_related('slot__provider', 'service').order_by(
        Case(When(status=Booking.STATUS_PENDING, then=0), default=1), '-created_at')
    if query:
        bookings = bookings.filter(Q(customer_name__icontains=query) | Q(customer_phone__icontains=query))
    status_choices = [c for c in Booking.STATUS_CHOICES if c[0] != Booking.STATUS_EXPIRED]
    if status in dict(status_choices):
        bookings = bookings.filter(status=status)

    bookings = list(bookings)
    for booking in bookings:
        # زرار واتساب للعميل برسالة جاهزة حسب حالة الحجز
        text = {
            Booking.STATUS_CONFIRMED: _(
                "Hello %(name)s, your booking with %(provider)s is confirmed: %(service)s on %(date)s at %(time)s."),
            Booking.STATUS_REJECTED: _(
                "Hello %(name)s, we could not confirm the transfer for booking no. %(id)s with %(provider)s. "
                "Please contact us."),
        }.get(booking.status, _("Hello %(name)s, regarding booking no. %(id)s with %(provider)s:"))
        booking.whatsapp_url = whatsapp_url(booking.customer_phone, _booking_message(booking, text))

    stats = {
        'pending': all_bookings.filter(status=Booking.STATUS_PENDING).count(),
        'confirmed': all_bookings.filter(status=Booking.STATUS_CONFIRMED).count(),
        'available': provider.slots.filter(_upcoming_slots_filter(), is_booked=False).count(),
        'services': services.count(),
    }
    context = {
        'provider': provider,
        'services': services,
        'slots': slots,
        'bookings': bookings,
        'stats': stats,
        'query': query,
        'status': status,
        'status_choices': status_choices,
        'is_filtered': bool(query or status),
    }
    return render(request, 'provider_dashboard.html', context)


def _time_slot_form(request, provider, slot=None):
    """فورم الميعاد المشترك بين الإضافة والتعديل.
    slot=None يعني إضافة ميعاد جديد، وغير كده يعني تعديل الميعاد ده."""
    today, now_time = _now_local()
    context = {'today': today.strftime('%Y-%m-%d'), 'slot': slot}

    if slot is not None and request.method != 'POST':
        # فتح صفحة التعديل: الفورم يتملي بالبيانات الحالية
        context['form_data'] = {
            'date': slot.date.strftime('%Y-%m-%d'),
            'start_time': slot.start_time.strftime('%H:%M'),
            'end_time': slot.end_time.strftime('%H:%M'),
        }

    if request.method == 'POST':
        # البيانات اللي صاحب الخدمة كتبها، بنرجعها للفورم لو فيه خطأ
        context['form_data'] = {
            'date': request.POST.get('date', ''),
            'start_time': request.POST.get('start_time', ''),
            'end_time': request.POST.get('end_time', ''),
        }
        try:
            date_obj = datetime.datetime.strptime(request.POST.get('date', ''), '%Y-%m-%d').date()
            start_time_obj = datetime.datetime.strptime(request.POST.get('start_time', ''), '%H:%M').time()
            end_time_obj = datetime.datetime.strptime(request.POST.get('end_time', ''), '%H:%M').time()
        except ValueError:
            messages.error(request, _("Invalid date or time."))
            return render(request, 'add_time_slot.html', context)

        # نفس الميعاد (لو تعديل) أو ميعاد جديد - overlapping_slots بتستثني الميعاد نفسه
        candidate = slot or TimeSlot(provider=provider)
        candidate.date, candidate.start_time, candidate.end_time = date_obj, start_time_obj, end_time_obj

        if end_time_obj <= start_time_obj:
            messages.error(request, _("End time must be after start time."))
        elif date_obj < today or (date_obj == today and start_time_obj <= now_time):
            messages.error(request, _("You cannot add an appointment in the past."))
        elif candidate.overlapping_slots().exists():
            messages.error(request, _("This appointment overlaps with an existing one."))
        else:
            try:
                candidate.save()
                if slot is None:
                    messages.success(request, _("Appointment added successfully."))
                else:
                    messages.success(request, _("Appointment updated successfully."))
                return redirect('provider_dashboard')
            except IntegrityError:
                messages.error(request, _("This appointment already exists."))

    return render(request, 'add_time_slot.html', context)


@login_required
def add_time_slot(request):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')
    return _time_slot_form(request, provider)


@login_required
def edit_time_slot(request, slot_id):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    slot = get_object_or_404(TimeSlot, id=slot_id, provider=provider)
    if slot.is_booked or slot.bookings.exclude(status=Booking.STATUS_EXPIRED).exists():
        # تغيير ميعاد عليه حجز هيلخبط العميل اللي حجز، فمش مسموح
        messages.error(request, _("This appointment has bookings, so it cannot be edited."))
        return redirect('provider_dashboard')
    return _time_slot_form(request, provider, slot)


@login_required
def cancel_booking(request, booking_id):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    booking = get_object_or_404(Booking, id=booking_id, slot__provider=provider)

    # الحجز بيفضل في السجل بحالة "ملغي"، والميعاد يرجع متاح (Booking.cancel في models.py)
    if request.method == 'POST' and booking.cancel():
        messages.success(request, _("Booking cancelled successfully."))

    return redirect('provider_dashboard')


@login_required
def add_service(request):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    form = ServiceForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        service = form.save(commit=False)
        service.provider = provider  # الخدمة بتتربط بصاحب الحساب نفسه، مش بحاجة جاية من الفورم
        service.save()
        messages.success(request, _("Service added successfully."))
        return redirect('provider_dashboard')

    return render(request, 'add_service.html', {'form': form})


@login_required
def edit_service(request, service_id):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    service = get_object_or_404(Service, id=service_id, provider=provider)
    # instance=service: نفس الفورم بتاع الإضافة، بس بيعدّل الخدمة الموجودة بدل ما يعمل جديدة
    form = ServiceForm(request.POST or None, instance=service)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _("Service updated successfully."))
        return redirect('provider_dashboard')

    return render(request, 'add_service.html', {'form': form, 'service': service})


@login_required
def delete_service(request, service_id):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    service = get_object_or_404(Service, id=service_id, provider=provider)
    if request.method == 'POST':
        try:
            # الحجوزات اللي ماتدفعتش في وقتها مالهاش لازمة، فمابتمنعش المسح
            with transaction.atomic():
                service.bookings.filter(status=Booking.STATUS_EXPIRED).delete()
                service.delete()
            messages.success(request, _("Service deleted."))
        except ProtectedError:
            # on_delete=PROTECT: الخدمة عليها حجوزات، فمينفعش تتمسح
            messages.error(request, _("This service has bookings, so it cannot be deleted."))
    return redirect('provider_dashboard')


@login_required
def delete_time_slot(request, slot_id):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    slot = get_object_or_404(TimeSlot, id=slot_id, provider=provider)
    if request.method == 'POST':
        if slot.is_booked or slot.bookings.exclude(status=Booking.STATUS_EXPIRED).exists():
            # الميعاد عليه حجز (أو حجوزات ملغية في السجل)، فمش هنمسحه عشان السجل مايضيعش
            messages.error(request, _("This appointment has bookings, so it cannot be deleted."))
        else:
            slot.delete()
            messages.success(request, _("Appointment deleted."))
    return redirect('provider_dashboard')


@login_required
def review_booking(request, booking_id, decision):
    """صاحب الخدمة راجع الإيصال: تأكيد أو رفض"""
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    booking = get_object_or_404(Booking, id=booking_id, slot__provider=provider)
    if request.method == 'POST':
        if decision == 'confirm' and booking.confirm():
            messages.success(request, _("Booking confirmed. Use the WhatsApp button to tell the customer."))
        elif decision == 'reject' and booking.reject():
            messages.success(request, _("Booking rejected, and the appointment is available again."))
        else:
            messages.error(request, _("This booking is no longer under review."))
    return redirect('provider_dashboard')


@login_required
def booking_receipt(request, booking_id):
    """صورة الإيصال: لصاحب الخدمة نفسه أو الأدمن بس (مالهاش لينك عام)"""
    booking = get_object_or_404(Booking.objects.select_related('slot__provider'), id=booking_id)
    is_owner = booking.slot.provider.user_id == request.user.id
    if not (is_owner or request.user.has_perm('bookings.view_booking')) or not booking.receipt:
        raise Http404
    try:
        response = FileResponse(booking.receipt.open('rb'), content_type='image/jpeg')
    except FileNotFoundError:
        raise Http404
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required
def payment_settings(request):
    """أرقام التحويل والواتساب"""
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    form = PaymentSettingsForm(request.POST or None, instance=provider)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _("Payment settings saved."))
        return redirect('provider_dashboard')
    return render(request, 'payment_settings.html', {'form': form})
