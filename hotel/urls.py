from django.urls import path
from django.contrib.auth import views as auth_views

from . import views
from .forms import LoginForm


urlpatterns = [
    path('', views.home, name='home'),

    path(
        'login/',
        auth_views.LoginView.as_view(
            template_name='hotel/login.html',
            authentication_form=LoginForm
        ),
        name='login'
    ),

    path(
        'logout/',
        auth_views.LogoutView.as_view(),
        name='logout'
    ),

    path('register/', views.register, name='register'),

    path('guest/', views.guest_dashboard, name='guest_dashboard'),

    path('administrator/', views.admin_dashboard, name='admin_dashboard'),

    path('manager/', views.manager_dashboard, name='manager_dashboard'),

    path('staff/', views.staff_dashboard, name='staff_dashboard'),

    path('rooms/', views.room_list, name='room_list'),

    path('rooms/create/', views.room_create, name='room_create'),

    path('rooms/types/create/', views.room_type_create, name='room_type_create'),

    path('rooms/<int:room_id>/', views.room_detail, name='room_detail'),

    path('rates/', views.rate_list, name='rate_list'),

    path('rates/create/', views.rate_create, name='rate_create'),

    path('rates/<int:rate_id>/edit/', views.rate_edit, name='rate_edit'),

    path('rates/<int:rate_id>/deactivate/', views.rate_deactivate, name='rate_deactivate'),

    path('search/', views.room_search, name='room_search'),

    path('booking/checkout/<int:room_id>/', views.booking_checkout, name='booking_checkout'),

    path('bookings/', views.booking_list, name='booking_list'),

    path('bookings/<int:booking_id>/', views.booking_detail, name='booking_detail'),

    path('bookings/<int:booking_id>/cancel/', views.booking_cancel, name='booking_cancel'),

    path('bookings/<int:booking_id>/change/', views.booking_change, name='booking_change'),

    path('bookings/<int:booking_id>/precheckin/', views.booking_precheckin, name='booking_precheckin'),

    path('bookings/<int:booking_id>/services/', views.booking_services, name='booking_services'),

    path('administration/bookings/', views.admin_booking_list, name='admin_booking_list'),

    path('administration/bookings/<int:booking_id>/', views.admin_booking_detail, name='admin_booking_detail'),

    path('administration/bookings/<int:booking_id>/checkin/', views.booking_checkin, name='booking_checkin'),

    path('administration/bookings/<int:booking_id>/checkout/', views.admin_booking_checkout, name='admin_booking_checkout'),

    path('administration/tasks/', views.admin_task_list, name='admin_task_list'),

    path('administration/tasks/<int:task_id>/assign/', views.admin_task_assign, name='admin_task_assign'),

    path('staff/tasks/', views.staff_task_list, name='staff_task_list'),

    path('staff/tasks/<int:task_id>/status/', views.staff_task_status, name='staff_task_status'),

    path('administration/bookings/ota/create/', views.admin_ota_create, name='admin_ota_create'),

    path('administration/bookings/<int:booking_id>/ota/cancel/', views.admin_ota_cancel, name='admin_ota_cancel'),
]