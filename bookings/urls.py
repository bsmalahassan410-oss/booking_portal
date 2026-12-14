from django.urls import path
from . import views

urlpatterns = [
    # لازم يبقى قبل 'book/<slug:slug>/' لأن كلمة success نفسها تنفع تبقى slug
    path('book/success/', views.booking_success, name='booking_success'),
    path('book/slot/<int:slot_id>/', views.book_slot, name='book_slot'),
    path('book/<slug:slug>/', views.provider_booking_page, name='provider_booking'),
    path('dashboard/', views.provider_dashboard, name='provider_dashboard'),
    path('dashboard/add-slot/', views.add_time_slot, name='add_time_slot'),
    path('dashboard/edit-slot/<int:slot_id>/', views.edit_time_slot, name='edit_time_slot'),
    path('dashboard/cancel-booking/<int:booking_id>/', views.cancel_booking, name='cancel_booking'),
    path('dashboard/delete-slot/<int:slot_id>/', views.delete_time_slot, name='delete_time_slot'),
    path('dashboard/add-service/', views.add_service, name='add_service'),
    path('dashboard/edit-service/<int:service_id>/', views.edit_service, name='edit_service'),
    path('dashboard/delete-service/<int:service_id>/', views.delete_service, name='delete_service'),
]
