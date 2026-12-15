import datetime
import io
import tempfile
import uuid

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone, translation
from PIL import Image

from .models import ServiceProvider, Service, TimeSlot, Booking


class BaseTestCase(TestCase):
    """بيانات مشتركة: مدرب + خدمة + ميعاد بكرة"""

    def setUp(self):
        self.user = User.objects.create_user('coach', password='pass12345')
        self.provider = ServiceProvider.objects.create(
            user=self.user, business_name='Coach', slug='coach'
        )
        self.service = Service.objects.create(
            provider=self.provider, name='Session', price=300, duration_minutes=60
        )
        self.tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        self.slot = TimeSlot.objects.create(
            provider=self.provider,
            date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(11, 0),
        )
        self.valid_data = {
            'name': 'Ali',
            'phone': '01012345678',
            'service': self.service.id,
        }

    def book(self, data=None):
        return self.client.post(f'/book/slot/{self.slot.id}/', data or self.valid_data)

    def login(self):
        self.client.login(username='coach', password='pass12345')


class BookingTests(BaseTestCase):

    def test_successful_booking(self):
        response = self.book()
        # بعد الحجز بيحصل redirect لصفحة متابعة الحجز (نمط Post/Redirect/Get)
        booking = Booking.objects.get(slot=self.slot)
        self.assertRedirects(response, f'/book/status/{booking.token}/')
        # المدرب مش كاتب رقم تحويل، فالحجز بيروح للمراجعة على طول
        self.assertEqual(booking.status, Booking.STATUS_PENDING)
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 1)
        self.slot.refresh_from_db()
        self.assertTrue(self.slot.is_booked)

    def test_booking_saves_selected_service(self):
        self.book()
        self.assertEqual(Booking.objects.get(slot=self.slot).service, self.service)

    def test_double_booking_fails(self):
        """أهم اختبار: نفس الميعاد مينفعش يتحجز مرتين"""
        self.book()
        self.book({'name': 'Omar', 'phone': '01112345678', 'service': self.service.id})
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 1)
        self.assertEqual(Booking.objects.get(slot=self.slot).customer_name, 'Ali')

    def test_invalid_phone_rejected(self):
        self.book({'name': 'Ali', 'phone': '123', 'service': self.service.id})
        self.assertEqual(Booking.objects.count(), 0)
        self.slot.refresh_from_db()
        self.assertFalse(self.slot.is_booked)

    def test_empty_name_rejected(self):
        self.book({'name': '   ', 'phone': '01012345678', 'service': self.service.id})
        self.assertEqual(Booking.objects.count(), 0)

    def test_missing_service_rejected(self):
        self.book({'name': 'Ali', 'phone': '01012345678'})
        self.assertEqual(Booking.objects.count(), 0)
        self.slot.refresh_from_db()
        self.assertFalse(self.slot.is_booked)

    def test_other_providers_service_rejected(self):
        """مينفعش العميل يحجز بخدمة تابعة لمدرب تاني"""
        other_user = User.objects.create_user('other', password='pass12345')
        other = ServiceProvider.objects.create(
            user=other_user, business_name='Other', slug='other'
        )
        foreign = Service.objects.create(
            provider=other, name='Foreign', price=100, duration_minutes=30
        )
        self.book({'name': 'Ali', 'phone': '01012345678', 'service': foreign.id})
        self.assertEqual(Booking.objects.count(), 0)

    def test_booked_slot_not_bookable_on_public_page(self):
        self.book()
        response = self.client.get('/book/coach/')
        self.assertFalse(response.context['has_available'])
        self.assertNotContains(response, f'/book/slot/{self.slot.id}/')

    def test_past_slots_hidden_from_public_page(self):
        TimeSlot.objects.create(
            provider=self.provider,
            date=timezone.localdate() - datetime.timedelta(days=1),
            start_time=datetime.time(9, 0),
            end_time=datetime.time(10, 0),
        )
        response = self.client.get('/book/coach/')
        slots = list(response.context['slots'])
        self.assertEqual(slots, [self.slot])

    def test_status_page_survives_refresh(self):
        """الـ Refresh لصفحة المتابعة بيعرض نفس الحجز، من غير رسالة خطأ"""
        self.book()
        url = f'/book/status/{Booking.objects.get().token}/'
        for _ in range(2):
            self.assertContains(self.client.get(url), 'Ali')
        self.assertEqual(Booking.objects.count(), 1)

    def test_status_page_unknown_token(self):
        self.assertEqual(self.client.get(f'/book/status/{uuid.uuid4()}/').status_code, 404)

    def test_past_slot_cannot_be_booked(self):
        """مينفعش حد يحجز ميعاد فات حتى لو معاه اللينك"""
        past = TimeSlot.objects.create(
            provider=self.provider,
            date=timezone.localdate() - datetime.timedelta(days=1),
            start_time=datetime.time(9, 0),
            end_time=datetime.time(10, 0),
        )
        response = self.client.post(f'/book/slot/{past.id}/', self.valid_data)
        self.assertRedirects(response, '/book/coach/')
        self.assertEqual(Booking.objects.count(), 0)
        past.refresh_from_db()
        self.assertFalse(past.is_booked)

    def test_todays_started_slot_hidden_from_public_page(self):
        """ميعاد النهارده اللي ساعته عدّت مايظهرش للعميل"""
        now = timezone.localtime()
        if now.hour == 0:
            self.skipTest("مفيش وقت فات النهارده لسه")
        TimeSlot.objects.create(
            provider=self.provider,
            date=now.date(),
            start_time=datetime.time(0, 0),
            end_time=datetime.time(0, 30),
        )
        response = self.client.get('/book/coach/')
        self.assertEqual(list(response.context['slots']), [self.slot])

    def test_form_keeps_values_after_error(self):
        """لو الموبايل غلط، الاسم والخدمة يفضلوا مكتوبين في الفورم"""
        response = self.book({'name': 'Ali', 'phone': '123', 'service': self.service.id})
        self.assertContains(response, 'value="Ali"')
        self.assertContains(response, 'selected')


class CancelTests(BaseTestCase):

    def test_cancel_frees_slot_and_allows_rebooking(self):
        self.book()
        booking = Booking.objects.get(slot=self.slot)
        self.login()
        self.client.post(f'/dashboard/cancel-booking/{booking.id}/')

        self.slot.refresh_from_db()
        self.assertFalse(self.slot.is_booked)
        # الحجز مااتمسحش: فضل في السجل بحالة "ملغي"
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.STATUS_CANCELLED)

        # الميعاد يتحجز تاني من غير أي خطأ
        self.client.logout()
        response = self.book({'name': 'Omar', 'phone': '01112345678', 'service': self.service.id})
        self.assertEqual(response.status_code, 302)
        pending = Booking.objects.get(slot=self.slot, status=Booking.STATUS_PENDING)
        self.assertEqual(pending.customer_name, 'Omar')
        self.assertEqual(Booking.objects.filter(slot=self.slot).count(), 2)  # الملغي + الجديد

    def test_cancelled_booking_shown_in_dashboard(self):
        self.book()
        booking = Booking.objects.get(slot=self.slot)
        self.login()
        response = self.client.post(f'/dashboard/cancel-booking/{booking.id}/', follow=True)
        self.assertContains(response, 'Ali')
        self.assertContains(response, 'bg-secondary')  # شارة "ملغي"

    def test_status_page_shows_cancelled(self):
        """لو صاحب الخدمة لغى الحجز، العميل يشوف إنه اتلغى"""
        self.book()
        booking = Booking.objects.get(slot=self.slot)
        booking.cancel()
        response = self.client.get(f'/book/status/{booking.token}/')
        self.assertContains(response, 'تم إلغاء هذا الحجز')

    def test_cancel_requires_post(self):
        self.book()
        booking = Booking.objects.get(slot=self.slot)
        self.login()
        self.client.get(f'/dashboard/cancel-booking/{booking.id}/')
        booking.refresh_from_db()
        self.assertTrue(booking.is_active)

    def test_provider_cannot_cancel_other_providers_booking(self):
        self.book()
        booking = Booking.objects.get(slot=self.slot)

        other_user = User.objects.create_user('other', password='pass12345')
        ServiceProvider.objects.create(user=other_user, business_name='Other', slug='other')
        self.client.login(username='other', password='pass12345')

        response = self.client.post(f'/dashboard/cancel-booking/{booking.id}/')
        self.assertEqual(response.status_code, 404)
        booking.refresh_from_db()
        self.assertTrue(booking.is_active)


class ModelRulesTests(BaseTestCase):
    """قواعد بتشتغل من الموديل نفسه، فبتحمي لوحة الأدمن كمان"""

    def test_database_rejects_two_confirmed_bookings(self):
        Booking.objects.create(slot=self.slot, service=self.service,
                               customer_name='Ali', customer_phone='01012345678')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Booking.objects.create(slot=self.slot, service=self.service,
                                   customer_name='Omar', customer_phone='01112345678')

    def test_slot_overlap_rejected_by_model(self):
        slot = TimeSlot(provider=self.provider, date=self.tomorrow,
                        start_time=datetime.time(10, 30), end_time=datetime.time(11, 30))
        with self.assertRaises(ValidationError):
            slot.full_clean()

    def test_slot_end_before_start_rejected_by_model(self):
        slot = TimeSlot(provider=self.provider, date=self.tomorrow,
                        start_time=datetime.time(15, 0), end_time=datetime.time(14, 0))
        with self.assertRaises(ValidationError):
            slot.full_clean()

    def test_booking_with_other_providers_service_rejected_by_model(self):
        other_user = User.objects.create_user('other', password='pass12345')
        other = ServiceProvider.objects.create(user=other_user, business_name='Other', slug='other')
        foreign = Service.objects.create(provider=other, name='Foreign', price=100)
        booking = Booking(slot=self.slot, service=foreign,
                          customer_name='Ali', customer_phone='01012345678')
        with self.assertRaises(ValidationError):
            booking.full_clean()


class AdminTests(BaseTestCase):

    def setUp(self):
        super().setUp()
        User.objects.create_superuser('boss', 'boss@example.com', 'pass12345')
        self.client.login(username='boss', password='pass12345')

    def test_admin_pages_load(self):
        for url in ['/admin/bookings/serviceprovider/', '/admin/bookings/service/',
                    '/admin/bookings/timeslot/', '/admin/bookings/booking/',
                    '/admin/bookings/booking/add/']:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_admin_cancel_action_frees_slot(self):
        self.book()
        booking = Booking.objects.get(slot=self.slot)
        self.client.post('/admin/bookings/booking/', {
            'action': 'cancel_selected_bookings',
            '_selected_action': [booking.id],
        })
        booking.refresh_from_db()
        self.slot.refresh_from_db()
        self.assertEqual(booking.status, Booking.STATUS_CANCELLED)
        self.assertFalse(self.slot.is_booked)

    def test_admin_add_booking_marks_slot_booked(self):
        self.client.post('/admin/bookings/booking/add/', {
            'slot': self.slot.id,
            'service': self.service.id,
            'customer_name': 'Ali',
            'customer_phone': '01012345678',
        })
        self.slot.refresh_from_db()
        self.assertTrue(self.slot.is_booked)
        self.assertEqual(Booking.objects.count(), 1)

    def test_admin_rejects_overlapping_slot(self):
        self.client.post('/admin/bookings/timeslot/add/', {
            'provider': self.provider.id,
            'date': self.tomorrow.strftime('%Y-%m-%d'),
            'start_time': '10:30',
            'end_time': '11:30',
        })
        self.assertEqual(TimeSlot.objects.count(), 1)


class DashboardTests(BaseTestCase):

    def test_dashboard_requires_login(self):
        response = self.client.get('/dashboard/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_dashboard_loads_for_provider(self):
        self.login()
        response = self.client.get('/dashboard/')
        self.assertEqual(response.status_code, 200)

    def test_dashboard_shows_booked_service(self):
        self.book()
        self.login()
        response = self.client.get('/dashboard/')
        self.assertContains(response, 'Session')


class AddSlotTests(BaseTestCase):

    def add(self, date, start, end):
        return self.client.post('/dashboard/add-slot/', {
            'date': date.strftime('%Y-%m-%d'),
            'start_time': start,
            'end_time': end,
        })

    def test_valid_slot_added(self):
        self.login()
        day_after = self.tomorrow + datetime.timedelta(days=1)
        self.add(day_after, '10:00', '11:00')
        self.assertEqual(TimeSlot.objects.count(), 2)

    def test_end_before_start_rejected(self):
        self.login()
        day_after = self.tomorrow + datetime.timedelta(days=1)
        self.add(day_after, '12:00', '11:00')
        self.assertEqual(TimeSlot.objects.count(), 1)

    def test_past_date_rejected(self):
        self.login()
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        self.add(yesterday, '10:00', '11:00')
        self.assertEqual(TimeSlot.objects.count(), 1)

    def test_overlapping_slot_rejected(self):
        self.login()
        self.add(self.tomorrow, '10:30', '11:30')  # بيتداخل مع 10:00-11:00
        self.assertEqual(TimeSlot.objects.count(), 1)


class BilingualContentTests(BaseTestCase):

    def setUp(self):
        super().setUp()
        self.provider.business_name_ar = 'كوتش'
        self.provider.save()
        self.service.name_ar = 'جلسة'
        self.service.save()

    def test_english_shows_english_names(self):
        with translation.override('en'):
            self.assertEqual(self.provider.display_name, 'Coach')
            self.assertEqual(self.service.display_name, 'Session')

    def test_arabic_shows_arabic_names(self):
        with translation.override('ar'):
            self.assertEqual(self.provider.display_name, 'كوتش')
            self.assertEqual(self.service.display_name, 'جلسة')

    def test_arabic_falls_back_to_english_when_empty(self):
        self.provider.business_name_ar = ''
        self.provider.save()
        with translation.override('ar'):
            self.assertEqual(self.provider.display_name, 'Coach')

class LayoutTests(BaseTestCase):
    """الـ navbar والرسائل والفوتر الموحدين في base.html"""

    def test_navbar_shows_login_for_visitors(self):
        response = self.client.get('/')
        self.assertContains(response, 'href="/accounts/login/"')
        self.assertNotContains(response, 'href="/dashboard/"')

    def test_navbar_shows_dashboard_for_provider(self):
        self.login()
        response = self.client.get('/')
        self.assertContains(response, 'href="/dashboard/"')
        self.assertContains(response, 'action="/accounts/logout/"')

    def test_navbar_shows_admin_link_only_for_staff(self):
        self.login()
        self.assertNotContains(self.client.get('/'), 'href="/admin/"')
        User.objects.create_superuser('boss', 'boss@example.com', 'pass12345')
        self.client.login(username='boss', password='pass12345')
        response = self.client.get('/')
        self.assertContains(response, 'href="/admin/"')
        self.assertNotContains(response, 'href="/dashboard/"')  # الأدمن مش صاحب خدمة

    def test_error_message_shown_once(self):
        """الرسالة بتظهر مرة واحدة بس (مش مكررة من base والصفحة)"""
        response = self.book({'name': 'Ali', 'phone': '123', 'service': self.service.id})
        self.assertEqual(response.content.decode().count('alert-danger'), 1)

    def test_success_message_on_dashboard(self):
        self.login()
        day_after = self.tomorrow + datetime.timedelta(days=1)
        response = self.client.post('/dashboard/add-slot/', {
            'date': day_after.strftime('%Y-%m-%d'), 'start_time': '10:00', 'end_time': '11:00',
        }, follow=True)
        self.assertContains(response, 'alert-success')

    def test_footer_on_every_page(self):
        for url in ['/', '/accounts/login/', '/book/coach/', f'/book/slot/{self.slot.id}/']:
            self.assertContains(self.client.get(url), 'site-footer', msg_prefix=url)


class HomePageTests(BaseTestCase):

    def test_home_lists_providers_from_database(self):
        response = self.client.get('/')
        self.assertContains(response, 'href="/book/coach/"')
        self.assertNotContains(response, 'muhamed-coach')  # مفيش لينك مكتوب ثابت

    def test_logged_in_user_redirected_from_login(self):
        self.login()
        response = self.client.get('/accounts/login/')
        self.assertRedirects(response, '/dashboard/')


class ServiceManagementTests(BaseTestCase):

    def test_add_service(self):
        self.login()
        response = self.client.post('/dashboard/add-service/', {
            'name': 'Online Session', 'name_ar': 'جلسة أونلاين', 'price': '200', 'duration_minutes': 45,
        })
        self.assertRedirects(response, '/dashboard/')
        service = Service.objects.get(name='Online Session')
        self.assertEqual(service.provider, self.provider)

    def test_add_service_rejects_bad_values(self):
        self.login()
        response = self.client.post('/dashboard/add-service/', {
            'name': '  ', 'price': '-5', 'duration_minutes': 1,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'is-invalid')
        self.assertEqual(Service.objects.count(), 1)

    def test_add_service_requires_login(self):
        response = self.client.get('/dashboard/add-service/')
        self.assertEqual(response.status_code, 302)

    def test_delete_unused_service(self):
        extra = Service.objects.create(provider=self.provider, name='Extra', price=50)
        self.login()
        self.client.post(f'/dashboard/delete-service/{extra.id}/')
        self.assertFalse(Service.objects.filter(id=extra.id).exists())

    def test_service_with_bookings_not_deleted(self):
        self.book()
        self.login()
        response = self.client.post(f'/dashboard/delete-service/{self.service.id}/', follow=True)
        self.assertTrue(Service.objects.filter(id=self.service.id).exists())
        self.assertContains(response, 'alert-danger')

    def test_cannot_delete_other_providers_service(self):
        other_user = User.objects.create_user('other', password='pass12345')
        other = ServiceProvider.objects.create(user=other_user, business_name='Other', slug='other')
        foreign = Service.objects.create(provider=other, name='Foreign', price=100)
        self.login()
        response = self.client.post(f'/dashboard/delete-service/{foreign.id}/')
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Service.objects.filter(id=foreign.id).exists())


class SlotDeleteTests(BaseTestCase):

    def test_delete_free_slot(self):
        self.login()
        self.client.post(f'/dashboard/delete-slot/{self.slot.id}/')
        self.assertFalse(TimeSlot.objects.filter(id=self.slot.id).exists())

    def test_booked_slot_not_deleted(self):
        self.book()
        self.login()
        self.client.post(f'/dashboard/delete-slot/{self.slot.id}/')
        self.assertTrue(TimeSlot.objects.filter(id=self.slot.id).exists())

    def test_slot_with_cancelled_history_not_deleted(self):
        """الميعاد اللي عليه حجز ملغي مايتمسحش عشان السجل مايضيعش"""
        self.book()
        Booking.objects.get(slot=self.slot).cancel()
        self.login()
        self.client.post(f'/dashboard/delete-slot/{self.slot.id}/')
        self.assertTrue(TimeSlot.objects.filter(id=self.slot.id).exists())

    def test_delete_requires_post(self):
        self.login()
        self.client.get(f'/dashboard/delete-slot/{self.slot.id}/')
        self.assertTrue(TimeSlot.objects.filter(id=self.slot.id).exists())

    def test_dashboard_stats(self):
        self.book()
        Booking.objects.get().confirm()
        self.login()
        stats = self.client.get('/dashboard/').context['stats']
        self.assertEqual(stats, {'pending': 0, 'confirmed': 1, 'available': 0, 'services': 1})


class EditTests(BaseTestCase):

    def test_edit_service(self):
        self.login()
        response = self.client.post(f'/dashboard/edit-service/{self.service.id}/', {
            'name': 'Session Plus', 'name_ar': 'جلسة بلس', 'price': '350', 'duration_minutes': 90,
        })
        self.assertRedirects(response, '/dashboard/')
        self.service.refresh_from_db()
        self.assertEqual((self.service.name, self.service.price, self.service.duration_minutes), ('Session Plus', 350, 90))
        self.assertEqual(Service.objects.count(), 1)  # اتعدلت، مش اتعمل واحدة جديدة

    def test_edit_service_form_prefilled(self):
        self.login()
        response = self.client.get(f'/dashboard/edit-service/{self.service.id}/')
        self.assertContains(response, 'value="Session"')

    def test_cannot_edit_other_providers_service(self):
        other_user = User.objects.create_user('other', password='pass12345')
        other = ServiceProvider.objects.create(user=other_user, business_name='Other', slug='other')
        foreign = Service.objects.create(provider=other, name='Foreign', price=100)
        self.login()
        response = self.client.get(f'/dashboard/edit-service/{foreign.id}/')
        self.assertEqual(response.status_code, 404)

    def test_edit_free_slot(self):
        self.login()
        response = self.client.post(f'/dashboard/edit-slot/{self.slot.id}/', {
            'date': self.tomorrow.strftime('%Y-%m-%d'), 'start_time': '10:30', 'end_time': '11:30',
        })
        self.assertRedirects(response, '/dashboard/')
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.start_time, datetime.time(10, 30))
        self.assertEqual(TimeSlot.objects.count(), 1)

    def test_edit_slot_form_prefilled(self):
        self.login()
        response = self.client.get(f'/dashboard/edit-slot/{self.slot.id}/')
        self.assertContains(response, 'value="10:00"')

    def test_edit_slot_overlap_rejected(self):
        TimeSlot.objects.create(provider=self.provider, date=self.tomorrow,
                                start_time=datetime.time(12, 0), end_time=datetime.time(13, 0))
        self.login()
        self.client.post(f'/dashboard/edit-slot/{self.slot.id}/', {
            'date': self.tomorrow.strftime('%Y-%m-%d'), 'start_time': '11:30', 'end_time': '12:30',
        })
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.start_time, datetime.time(10, 0))  # ماتغيرش

    def test_booked_slot_cannot_be_edited(self):
        self.book()
        self.login()
        response = self.client.post(f'/dashboard/edit-slot/{self.slot.id}/', {
            'date': self.tomorrow.strftime('%Y-%m-%d'), 'start_time': '15:00', 'end_time': '16:00',
        })
        self.assertRedirects(response, '/dashboard/')
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.start_time, datetime.time(10, 0))


class SearchTests(BaseTestCase):

    def setUp(self):
        super().setUp()
        self.book()  # حجز Ali 01012345678
        Booking.objects.get().confirm()
        second = TimeSlot.objects.create(provider=self.provider, date=self.tomorrow,
                                         start_time=datetime.time(12, 0), end_time=datetime.time(13, 0))
        self.client.post(f'/book/slot/{second.id}/', {'name': 'Mona', 'phone': '01198765432', 'service': self.service.id})
        Booking.objects.get(customer_name='Mona').cancel()
        self.login()

    def names(self, url):
        return [b.customer_name for b in self.client.get(url).context['bookings']]

    def test_search_bookings_by_name(self):
        self.assertEqual(self.names('/dashboard/?q=ali'), ['Ali'])

    def test_search_bookings_by_phone(self):
        self.assertEqual(self.names('/dashboard/?q=0119'), ['Mona'])

    def test_filter_bookings_by_status(self):
        self.assertEqual(self.names('/dashboard/?status=cancelled'), ['Mona'])
        self.assertEqual(self.names('/dashboard/?status=confirmed'), ['Ali'])

    def test_search_no_results_message(self):
        response = self.client.get('/dashboard/?q=nobody')
        self.assertContains(response, 'لا توجد حجوزات مطابقة للبحث.')

    def test_stats_not_affected_by_search(self):
        stats = self.client.get('/dashboard/?q=nobody').context['stats']
        self.assertEqual(stats['confirmed'], 1)

    def test_search_providers_on_home(self):
        other_user = User.objects.create_user('photo', password='pass12345')
        ServiceProvider.objects.create(user=other_user, business_name='Studio Photo', slug='studio')
        response = self.client.get('/?q=studio')
        self.assertEqual([p.slug for p in response.context['providers']], ['studio'])
        # البحث باسم خدمة بيرجّع صاحبها
        response = self.client.get('/?q=session')
        self.assertEqual([p.slug for p in response.context['providers']], ['coach'])


def image_file(name='shot.png', size=(60, 40), fmt='PNG'):
    buffer = io.BytesIO()
    Image.new('RGB', size, 'white').save(buffer, fmt)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/png')


class PaymentTests(BaseTestCase):
    """الدفع ومراجعة الحجز"""

    def setUp(self):
        super().setUp()
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        override = override_settings(MEDIA_ROOT=media.name)
        override.enable()
        self.addCleanup(override.disable)
        self.provider.vodafone_cash_number = '01011111111'
        self.provider.whatsapp_number = '01022222222'
        self.provider.save()

    def start(self):
        self.response = self.book()
        return Booking.objects.latest('id')

    def pay(self, booking, **changes):
        data = {'payment_method': 'vodafone_cash', 'transfer_from': '01033333333', 'receipt': image_file()}
        data.update(changes)
        return self.client.post(f'/book/pay/{booking.token}/', data)

    def slot_booked(self):
        self.slot.refresh_from_db()
        return self.slot.is_booked

    def age(self, booking):
        Booking.objects.filter(pk=booking.pk).update(
            created_at=timezone.now() - datetime.timedelta(minutes=Booking.HOLD_MINUTES + 1))

    def test_booking_goes_to_payment_and_holds_slot(self):
        booking = self.start()
        self.assertRedirects(self.response, f'/book/pay/{booking.token}/')
        self.assertEqual((booking.status, booking.amount), ('awaiting_payment', 300))
        self.assertTrue(self.slot_booked())
        self.assertContains(self.client.get(f'/book/pay/{booking.token}/'), '01011111111')

    def test_payment_moves_to_review(self):
        booking = self.start()
        response = self.pay(booking)
        self.assertRedirects(response, f'/book/status/{booking.token}/')
        booking.refresh_from_db()
        self.assertEqual((booking.status, booking.transfer_from), ('pending', '01033333333'))
        self.assertContains(self.client.get(f'/book/status/{booking.token}/'), 'جاري مراجعة حجزك')

    def test_bad_payment_data_rejected(self):
        booking = self.start()
        for bad in ({'transfer_from': '123'}, {'receipt': ''}, {'payment_method': 'instapay'},
                    {'receipt': SimpleUploadedFile('x.png', b'<script>alert(1)</script>', content_type='image/png')}):
            with self.subTest(bad=list(bad)):
                self.assertEqual(self.pay(booking, **bad).status_code, 200)
                booking.refresh_from_db()
                self.assertEqual(booking.status, 'awaiting_payment')

    def test_receipt_is_shrunk_and_reencoded(self):
        booking = self.start()
        self.pay(booking, receipt=image_file('evil.html.png', size=(4000, 2000)))
        booking.refresh_from_db()
        self.assertRegex(booking.receipt.name, r'^receipts/[0-9a-f]{32}\.jpg$')
        with Image.open(booking.receipt.path) as image:
            self.assertEqual((image.format, image.size), ('JPEG', (1600, 800)))

    def test_cannot_pay_twice(self):
        booking = self.start()
        self.pay(booking)
        self.pay(booking, transfer_from='01044444444')
        booking.refresh_from_db()
        self.assertEqual(booking.transfer_from, '01033333333')

    def test_expired_hold_frees_slot(self):
        booking = self.start()
        self.age(booking)
        self.client.get('/book/coach/')
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'expired')
        self.assertFalse(self.slot_booked())

    def test_late_payment_ok_if_slot_still_free(self):
        booking = self.start()
        self.age(booking)
        self.pay(booking)
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'pending')
        self.assertTrue(self.slot_booked())

    def test_late_payment_refused_if_slot_taken(self):
        first = self.start()
        self.age(first)
        second = self.start()
        self.assertNotEqual(first.pk, second.pk)
        self.pay(first)
        first.refresh_from_db()
        self.assertEqual(first.status, 'expired')

    def test_pending_never_expires(self):
        booking = self.start()
        self.pay(booking)
        self.age(booking)
        self.client.get('/book/coach/')
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'pending')

    def test_confirm(self):
        booking = self.start()
        self.pay(booking)
        self.login()
        self.client.post(f'/dashboard/confirm-booking/{booking.id}/')
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'confirmed')
        self.assertContains(self.client.get('/dashboard/'), 'https://wa.me/201012345678?text=')

    def test_reject_frees_slot(self):
        booking = self.start()
        self.pay(booking)
        self.login()
        self.client.post(f'/dashboard/reject-booking/{booking.id}/')
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'rejected')
        self.assertFalse(self.slot_booked())
        # رفض أو تأكيد تاني مايغيرش حاجة
        self.client.post(f'/dashboard/confirm-booking/{booking.id}/')
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'rejected')

    def test_cannot_confirm_before_payment_or_by_get(self):
        booking = self.start()
        self.login()
        self.client.post(f'/dashboard/confirm-booking/{booking.id}/')
        self.client.get(f'/dashboard/reject-booking/{booking.id}/')
        booking.refresh_from_db()
        self.assertEqual(booking.status, 'awaiting_payment')

    def test_other_provider_cannot_review_or_see_receipt(self):
        booking = self.start()
        self.pay(booking)
        other = User.objects.create_user('other', password='pass12345')
        ServiceProvider.objects.create(user=other, business_name='Other', slug='other')
        receipt = f'/dashboard/receipt/{booking.id}/'
        self.assertEqual(self.client.get(receipt).status_code, 302)  # من غير تسجيل دخول
        self.client.force_login(other)
        self.assertEqual(self.client.get(receipt).status_code, 404)
        self.assertEqual(self.client.post(f'/dashboard/confirm-booking/{booking.id}/').status_code, 404)
        self.login()
        response = self.client.get(receipt)
        self.assertEqual((response.status_code, response['Content-Type']), (200, 'image/jpeg'))
        response.close()

    def test_booked_slot_visible_without_customer_data(self):
        booking = self.start()
        response = self.client.get('/book/coach/')
        self.assertContains(response, 'جاري الحجز')
        self.assertNotContains(response, f'/book/slot/{self.slot.id}/')
        self.pay(booking)
        booking.refresh_from_db()
        booking.confirm()
        response = self.client.get('/book/coach/')
        self.assertContains(response, 'محجوز')
        self.assertNotContains(response, 'Ali')

    def test_expired_booking_does_not_block_delete(self):
        self.age(self.start())
        self.login()
        self.client.get('/dashboard/')
        self.client.post(f'/dashboard/delete-service/{self.service.id}/')
        self.assertFalse(Service.objects.exists())

    def test_payment_settings(self):
        self.login()
        url = '/dashboard/payment-settings/'
        self.assertEqual(self.client.post(url, {'vodafone_cash_number': '99'}).status_code, 200)
        self.client.post(url, {'vodafone_cash_number': '01055555555', 'instapay_address': 'me@instapay'})
        self.provider.refresh_from_db()
        self.assertEqual(self.provider.vodafone_cash_number, '01055555555')

    def test_support_whatsapp_button(self):
        self.assertContains(self.client.get('/book/coach/'), 'https://wa.me/201022222222')
        self.assertNotContains(self.client.get('/'), 'wa.me')
        with self.settings(SUPPORT_WHATSAPP='01066666666'):
            self.assertContains(self.client.get('/'), 'https://wa.me/201066666666')
