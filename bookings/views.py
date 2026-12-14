import re
import datetime
from django.shortcuts import render, get_object_or_404, redirect
from django.db import transaction, IntegrityError
from django.db.models import Count, ProtectedError, Q
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.utils.translation import gettext as _
from .forms import ServiceForm
from .models import ServiceProvider, Service, TimeSlot, Booking


# اسم المفتاح اللي بنحفظ فيه رقم آخر حجز في الـ session
LAST_BOOKING_SESSION_KEY = 'last_booking_id'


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
    provider = get_object_or_404(ServiceProvider, slug=slug)
    services = provider.services.all()
    available_slots = provider.slots.filter(
        _upcoming_slots_filter(),
        is_booked=False,
    ).order_by('date', 'start_time')

    context = {
        'provider': provider,
        'services': services,
        'available_slots': available_slots,
    }
    return render(request, 'provider_page.html', context)


def book_slot(request, slot_id):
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

        if not name or not re.fullmatch(r'01[0125]\d{8}', phone):
            messages.error(request, _("Please enter your name and a valid Egyptian mobile number (11 digits)."))
            return render(request, 'booking_form.html', form_context)

        if service is None:
            messages.error(request, _("Please choose a service."))
            return render(request, 'booking_form.html', form_context)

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
                    customer_phone=phone
                )
                locked.is_booked = True
                locked.save()
        except IntegrityError:
            # اتنين حجزوا في نفس اللحظة: الداتابيز رفضت التاني
            messages.error(request, _("Sorry, this appointment is already booked."))
            return redirect('provider_booking', slug=slot.provider.slug)

        # نمط Post/Redirect/Get: بنحفظ رقم الحجز في الـ session ونحوّل لصفحة التأكيد،
        # فلو العميل عمل Refresh مش هيبعت الفورم تاني
        request.session[LAST_BOOKING_SESSION_KEY] = booking.id
        return redirect('booking_success')

    return render(request, 'booking_form.html', {'slot': slot, 'services': services})


def booking_success(request):
    """صفحة تأكيد الحجز: بتعرض آخر حجز عمله نفس المتصفح بس"""
    booking_id = request.session.get(LAST_BOOKING_SESSION_KEY)
    booking = (
        Booking.objects.select_related('slot__provider', 'service')
        .filter(id=booking_id, status=Booking.STATUS_CONFIRMED)
        .first()
    )
    if booking is None:
        # مفيش حجز في الـ session، أو صاحب الخدمة لغى الحجز
        return redirect('home')

    context = {
        'slot': booking.slot,
        'name': booking.customer_name,
        'service': booking.service,
    }
    return render(request, 'booking_success.html', context)


@login_required
def provider_dashboard(request):
    try:
        provider = request.user.serviceprovider
    except ServiceProvider.DoesNotExist:
        return redirect('admin:index')

    services = provider.services.annotate(booking_count=Count('bookings'))
    slots = list(
        provider.slots.annotate(booking_count=Count('bookings')).order_by('-date', '-start_time')
    )
    for slot in slots:
        # ميعاد فاضي من غير أي حجوزات قديمة = ينفع يتمسح
        slot.has_started = _slot_has_started(slot)
        slot.can_delete = not slot.is_booked and slot.booking_count == 0
        slot.can_edit = slot.can_delete and not slot.has_started
    all_bookings = Booking.objects.filter(slot__provider=provider)

    # البحث والفلترة في جدول الحجوزات: ?q=اسم أو موبايل  &status=confirmed/cancelled
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', '')
    bookings = all_bookings.select_related('slot', 'service').order_by('-created_at')
    if query:
        bookings = bookings.filter(Q(customer_name__icontains=query) | Q(customer_phone__icontains=query))
    if status in (Booking.STATUS_CONFIRMED, Booking.STATUS_CANCELLED):
        bookings = bookings.filter(status=status)

    stats = {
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
    if slot.is_booked or slot.bookings.exists():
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

    if request.method == 'POST' and booking.is_confirmed:
        # الحجز بيفضل في السجل بحالة "ملغي"، والميعاد يرجع متاح (Booking.cancel في models.py)
        booking.cancel()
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
        if slot.is_booked or slot.bookings.exists():
            # الميعاد عليه حجز (أو حجوزات ملغية في السجل)، فمش هنمسحه عشان السجل مايضيعش
            messages.error(request, _("This appointment has bookings, so it cannot be deleted."))
        else:
            slot.delete()
            messages.success(request, _("Appointment deleted."))
    return redirect('provider_dashboard')
