import datetime

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from bookings.models import ServiceProvider, Service, TimeSlot


class Command(BaseCommand):
    help = "إنشاء بيانات تجريبية للمشروع (مدرب + خدمات + مواعيد)"

    def handle(self, *args, **options):
        # 1) حساب الأدمن (للدكتور) - على الجهاز بس!
        # الباسورد ده مكتوب في الـ README، فلو اتعمل على السيرفر أي حد هيدخل لوحة الأدمن.
        # على السيرفر اعملي الأدمن بنفسك بأمر: python manage.py createsuperuser
        if not settings.DEBUG:
            self.stdout.write(self.style.WARNING(
                "تم تخطي إنشاء الأدمن التجريبي لأن DEBUG=False. استخدمي: python manage.py createsuperuser"
            ))
        elif not User.objects.filter(username='admin').exists():
            User.objects.create_superuser('admin', 'admin@example.com', 'admin12345')
            self.stdout.write("تم إنشاء الأدمن: admin / admin12345")

        # 2) حساب المدرب
        user, created = User.objects.get_or_create(username='coach')
        if created:
            user.set_password('coach12345')
            user.save()
            self.stdout.write("تم إنشاء المدرب: coach / coach12345")

        provider, _ = ServiceProvider.objects.get_or_create(
            user=user,
            defaults={
                'business_name': 'Coach Mohamed',
                'business_name_ar': 'كوتش محمد',
                'bio': 'Certified fitness coach. Book your session now.',
                'bio_ar': 'مدرب لياقة بدنية معتمد، احجز جلستك الآن.',
                'slug': 'muhamed-coach',
                # رقم وهمي للتجربة على الجهاز بس. على السيرفر صاحب الخدمة بيكتب رقمه الحقيقي
                **({'vodafone_cash_number': '01000000000', 'whatsapp_number': '01000000000'}
                   if settings.DEBUG else {}),
            },
        )

        # 3) الخدمات
        if not provider.services.exists():
            Service.objects.create(
                provider=provider,
                name='Personal Training Session',
                name_ar='جلسة تدريب فردية',
                price=300,
                duration_minutes=60,
            )
            Service.objects.create(
                provider=provider,
                name='Nutrition Consultation',
                name_ar='استشارة تغذية',
                price=150,
                duration_minutes=30,
            )

        # 4) مواعيد الأيام الجاية
        today = timezone.localdate()
        for days in range(1, 4):
            day = today + datetime.timedelta(days=days)
            for hour in (10, 12, 14):
                TimeSlot.objects.get_or_create(
                    provider=provider,
                    date=day,
                    start_time=datetime.time(hour, 0),
                    defaults={'end_time': datetime.time(hour + 1, 0)},
                )

        self.stdout.write(self.style.SUCCESS("تمت إضافة البيانات التجريبية بنجاح"))