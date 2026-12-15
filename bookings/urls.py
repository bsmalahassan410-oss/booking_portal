from django.urls import path
from . import views

urlpatterns = [
    # لازم يبقى قبل 'book/<slug:slug>/' لأن كلمة success نفسها تنفع تبقى slug
    path('book/pay/<uuid:token>/', views.booking_payment, name='booking_payment'),
    path('book/status/<uuid:token>/', views.booking_status, name='booking_status'),
    path('book/slot/<int:slot_id>/', views.book_slot, name='book_slot'),
    path('book/<slug:slug>/', views.provider_booking_page, name='provider_booking'),
    path('dashboard/', views.provider_dashboard, name='provider_dashboard'),
    path('dashboard/add-slot/', views.add_time_slot, name='add_time_slot'),
    path('dashboard/edit-slot/<int:slot_id>/', views.edit_time_slot, name='edit_time_slot'),
    path('dashboard/confirm-booking/<int:booking_id>/', views.review_booking, {'decision': 'confirm'}, name='confirm_booking'),
    path('dashboard/reject-booking/<int:booking_id>/', views.review_booking, {'decision': 'reject'}, name='reject_booking'),
    path('dashboard/receipt/<int:booking_id>/', views.booking_receipt, name='booking_receipt'),
    path('dashboard/payment-settings/', views.payment_settings, name='payment_settings'),
    path('dashboard/cancel-booking/<int:booking_id>/', views.cancel_booking, name='cancel_booking'),
    path('dashboard/delete-slot/<int:slot_id>/', views.delete_time_slot, name='delete_time_slot'),
    path('dashboard/add-service/', views.add_service, name='add_service'),
    path('dashboard/edit-service/<int:service_id>/', views.edit_service, name='edit_service'),
    path('dashboard/delete-service/<int:service_id>/', views.delete_service, name='delete_service'),
]
