from datetime import date, timedelta
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
from unittest.mock import patch

from cryptography.fernet import Fernet

from django.test import TestCase, TransactionTestCase, override_settings
from django.db import IntegrityError, transaction, connections
from django.utils import timezone
from django.urls import reverse
from django.core.exceptions import ValidationError

from .models import (
    User, RoomType, Room, RoomStatusHistory,
    Guest, Rate, Booking, Service, Task,
    Payment, BookingRateSegment
)

from .services.pricing import (
    find_rate,
    calculate_total,
    calculate_stay
)

from .services.reservations import (
    search_rooms,
    available_rooms,
    quote_room,
    quote_snapshot,
    create_direct_booking,
    cancellation_deadline,
    can_cancel_booking,
    cancel_booking,
    booking_snapshot,
    change_booking_dates,
    scheduled_checkin
)

from .services.encryption import decrypt_document

from .services.precheckin import (
    can_precheckin,
    complete_precheckin
)

from .services.guest_services import (
    can_order_services,
    order_service
)

from .services.checkin import (
    can_checkin,
    checkin_rooms,
    requires_guest_document,
    complete_checkin
)

from .services.inventory import change_room_status

from .services.checkout import (
    can_checkout,
    unfinished_service_tasks,
    complete_checkout
)

from .services.tasks import (
    is_task_overdue,
    assign_task,
    change_task_status
)

from .services.ota import (
    create_ota_booking,
    can_cancel_ota,
    cancel_ota_booking
)

class UserModelTest(TestCase):

    def test_create_guest(self):
        user = User.objects.create_user(
            email='guest@example.com',
            password='TestPassword123'
        )

        self.assertEqual(user.role, User.Role.GUEST)
        self.assertTrue(user.check_password('TestPassword123'))
        self.assertNotEqual(user.password, 'TestPassword123')

    def test_create_manager(self):
        user = User.objects.create_user(
            email='manager@example.com',
            password='TestPassword123',
            role=User.Role.MANAGER
        )

        self.assertEqual(user.role, User.Role.MANAGER)

class RoomModelTest(TestCase):

    def setUp(self):
        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.room = Room.objects.create(
            number='101',
            room_type=self.room_type
        )

    def test_default_room_status(self):
        self.assertEqual(self.room.status, Room.Status.FREE)

    def test_unique_room_number(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Room.objects.create(
                    number='101',
                    room_type=self.room_type
                )

    def test_invalid_capacity(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                RoomType.objects.create(
                    name='Некорректная категория',
                    capacity=0
                )

    def test_room_status_history(self):
        history = RoomStatusHistory.objects.create(
            room=self.room,
            old_status=Room.Status.FREE,
            new_status=Room.Status.CLEANING
        )

        self.assertEqual(self.room.history.count(), 1)
        self.assertEqual(history.new_status, Room.Status.CLEANING)

class BookingModelTest(TestCase):

    def setUp(self):
        self.guest = Guest.objects.create(
            full_name='Тестовый гость'
        )

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.room = Room.objects.create(
            number='101',
            room_type=self.room_type
        )

        self.rate = Rate.objects.create(
            room_type=self.room_type,
            name='Базовый тариф',
            night_price=Decimal('3000.00'),
            valid_from=date(2026, 1, 1),
            valid_to=date(2027, 1, 1)
        )

    def create_booking(self, **kwargs):
        data = {
            'guest': self.guest,
            'room': self.room,
            'rate': self.rate,
            'arrival': date(2026, 12, 21),
            'departure': date(2026, 12, 23),
            'total_amount': Decimal('6000.00')
        }

        data.update(kwargs)

        return Booking.objects.create(**data)

    def test_create_booking(self):
        booking = self.create_booking()

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )
        self.assertEqual(booking.total_amount, Decimal('6000.00'))

    def test_invalid_booking_dates(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_booking(
                    departure=date(2026, 12, 20)
                )

    def test_negative_rate_price(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.rate.night_price = Decimal('-100.00')
                self.rate.save()

    def test_ota_without_reference(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_booking(
                    source=Booking.Source.OTA
                )

    def test_duplicate_ota_reference(self):
        self.create_booking(
            source=Booking.Source.OTA,
            external_ref='channel:123'
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_booking(
                    source=Booking.Source.OTA,
                    external_ref='channel:123'
                )

    def test_document_without_consent(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Guest.objects.create(
                    full_name='Тестовый гость',
                    document_data=b'test_data'
                )

class ServiceTaskPaymentTest(TestCase):

    def setUp(self):
        self.guest = Guest.objects.create(
            full_name='Тестовый гость'
        )

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.room = Room.objects.create(
            number='101',
            room_type=self.room_type
        )

        self.rate = Rate.objects.create(
            room_type=self.room_type,
            name='Базовый тариф',
            night_price=Decimal('3000.00'),
            valid_from=date(2026, 1, 1),
            valid_to=date(2027, 1, 1)
        )

        self.booking = Booking.objects.create(
            guest=self.guest,
            room=self.room,
            rate=self.rate,
            arrival=date(2026, 12, 21),
            departure=date(2026, 12, 23),
            total_amount=Decimal('6000.00')
        )

        self.service = Service.objects.create(
            name='Завтрак',
            price=Decimal('500.00')
        )

    def test_create_service_task(self):
        task = Task.objects.create(
            room=self.room,
            booking=self.booking,
            service=self.service,
            kind=Task.Kind.DELIVERY,
            description='Доставка завтрака',
            quantity=1,
            unit_price=Decimal('500.00'),
            due_at=timezone.now()
        )

        self.assertEqual(task.status, Task.Status.CREATED)

    def test_service_task_without_quantity(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Task.objects.create(
                    room=self.room,
                    booking=self.booking,
                    service=self.service,
                    kind=Task.Kind.DELIVERY,
                    description='Некорректный заказ',
                    due_at=timezone.now()
                )

    def test_completed_task_without_timestamp(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Task.objects.create(
                    room=self.room,
                    kind=Task.Kind.CLEANING,
                    status=Task.Status.COMPLETED,
                    description='Уборка номера',
                    due_at=timezone.now()
                )

    def test_negative_service_price(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Service.objects.create(
                    name='Некорректная услуга',
                    price=Decimal('-100.00')
                )

    def create_payment(self, key):
        return Payment.objects.create(
            booking=self.booking,
            amount=Decimal('6000.00'),
            method=Payment.Method.ONLINE,
            status=Payment.Status.PAID,
            provider_ref=f'sim-{key}',
            idempotency_key=key,
            paid_at=timezone.now()
        )

    def test_create_payment(self):
        payment = self.create_payment('test-key-1')

        self.assertEqual(payment.status, Payment.Status.PAID)

    def test_duplicate_paid_payment(self):
        self.create_payment('test-key-1')

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.create_payment('test-key-2')

    def test_payment_after_full_refund(self):
        payment = self.create_payment('test-key-1')

        payment.status = Payment.Status.REFUNDED
        payment.refunded_at = timezone.now()
        payment.save()

        new_payment = self.create_payment('test-key-2')

        self.assertEqual(
            new_payment.status,
            Payment.Status.PAID
        )

class AuthenticationTest(TestCase):

    def setUp(self):
        self.password = 'HotelFlowTest123!'

        self.user = User.objects.create_user(
            email='guest@example.com',
            password=self.password
        )

    def test_registration(self):
        response = self.client.post(
            reverse('register'),
            {
                'email': 'newguest@example.com',
                'full_name': 'Тестовый гость',
                'password1': self.password,
                'password2': self.password
            },
            follow=True
        )

        user = User.objects.get(email='newguest@example.com')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(user.role, User.Role.GUEST)
        self.assertTrue(
            Guest.objects.filter(user=user).exists()
        )

    def test_duplicate_email_registration(self):
        response = self.client.post(
            reverse('register'),
            {
                'email': 'guest@example.com',
                'full_name': 'Тестовый гость',
                'password1': self.password,
                'password2': self.password
            }
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            User.objects.filter(
                email='guest@example.com'
            ).count(),
            1
        )

    def test_login(self):
        response = self.client.post(
            reverse('login'),
            {
                'username': self.user.email,
                'password': self.password
            },
            follow=True
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'Личный кабинет гостя'
        )

    def test_invalid_password(self):
        response = self.client.post(
            reverse('login'),
            {
                'username': self.user.email,
                'password': 'wrong_password'
            }
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            '_auth_user_id',
            self.client.session
        )

    def test_logout(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse('logout'))

        self.assertRedirects(response, reverse('login'))

    def test_unauthenticated_access(self):
        response = self.client.get(
            reverse('admin_dashboard')
        )

        self.assertEqual(response.status_code, 302)

    def test_role_access(self):
        dashboards = {
            User.Role.GUEST: 'guest_dashboard',
            User.Role.ADMIN: 'admin_dashboard',
            User.Role.MANAGER: 'manager_dashboard',
            User.Role.STAFF: 'staff_dashboard'
        }

        for role, dashboard in dashboards.items():

            user = User.objects.create_user(
                email=f'test-{role}@example.com',
                password=self.password,
                role=role
            )

            self.client.force_login(user)

            for page in dashboards.values():

                with self.subTest(role=role, page=page):
                    response = self.client.get(
                        reverse(page)
                    )

                    expected = 200 if page == dashboard else 403

                    self.assertEqual(
                        response.status_code,
                        expected
                    )

class RoomInventoryTest(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user(
            email='inventory-admin@example.com',
            password='HotelFlowTest123!',
            role=User.Role.ADMIN
        )

        self.client.force_login(self.admin)

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.room = Room.objects.create(
            number='101',
            room_type=self.room_type
        )

    def test_room_list(self):
        response = self.client.get(reverse('room_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '101')
        self.assertContains(response, 'Стандарт')

    def test_create_room_type(self):
        response = self.client.post(
            reverse('room_type_create'),
            {
                'name': 'Люкс',
                'capacity': 4,
                'description': 'Номер повышенной комфортности'
            }
        )

        self.assertRedirects(response, reverse('room_list'))
        self.assertTrue(
            RoomType.objects.filter(name='Люкс').exists()
        )

    def test_create_room(self):
        response = self.client.post(
            reverse('room_create'),
            {
                'number': '102',
                'room_type': self.room_type.pk,
                'active': 'on'
            }
        )

        self.assertRedirects(response, reverse('room_list'))

        room = Room.objects.get(number='102')
        self.assertEqual(room.status, Room.Status.FREE)

    def test_duplicate_room(self):
        response = self.client.post(
            reverse('room_create'),
            {
                'number': '101',
                'room_type': self.room_type.pk,
                'active': 'on'
            }
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Room.objects.filter(number='101').count(),
            1
        )

    def test_change_room_status(self):
        response = self.client.post(
            reverse('room_detail', args=[self.room.pk]),
            {'status': Room.Status.CLEANING}
        )

        self.assertRedirects(
            response,
            reverse('room_detail', args=[self.room.pk])
        )

        self.room.refresh_from_db()

        self.assertEqual(self.room.status, Room.Status.CLEANING)

        history = self.room.history.get()

        self.assertEqual(history.old_status, Room.Status.FREE)
        self.assertEqual(history.new_status, Room.Status.CLEANING)
        self.assertEqual(history.actor, self.admin)

    def test_cannot_free_room_with_active_booking(self):
        self.room.status = Room.Status.CLEANING
        self.room.save()

        guest = Guest.objects.create(
            full_name='Тестовый гость'
        )

        rate = Rate.objects.create(
            room_type=self.room_type,
            name='Базовый тариф',
            night_price=Decimal('3000.00'),
            valid_from=date(2026, 1, 1),
            valid_to=date(2027, 1, 1)
        )

        Booking.objects.create(
            guest=guest,
            room=self.room,
            rate=rate,
            arrival=date(2026, 12, 21),
            departure=date(2026, 12, 23),
            total_amount=Decimal('6000.00')
        )

        response = self.client.post(
            reverse('room_detail', args=[self.room.pk]),
            {'status': Room.Status.FREE}
        )

        self.assertEqual(response.status_code, 200)

        self.room.refresh_from_db()

        self.assertEqual(self.room.status, Room.Status.CLEANING)
        self.assertEqual(self.room.history.count(), 0)
        self.assertContains(
            response,
            'У номера есть активное бронирование.'
        )

    def test_guest_cannot_manage_rooms(self):
        guest = User.objects.create_user(
            email='inventory-guest@example.com',
            password='HotelFlowTest123!'
        )

        self.client.force_login(guest)

        response = self.client.get(reverse('room_list'))

        self.assertEqual(response.status_code, 403)

class RateManagementTest(TestCase):

    def setUp(self):
        self.manager = User.objects.create_user(
            email='rate-manager@example.com',
            password='HotelFlowTest123!',
            role=User.Role.MANAGER
        )

        self.client.force_login(self.manager)

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.today = timezone.localdate()

    def rate_data(self, **kwargs):

        data = {
            'room_type': self.room_type.pk,
            'name': 'Базовый',
            'night_price': Decimal('3000.00'),
            'valid_from': self.today,
            'valid_to': self.today + timedelta(days=10),
            'free_cancel_hours': 24
        }

        data.update(kwargs)

        return data

    def create_rate(self):

        return Rate.objects.create(
            room_type=self.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=self.today,
            valid_to=self.today + timedelta(days=10),
            free_cancel_hours=24
        )

    def test_create_rate(self):
        response = self.client.post(
            reverse('rate_create'),
            self.rate_data()
        )

        self.assertRedirects(response, reverse('rate_list'))
        self.assertEqual(Rate.objects.count(), 1)

    def test_overlapping_rates(self):
        self.create_rate()

        response = self.client.post(
            reverse('rate_create'),
            self.rate_data(name='Летний')
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Rate.objects.count(), 1)

    def test_adjacent_rate_periods(self):
        self.create_rate()

        response = self.client.post(
            reverse('rate_create'),
            self.rate_data(
                name='Следующий тариф',
                valid_from=self.today + timedelta(days=10),
                valid_to=self.today + timedelta(days=20)
            )
        )

        self.assertRedirects(response, reverse('rate_list'))
        self.assertEqual(Rate.objects.count(), 2)

    def test_rates_for_different_categories(self):
        self.create_rate()

        another_type = RoomType.objects.create(
            name='Люкс',
            capacity=4
        )

        response = self.client.post(
            reverse('rate_create'),
            self.rate_data(room_type=another_type.pk)
        )

        self.assertRedirects(response, reverse('rate_list'))
        self.assertEqual(Rate.objects.count(), 2)

    def test_expired_rate_creation(self):
        for end_date in [
            self.today - timedelta(days=1),
            self.today
        ]:
            with self.subTest(end_date=end_date):
                response = self.client.post(
                    reverse('rate_create'),
                    self.rate_data(
                        valid_from=self.today - timedelta(days=10),
                        valid_to=end_date
                    )
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(Rate.objects.count(), 0)

    def test_rate_versioning(self):
        old_rate = self.create_rate()

        response = self.client.post(
            reverse('rate_edit', args=[old_rate.pk]),
            self.rate_data(
                night_price=Decimal('3500.00')
            )
        )

        self.assertRedirects(response, reverse('rate_list'))

        old_rate.refresh_from_db()

        self.assertFalse(old_rate.active)
        self.assertEqual(
            old_rate.night_price,
            Decimal('3000.00')
        )

        new_rate = Rate.objects.get(active=True)

        self.assertEqual(
            new_rate.night_price,
            Decimal('3500.00')
        )

    def test_deactivate_and_create_rate(self):
        rate = self.create_rate()

        self.client.post(
            reverse('rate_deactivate', args=[rate.pk])
        )

        rate.refresh_from_db()
        self.assertFalse(rate.active)

        response = self.client.post(
            reverse('rate_create'),
            self.rate_data(name='Новый тариф')
        )

        self.assertRedirects(response, reverse('rate_list'))
        self.assertEqual(
            Rate.objects.filter(active=True).count(),
            1
        )

    def test_find_rate_and_calculate_total(self):
        rate = self.create_rate()

        arrival = self.today + timedelta(days=1)
        departure = self.today + timedelta(days=4)

        selected_rate = find_rate(
            self.room_type.pk,
            arrival,
            departure
        )

        self.assertEqual(selected_rate, rate)

        self.assertEqual(
            calculate_total(selected_rate, arrival, departure),
            Decimal('9000.00')
        )

    def test_automatic_rate_expiration(self):
        rate = Rate.objects.create(
            room_type=self.room_type,
            name='Истёкший тариф',
            night_price=Decimal('2000.00'),
            valid_from=self.today - timedelta(days=10),
            valid_to=self.today,
            active=True
        )

        self.client.get(reverse('rate_list'))

        rate.refresh_from_db()

        self.assertFalse(rate.active)

    def test_admin_cannot_manage_rates(self):
        admin = User.objects.create_user(
            email='rate-admin@example.com',
            password='HotelFlowTest123!',
            role=User.Role.ADMIN
        )

        self.client.force_login(admin)

        response = self.client.get(reverse('rate_list'))

        self.assertEqual(response.status_code, 403)

class RoomSearchTest(TestCase):

    def setUp(self):
        self.today = timezone.localdate()

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.room = Room.objects.create(
            number='101',
            room_type=self.room_type
        )

        self.rate = Rate.objects.create(
            room_type=self.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=self.today,
            valid_to=self.today + timedelta(days=5),
            free_cancel_hours=24
        )

    def create_second_rate(self):

        return Rate.objects.create(
            room_type=self.room_type,
            name='Повышенный',
            night_price=Decimal('3500.00'),
            valid_from=self.today + timedelta(days=5),
            valid_to=self.today + timedelta(days=11),
            free_cancel_hours=48
        )

    def create_booking(self):

        guest = Guest.objects.create(
            full_name='Тестовый гость'
        )

        return Booking.objects.create(
            guest=guest,
            room=self.room,
            rate=self.rate,
            arrival=self.today + timedelta(days=1),
            departure=self.today + timedelta(days=3),
            total_amount=Decimal('6000.00')
        )

    def test_search_single_rate(self):

        results = search_rooms(
            self.today + timedelta(days=1),
            self.today + timedelta(days=4)
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(
            results[0]['total'],
            Decimal('9000.00')
        )

    def test_search_multiple_rates(self):

        second_rate = self.create_second_rate()

        arrival = self.today + timedelta(days=3)
        departure = self.today + timedelta(days=7)

        results = search_rooms(arrival, departure)

        self.assertEqual(len(results), 1)
        self.assertEqual(len(results[0]['segments']), 2)
        self.assertEqual(
            results[0]['total'],
            Decimal('13000.00')
        )

        quote = calculate_stay(
            [self.rate, second_rate],
            arrival,
            departure
        )

        self.assertEqual(quote['cancel_hours'], 48)

    def test_search_without_full_rate_coverage(self):

        results = search_rooms(
            self.today + timedelta(days=3),
            self.today + timedelta(days=7)
        )

        self.assertEqual(len(results), 0)

    def test_room_under_repair(self):

        self.room.status = Room.Status.REPAIR
        self.room.save()

        results = search_rooms(
            self.today + timedelta(days=1),
            self.today + timedelta(days=3)
        )

        self.assertEqual(len(results), 0)

    def test_overlapping_booking(self):

        self.create_booking()

        results = search_rooms(
            self.today + timedelta(days=2),
            self.today + timedelta(days=4)
        )

        self.assertEqual(len(results), 0)

    def test_search_after_previous_checkout(self):

        self.create_booking()

        results = search_rooms(
            self.today + timedelta(days=3),
            self.today + timedelta(days=5)
        )

        self.assertEqual(len(results), 1)

    def test_invalid_search_dates(self):

        with self.assertRaises(ValidationError):
            search_rooms(
                self.today - timedelta(days=1),
                self.today + timedelta(days=1)
            )

        with self.assertRaises(ValidationError):
            search_rooms(
                self.today + timedelta(days=2),
                self.today + timedelta(days=1)
            )

    def test_guest_search_page(self):

        user = User.objects.create_user(
            email='search-guest@example.com',
            password='HotelFlowTest123!'
        )

        self.client.force_login(user)

        response = self.client.get(
            reverse('room_search'),
            {
                'arrival': (
                    self.today + timedelta(days=1)
                ).isoformat(),
                'departure': (
                    self.today + timedelta(days=3)
                ).isoformat()
            }
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '101')
        self.assertEqual(
            response.context['results'][0]['total'],
            Decimal('6000.00')
        )

    def test_manager_cannot_search_as_guest(self):

        manager = User.objects.create_user(
            email='search-manager@example.com',
            password='HotelFlowTest123!',
            role=User.Role.MANAGER
        )

        self.client.force_login(manager)

        response = self.client.get(reverse('room_search'))

        self.assertEqual(response.status_code, 403)


class BookingCheckoutTest(TestCase):

    def setUp(self):

        self.today = timezone.localdate()

        self.user = User.objects.create_user(
            email='booking-guest@example.com',
            password='HotelFlowTest123!'
        )

        self.guest = Guest.objects.create(
            user=self.user,
            full_name='Тестовый гость',
            email=self.user.email
        )

        self.client.force_login(self.user)

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        self.room = Room.objects.create(
            number='101',
            room_type=self.room_type
        )

        self.rate = Rate.objects.create(
            room_type=self.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=self.today,
            valid_to=self.today + timedelta(days=5),
            free_cancel_hours=24
        )

        Rate.objects.create(
            room_type=self.room_type,
            name='Повышенный',
            night_price=Decimal('3500.00'),
            valid_from=self.today + timedelta(days=5),
            valid_to=self.today + timedelta(days=10),
            free_cancel_hours=48
        )

        self.arrival = self.today + timedelta(days=3)
        self.departure = self.today + timedelta(days=7)

    def checkout_token(self):

        response = self.client.get(
            reverse('booking_checkout', args=[self.room.pk]),
            {
                'arrival': self.arrival.isoformat(),
                'departure': self.departure.isoformat()
            }
        )

        self.assertEqual(response.status_code, 200)

        return response.context['token']

    def pay(self, token):

        return self.client.post(
            reverse('booking_checkout', args=[self.room.pk]),
            {
                'token': token,
                'action': 'pay'
            }
        )

    def test_successful_booking(self):

        response = self.pay(self.checkout_token())

        booking = Booking.objects.get()

        self.assertRedirects(
            response,
            reverse('booking_detail', args=[booking.pk])
        )

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )

        self.assertEqual(
            booking.total_amount,
            Decimal('13000.00')
        )

        self.assertEqual(booking.cancel_hours, 48)
        self.assertEqual(booking.rate_segments.count(), 2)

        payment = booking.payments.get()

        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(payment.amount, Decimal('13000.00'))

    def test_cancel_checkout(self):

        self.client.post(
            reverse('booking_checkout', args=[self.room.pk]),
            {
                'token': self.checkout_token(),
                'action': 'fail'
            }
        )

        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

    def test_repeated_payment(self):

        token = self.checkout_token()

        self.pay(token)
        self.pay(token)

        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)

    def test_price_changed_before_payment(self):

        token = self.checkout_token()

        self.rate.night_price = Decimal('4000.00')
        self.rate.save()

        response = self.pay(token)

        self.assertRedirects(response, reverse('room_search'))
        self.assertEqual(Booking.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

    def test_room_became_unavailable(self):

        token = self.checkout_token()

        another_guest = Guest.objects.create(
            full_name='Другой гость'
        )

        Booking.objects.create(
            guest=another_guest,
            room=self.room,
            rate=self.rate,
            arrival=self.arrival,
            departure=self.departure,
            total_amount=Decimal('13000.00')
        )

        response = self.pay(token)

        self.assertRedirects(response, reverse('room_search'))
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 0)

    def test_invalid_checkout_token(self):

        token = self.checkout_token()

        response = self.pay(token + 'invalid')

        self.assertRedirects(response, reverse('room_search'))
        self.assertEqual(Booking.objects.count(), 0)

    def test_cannot_view_another_guest_booking(self):

        self.pay(self.checkout_token())

        booking = Booking.objects.get()

        another_user = User.objects.create_user(
            email='another-guest@example.com',
            password='HotelFlowTest123!'
        )

        self.client.force_login(another_user)

        response = self.client.get(
            reverse('booking_detail', args=[booking.pk])
        )

        self.assertEqual(response.status_code, 404)

    def test_cannot_use_another_guest_token(self):

        token = self.checkout_token()

        another_user = User.objects.create_user(
            email='token-guest@example.com',
            password='HotelFlowTest123!'
        )

        self.client.force_login(another_user)

        response = self.pay(token)

        self.assertRedirects(response, reverse('room_search'))
        self.assertEqual(Booking.objects.count(), 0)

class ConcurrentBookingTest(TransactionTestCase):

    def test_concurrent_booking(self):

        today = timezone.localdate()

        room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2
        )

        room = Room.objects.create(
            number='101',
            room_type=room_type
        )

        Rate.objects.create(
            room_type=room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=today,
            valid_to=today + timedelta(days=30)
        )

        first_guest = Guest.objects.create(
            full_name='Первый гость'
        )

        second_guest = Guest.objects.create(
            full_name='Второй гость'
        )

        arrival = today + timedelta(days=1)
        departure = today + timedelta(days=3)

        expected_quote = quote_snapshot(
            quote_room(room, arrival, departure)
        )

        barrier = Barrier(2)

        def attempt_booking(guest_id, key):

            try:
                guest = Guest.objects.get(pk=guest_id)

                barrier.wait(timeout=10)

                create_direct_booking(
                    guest=guest,
                    room_id=room.pk,
                    arrival=arrival,
                    departure=departure,
                    expected_quote=expected_quote,
                    idempotency_key=key
                )

                return True

            except ValidationError:

                return False

            finally:

                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:

            first = executor.submit(
                attempt_booking,
                first_guest.pk,
                'concurrent-payment-1'
            )

            second = executor.submit(
                attempt_booking,
                second_guest.pk,
                'concurrent-payment-2'
            )

            results = [
                first.result(timeout=30),
                second.result(timeout=30)
            ]

        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), 1)

        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)

class BookingManagementTest(TestCase):

    def setUp(self):

        self.today = timezone.localdate()

        self.user = User.objects.create_user(
            email='booking@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        self.guest = Guest.objects.create(
            user=self.user,
            full_name='Тестовый гость',
            email=self.user.email,
            phone='+79990000000'
        )

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        self.room = Room.objects.create(
            room_type=self.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        self.rate = Rate.objects.create(
            room_type=self.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=self.today,
            valid_to=self.today + timedelta(days=12),
            free_cancel_hours=48,
            active=True
        )

        Rate.objects.create(
            room_type=self.room_type,
            name='Повышенный',
            night_price=Decimal('3500.00'),
            valid_from=self.today + timedelta(days=12),
            valid_to=self.today + timedelta(days=30),
            free_cancel_hours=72,
            active=True
        )

        self.arrival = self.today + timedelta(days=7)
        self.departure = self.today + timedelta(days=9)

        self.booking = self.create_booking(
            self.arrival,
            self.departure
        )

    def create_booking(self, arrival, departure):

        quote = quote_room(
            self.room,
            arrival,
            departure
        )

        return create_direct_booking(
            self.guest,
            self.room.pk,
            arrival,
            departure,
            quote_snapshot(quote),
            uuid4().hex
        )

    def prepare_change(self, arrival, departure):

        quote = quote_room(
            self.room,
            arrival,
            departure,
            exclude_booking_id=self.booking.pk
        )

        return (
            self.booking.pk,
            self.user,
            arrival,
            departure,
            booking_snapshot(self.booking),
            quote_snapshot(quote),
            uuid4().hex
        )

    def change_dates(self, arrival, departure):

        arguments = self.prepare_change(
            arrival,
            departure
        )

        change_booking_dates(*arguments)

        self.booking.refresh_from_db()

    def test_change_increases_price(self):

        new_departure = self.today + timedelta(days=10)

        self.change_dates(
            self.arrival,
            new_departure
        )

        self.assertEqual(
            self.booking.departure,
            new_departure
        )

        self.assertEqual(
            self.booking.total_amount,
            Decimal('9000.00')
        )

        self.assertEqual(
            self.booking.payments.get(
                status=Payment.Status.REFUNDED
            ).amount,
            Decimal('6000.00')
        )

        self.assertEqual(
            self.booking.payments.get(
                status=Payment.Status.PAID
            ).amount,
            Decimal('9000.00')
        )

    def test_change_decreases_price(self):

        self.change_dates(
            self.arrival,
            self.today + timedelta(days=8)
        )

        self.assertEqual(
            self.booking.total_amount,
            Decimal('3000.00')
        )

        self.assertEqual(
            self.booking.payments.get(
                status=Payment.Status.REFUNDED
            ).amount,
            Decimal('6000.00')
        )

        self.assertEqual(
            self.booking.payments.get(
                status=Payment.Status.PAID
            ).amount,
            Decimal('3000.00')
        )

    def test_change_without_price_difference(self):

        payment = self.booking.payments.get()

        self.change_dates(
            self.arrival + timedelta(days=1),
            self.departure + timedelta(days=1)
        )

        self.assertEqual(
            self.booking.total_amount,
            Decimal('6000.00')
        )

        self.assertEqual(
            self.booking.payments.count(),
            1
        )

        payment.refresh_from_db()

        self.assertEqual(
            payment.status,
            Payment.Status.PAID
        )

    def test_cancel_refunds_and_releases_room(self):

        cancel_booking(
            self.booking.pk,
            self.user
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CANCELLED
        )

        payment = self.booking.payments.get()

        self.assertEqual(
            payment.status,
            Payment.Status.REFUNDED
        )

        self.assertIsNotNone(payment.refunded_at)

        self.assertTrue(
            available_rooms(
                self.arrival,
                self.departure
            ).filter(pk=self.room.pk).exists()
        )

    def test_change_rejects_overlapping_booking(self):

        arguments = self.prepare_change(
            self.arrival,
            self.today + timedelta(days=11)
        )

        self.create_booking(
            self.today + timedelta(days=10),
            self.today + timedelta(days=12)
        )

        with self.assertRaises(ValidationError):
            change_booking_dates(*arguments)

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.departure,
            self.departure
        )

        self.assertEqual(
            self.booking.payments.count(),
            1
        )

    def test_change_rejects_outdated_quote(self):

        arguments = self.prepare_change(
            self.arrival,
            self.today + timedelta(days=10)
        )

        self.rate.night_price = Decimal('4000.00')
        self.rate.save(update_fields=['night_price'])

        with self.assertRaises(ValidationError):
            change_booking_dates(*arguments)

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.total_amount,
            Decimal('6000.00')
        )

    def test_cancellation_deadline(self):

        deadline = cancellation_deadline(self.booking)

        arguments = self.prepare_change(
            self.arrival,
            self.today + timedelta(days=10)
        )

        with patch(
            'hotel.services.reservations.timezone.now',
            return_value=deadline
        ):

            self.assertTrue(
                can_cancel_booking(self.booking)
            )

        with patch(
            'hotel.services.reservations.timezone.now',
            return_value=deadline + timedelta(seconds=1)
        ):

            self.assertFalse(
                can_cancel_booking(self.booking)
            )

            with self.assertRaises(ValidationError):

                cancel_booking(
                    self.booking.pk,
                    self.user
                )

            with self.assertRaises(ValidationError):

                change_booking_dates(*arguments)

    def test_management_forbidden_after_checkin(self):

        self.booking.status = Booking.Status.CHECKED_IN
        self.booking.checkin_at = timezone.now()

        self.booking.save(update_fields=[
            'status',
            'checkin_at'
        ])

        self.assertFalse(
            can_cancel_booking(self.booking)
        )

        with self.assertRaises(ValidationError):

            cancel_booking(
                self.booking.pk,
                self.user
            )

        arguments = (
            self.booking.pk,
            self.user,
            self.arrival,
            self.today + timedelta(days=10),
            booking_snapshot(self.booking),
            {},
            uuid4().hex
        )

        with self.assertRaises(ValidationError):
            change_booking_dates(*arguments)

    def test_other_guest_cannot_manage_booking(self):

        other_user = User.objects.create_user(
            email='other@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        with self.assertRaises(ValidationError):

            cancel_booking(
                self.booking.pk,
                other_user
            )

        arguments = list(
            self.prepare_change(
                self.arrival,
                self.today + timedelta(days=10)
            )
        )

        arguments[1] = other_user

        with self.assertRaises(ValidationError):
            change_booking_dates(*arguments)

        self.client.force_login(other_user)

        for url_name in [
            'booking_change',
            'booking_cancel'
        ]:

            response = self.client.get(
                reverse(
                    url_name,
                    args=[self.booking.pk]
                )
            )

            self.assertEqual(
                response.status_code,
                404
            )

    def test_change_across_multiple_rates(self):

        self.change_dates(
            self.today + timedelta(days=11),
            self.today + timedelta(days=13)
        )

        self.assertEqual(
            self.booking.total_amount,
            Decimal('6500.00')
        )

        self.assertEqual(
            self.booking.rate_segments.count(),
            2
        )

        self.assertEqual(
            self.booking.cancel_hours,
            72
        )

    def test_cancellation_rule_is_preserved(self):

        original_deadline = cancellation_deadline(
            self.booking
        )

        self.rate.free_cancel_hours = 96

        self.rate.save(
            update_fields=['free_cancel_hours']
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.cancel_hours,
            48
        )

        self.assertEqual(
            cancellation_deadline(self.booking),
            original_deadline
        )

    def test_change_view_confirmation(self):

        self.client.force_login(self.user)

        url = reverse(
            'booking_change',
            args=[self.booking.pk]
        )

        new_departure = self.today + timedelta(days=10)

        response = self.client.get(url, {
            'arrival': self.arrival.isoformat(),
            'departure': new_departure.isoformat()
        })

        self.assertEqual(response.status_code, 200)

        token = response.context['token']

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.departure,
            self.departure
        )

        response = self.client.post(url, {
            'token': token
        })

        self.assertRedirects(
            response,
            reverse(
                'booking_detail',
                args=[self.booking.pk]
            )
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.departure,
            new_departure
        )

        self.client.post(url, {
            'token': token
        })

        self.assertEqual(
            self.booking.payments.count(),
            2
        )

    def test_cancel_view_confirmation(self):

        self.client.force_login(self.user)

        url = reverse(
            'booking_cancel',
            args=[self.booking.pk]
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CONFIRMED
        )

        response = self.client.post(url)

        self.assertRedirects(
            response,
            reverse(
                'booking_detail',
                args=[self.booking.pk]
            )
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CANCELLED
        )

@override_settings(
    DOCUMENT_ENCRYPTION_KEY=Fernet.generate_key().decode()
)
class PrecheckinAndServicesTest(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.today = timezone.localdate()

        cls.user = User.objects.create_user(
            email='guest@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        cls.admin = User.objects.create_user(
            email='admin@test.ru',
            password='TestPassword123!',
            role=User.Role.ADMIN
        )

        cls.manager = User.objects.create_user(
            email='manager@test.ru',
            password='TestPassword123!',
            role=User.Role.MANAGER
        )

        cls.other_user = User.objects.create_user(
            email='other@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        cls.guest = Guest.objects.create(
            user=cls.user,
            full_name='Тестовый гость',
            email=cls.user.email,
            phone='+70000000000'
        )

        cls.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        cls.room = Room.objects.create(
            room_type=cls.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        Rate.objects.create(
            room_type=cls.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=cls.today,
            valid_to=cls.today + timedelta(days=30),
            free_cancel_hours=48,
            active=True
        )

        cls.service = Service.objects.create(
            name='Завтрак',
            price=Decimal('800.00'),
            active=True
        )

        cls.arrival = cls.today + timedelta(days=7)
        cls.departure = cls.today + timedelta(days=9)

        quote = quote_room(
            cls.room,
            cls.arrival,
            cls.departure
        )

        cls.booking = create_direct_booking(
            cls.guest,
            cls.room.pk,
            cls.arrival,
            cls.departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        cls.form_data = {
            'full_name': 'Тестов Иван Иванович',
            'email': 'contact@example.com',
            'phone': '+70000000000',
            'passport_series': '0000',
            'passport_number': '000000',
            'consent': True
        }

    def precheckin(self):

        return complete_precheckin(
            self.booking.pk,
            self.user,
            self.form_data
        )

    def create_order(self, quantity=2):

        return order_service(
            self.booking.pk,
            self.user,
            self.service.pk,
            quantity
        )

    def test_precheckin_success(self):

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                'booking_precheckin',
                args=[self.booking.pk]
            ),
            self.form_data
        )

        self.assertRedirects(
            response,
            reverse(
                'booking_detail',
                args=[self.booking.pk]
            )
        )

        self.booking.refresh_from_db()
        self.guest.refresh_from_db()

        self.assertIsNotNone(self.booking.precheckin_at)
        self.assertIsNotNone(self.guest.consent_at)
        self.assertIsNotNone(self.guest.document_data)

        self.assertEqual(
            self.booking.status,
            Booking.Status.CONFIRMED
        )

        self.assertNotIn(
            b'"number"',
            bytes(self.guest.document_data)
        )

        self.assertEqual(
            decrypt_document(self.guest.document_data),
            {
                'series': '0000',
                'number': '000000'
            }
        )

        self.assertEqual(
            self.guest.email,
            'contact@example.com'
        )

    def test_precheckin_rejects_invalid_passport(self):

        self.client.force_login(self.user)

        url = reverse(
            'booking_precheckin',
            args=[self.booking.pk]
        )

        for field, value in [
            ('passport_series', '123'),
            ('passport_number', '12345'),
            ('passport_series', 'abcd')
        ]:

            with self.subTest(field=field, value=value):

                data = self.form_data.copy()
                data[field] = value

                response = self.client.post(url, data)

                self.assertEqual(response.status_code, 200)

                self.assertIn(
                    field,
                    response.context['form'].errors
                )

        self.booking.refresh_from_db()

        self.assertIsNone(self.booking.precheckin_at)

    def test_precheckin_requires_phone_and_consent(self):

        self.client.force_login(self.user)

        url = reverse(
            'booking_precheckin',
            args=[self.booking.pk]
        )

        data = self.form_data.copy()
        data['phone'] = 'abc'
        data.pop('consent')

        response = self.client.post(url, data)

        self.assertIn(
            'phone',
            response.context['form'].errors
        )

        self.assertIn(
            'consent',
            response.context['form'].errors
        )

        self.booking.refresh_from_db()

        self.assertIsNone(self.booking.precheckin_at)

    def test_precheckin_forbidden_on_or_after_arrival(self):

        for current_date in [
            self.arrival,
            self.arrival + timedelta(days=1),
            self.departure + timedelta(days=1)
        ]:

            with self.subTest(current_date=current_date):

                with patch(
                    'hotel.services.precheckin.timezone.localdate',
                    return_value=current_date
                ):

                    self.assertFalse(
                        can_precheckin(self.booking)
                    )

                    with self.assertRaises(ValidationError):
                        self.precheckin()

    def test_precheckin_forbidden_for_inactive_booking(self):

        for status in [
            Booking.Status.CANCELLED,
            Booking.Status.CHECKED_IN,
            Booking.Status.COMPLETED
        ]:

            with self.subTest(status=status):

                self.booking.status = status
                self.booking.save(update_fields=['status'])

                self.assertFalse(
                    can_precheckin(self.booking)
                )

                with self.assertRaises(ValidationError):
                    self.precheckin()

    def test_other_guest_cannot_manage_precheckin_or_services(self):

        self.client.force_login(self.other_user)

        for url_name in [
            'booking_precheckin',
            'booking_services'
        ]:

            response = self.client.get(
                reverse(
                    url_name,
                    args=[self.booking.pk]
                )
            )

            self.assertEqual(response.status_code, 404)

        with self.assertRaises(ValidationError):

            complete_precheckin(
                self.booking.pk,
                self.other_user,
                self.form_data
            )

        with self.assertRaises(ValidationError):

            order_service(
                self.booking.pk,
                self.other_user,
                self.service.pk,
                1
            )

    def test_invalid_encrypted_document(self):

        with self.assertRaises(ValidationError):
            decrypt_document(b'invalid-token')

    def test_admin_can_view_document_and_services(self):

        self.precheckin()
        task = self.create_order()

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'admin_booking_detail',
                args=[self.booking.pk]
            )
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context['document'],
            {
                'series': '0000',
                'number': '000000'
            }
        )

        self.assertIn(
            task,
            response.context['tasks']
        )

    def test_admin_pages_forbidden_for_guest_and_manager(self):

        for user in [self.user, self.manager]:

            self.client.force_login(user)

            response = self.client.get(
                reverse('admin_booking_list')
            )

            self.assertEqual(response.status_code, 403)

            response = self.client.get(
                reverse(
                    'admin_booking_detail',
                    args=[self.booking.pk]
                )
            )

            self.assertEqual(response.status_code, 403)

    def test_admin_hides_cancelled_document(self):

        self.precheckin()

        cancel_booking(
            self.booking.pk,
            self.user
        )

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'admin_booking_detail',
                args=[self.booking.pk]
            )
        )

        self.assertIsNone(response.context['document'])

    def test_order_service_without_precheckin(self):

        self.assertIsNone(self.booking.precheckin_at)

        task = self.create_order()

        self.assertEqual(task.booking, self.booking)
        self.assertEqual(task.room, self.room)
        self.assertEqual(task.service, self.service)
        self.assertEqual(task.quantity, 2)
        self.assertEqual(task.status, Task.Status.CREATED)

        self.assertEqual(
            task.unit_price,
            Decimal('800.00')
        )

        self.assertEqual(
            task.quantity * task.unit_price,
            Decimal('1600.00')
        )

        self.assertEqual(
            task.due_at,
            scheduled_checkin(self.arrival)
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.total_amount,
            Decimal('6000.00')
        )

    def test_service_price_is_preserved(self):

        task = self.create_order()

        self.service.price = Decimal('1000.00')
        self.service.save(update_fields=['price'])

        task.refresh_from_db()

        self.assertEqual(
            task.unit_price,
            Decimal('800.00')
        )

    def test_service_order_view_after_precheckin(self):

        self.precheckin()

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                'booking_services',
                args=[self.booking.pk]
            ),
            {
                'service': self.service.pk,
                'quantity': 2
            },
            follow=True
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context['total'],
            Decimal('1600.00')
        )

        self.assertEqual(
            self.booking.tasks.count(),
            1
        )

    def test_invalid_service_order(self):

        for quantity in [0, -1, 11]:

            with self.subTest(quantity=quantity):

                with self.assertRaises(ValidationError):
                    self.create_order(quantity)

        self.service.active = False
        self.service.save(update_fields=['active'])

        with self.assertRaises(ValidationError):
            self.create_order()

        self.assertEqual(
            self.booking.tasks.count(),
            0
        )

    def test_duplicate_order_and_repeat_after_completion(self):

        task = self.create_order()

        with self.assertRaises(ValidationError):
            self.create_order()

        task.status = Task.Status.COMPLETED
        task.completed_at = timezone.now()

        task.save(update_fields=[
            'status',
            'completed_at'
        ])

        new_task = self.create_order()

        self.assertNotEqual(task.pk, new_task.pk)

        self.assertEqual(
            self.booking.tasks.count(),
            2
        )

    def test_order_service_during_stay(self):

        self.booking.status = Booking.Status.CHECKED_IN
        self.booking.checkin_at = timezone.now()

        self.booking.save(update_fields=[
            'status',
            'checkin_at'
        ])

        now = timezone.now()

        with patch(
            'hotel.services.reservations.timezone.now',
            return_value=now
        ):

            task = self.create_order()

        self.assertEqual(
            task.due_at,
            now + timedelta(hours=2)
        )

    def test_order_forbidden_for_inactive_booking(self):

        for status in [
            Booking.Status.CANCELLED,
            Booking.Status.COMPLETED
        ]:

            with self.subTest(status=status):

                self.booking.status = status
                self.booking.save(update_fields=['status'])

                self.assertFalse(
                    can_order_services(self.booking)
                )

                with self.assertRaises(ValidationError):
                    self.create_order()

    def test_cancellation_cancels_service_tasks(self):

        task = self.create_order()

        cancel_booking(
            self.booking.pk,
            self.user
        )

        task.refresh_from_db()

        self.assertEqual(
            task.status,
            Task.Status.CANCELLED
        )

    def test_date_change_reschedules_service_tasks(self):

        task = self.create_order()

        new_arrival = self.arrival + timedelta(days=1)
        new_departure = self.departure + timedelta(days=1)

        quote = quote_room(
            self.room,
            new_arrival,
            new_departure,
            exclude_booking_id=self.booking.pk
        )

        change_booking_dates(
            self.booking.pk,
            self.user,
            new_arrival,
            new_departure,
            booking_snapshot(self.booking),
            quote_snapshot(quote),
            uuid4().hex
        )

        task.refresh_from_db()

        self.assertEqual(
            task.due_at,
            scheduled_checkin(new_arrival)
        )

        self.assertEqual(
            task.status,
            Task.Status.CREATED
        )

@override_settings(
    DOCUMENT_ENCRYPTION_KEY=Fernet.generate_key().decode()
)
class CheckinTest(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.today = timezone.localdate()

        cls.user = User.objects.create_user(
            email='guest@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        cls.admin = User.objects.create_user(
            email='admin@test.ru',
            password='TestPassword123!',
            role=User.Role.ADMIN
        )

        cls.manager = User.objects.create_user(
            email='manager@test.ru',
            password='TestPassword123!',
            role=User.Role.MANAGER
        )

        cls.guest = Guest.objects.create(
            user=cls.user,
            full_name='Тестовый гость',
            email=cls.user.email,
            phone='+70000000000'
        )

        cls.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        cls.other_room_type = RoomType.objects.create(
            name='Люкс',
            capacity=2,
            description='Номер повышенной комфортности'
        )

        cls.room = Room.objects.create(
            room_type=cls.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        cls.alternative_room = Room.objects.create(
            room_type=cls.room_type,
            number='102',
            status=Room.Status.FREE,
            active=True
        )

        cls.other_room = Room.objects.create(
            room_type=cls.other_room_type,
            number='201',
            status=Room.Status.FREE,
            active=True
        )

        Rate.objects.create(
            room_type=cls.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=cls.today,
            valid_to=cls.today + timedelta(days=30),
            free_cancel_hours=48,
            active=True
        )

        cls.service = Service.objects.create(
            name='Завтрак',
            price=Decimal('800.00'),
            active=True
        )

        cls.arrival = cls.today
        cls.departure = cls.today + timedelta(days=3)

        quote = quote_room(
            cls.room,
            cls.arrival,
            cls.departure
        )

        cls.booking = create_direct_booking(
            cls.guest,
            cls.room.pk,
            cls.arrival,
            cls.departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        cls.document_data = {
            'full_name': 'Тестов Иван Иванович',
            'email': 'guest@example.com',
            'phone': '+70000000000',
            'passport_series': '0000',
            'passport_number': '000000',
            'consent': True
        }

    def checkin(self, room=None):

        return complete_checkin(
            self.booking.pk,
            (room or self.room).pk,
            self.admin,
            True,
            self.document_data
        )

    def test_manual_checkin_view(self):

        self.client.force_login(self.admin)

        data = self.document_data.copy()

        data.update({
            'room': self.room.pk,
            'document_verified': True
        })

        response = self.client.post(
            reverse(
                'booking_checkin',
                args=[self.booking.pk]
            ),
            data
        )

        self.assertRedirects(
            response,
            reverse(
                'admin_booking_detail',
                args=[self.booking.pk]
            )
        )

        self.booking.refresh_from_db()
        self.room.refresh_from_db()
        self.guest.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CHECKED_IN
        )

        self.assertEqual(
            self.room.status,
            Room.Status.OCCUPIED
        )

        self.assertEqual(
            self.booking.checked_in_by,
            self.admin
        )

        self.assertIsNotNone(self.booking.checkin_at)
        self.assertIsNone(self.booking.precheckin_at)

        self.assertEqual(
            decrypt_document(self.guest.document_data),
            {
                'series': '0000',
                'number': '000000'
            }
        )

        self.assertTrue(
            RoomStatusHistory.objects.filter(
                room=self.room,
                old_status=Room.Status.FREE,
                new_status=Room.Status.OCCUPIED,
                actor=self.admin
            ).exists()
        )

    def test_checkin_after_precheckin(self):

        arrival = self.today + timedelta(days=7)
        departure = self.today + timedelta(days=10)

        quote = quote_room(
            self.room,
            arrival,
            departure
        )

        booking = create_direct_booking(
            self.guest,
            self.room.pk,
            arrival,
            departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        complete_precheckin(
            booking.pk,
            self.user,
            self.document_data
        )

        booking.refresh_from_db()

        self.assertFalse(
            requires_guest_document(booking)
        )

        with patch(
            'hotel.services.checkin.timezone.localdate',
            return_value=arrival
        ), patch(
            'hotel.services.checkin.timezone.now',
            return_value=scheduled_checkin(arrival)
        ):

            complete_checkin(
                booking.pk,
                self.room.pk,
                self.admin,
                True
            )

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CHECKED_IN
        )

        self.assertIsNotNone(booking.precheckin_at)

    def test_checkin_requires_document(self):

        self.assertTrue(
            requires_guest_document(self.booking)
        )

        with self.assertRaises(ValidationError):

            complete_checkin(
                self.booking.pk,
                self.room.pk,
                self.admin,
                True
            )

    def test_checkin_requires_document_verification(self):

        with self.assertRaises(ValidationError):

            complete_checkin(
                self.booking.pk,
                self.room.pk,
                self.admin,
                False,
                self.document_data
            )

    def test_checkin_date_window(self):

        cases = [
            (self.arrival - timedelta(days=1), False),
            (self.arrival, True),
            (self.arrival + timedelta(days=1), True),
            (self.departure, False),
            (self.departure + timedelta(days=1), False)
        ]

        for current_date, expected in cases:

            with self.subTest(current_date=current_date):

                with patch(
                    'hotel.services.checkin.timezone.localdate',
                    return_value=current_date
                ):

                    self.assertEqual(
                        can_checkin(self.booking),
                        expected
                    )

                    if not expected:

                        with self.assertRaises(ValidationError):
                            self.checkin()

    def test_checkin_forbidden_for_inactive_booking(self):

        for status in [
            Booking.Status.CANCELLED,
            Booking.Status.COMPLETED,
            Booking.Status.CHECKED_IN
        ]:

            with self.subTest(status=status):

                self.booking.status = status
                self.booking.save(update_fields=['status'])

                self.assertFalse(
                    can_checkin(self.booking)
                )

                with self.assertRaises(ValidationError):
                    self.checkin()

    def test_alternative_room_and_service_task_transfer(self):

        task = order_service(
            self.booking.pk,
            self.user,
            self.service.pk,
            1
        )

        original_total = self.booking.total_amount

        self.checkin(self.alternative_room)

        self.booking.refresh_from_db()
        self.room.refresh_from_db()
        self.alternative_room.refresh_from_db()
        task.refresh_from_db()

        self.assertEqual(
            self.booking.room,
            self.alternative_room
        )

        self.assertEqual(
            self.alternative_room.status,
            Room.Status.OCCUPIED
        )

        self.assertEqual(
            self.room.status,
            Room.Status.FREE
        )

        self.assertEqual(
            task.room,
            self.alternative_room
        )

        self.assertEqual(
            self.booking.total_amount,
            original_total
        )

        self.assertEqual(
            self.booking.payments.count(),
            1
        )

    def test_checkin_rejects_unavailable_rooms(self):

        with self.assertRaises(ValidationError):
            self.checkin(self.other_room)

        for status in [
            Room.Status.CLEANING,
            Room.Status.REPAIR,
            Room.Status.OCCUPIED
        ]:

            with self.subTest(status=status):

                self.alternative_room.status = status

                self.alternative_room.save(
                    update_fields=['status']
                )

                with self.assertRaises(ValidationError):
                    self.checkin(self.alternative_room)

        self.alternative_room.status = Room.Status.FREE
        self.alternative_room.active = False

        self.alternative_room.save(
            update_fields=['status', 'active']
        )

        with self.assertRaises(ValidationError):
            self.checkin(self.alternative_room)

    def test_alternative_room_rejects_overlapping_booking(self):

        quote = quote_room(
            self.alternative_room,
            self.arrival,
            self.departure
        )

        create_direct_booking(
            self.guest,
            self.alternative_room.pk,
            self.arrival,
            self.departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        self.assertFalse(
            checkin_rooms(self.booking).filter(
                pk=self.alternative_room.pk
            ).exists()
        )

        with self.assertRaises(ValidationError):
            self.checkin(self.alternative_room)

    def test_repeated_checkin(self):

        self.checkin()

        with self.assertRaises(ValidationError):
            self.checkin()

        self.assertEqual(
            RoomStatusHistory.objects.filter(
                room=self.room,
                new_status=Room.Status.OCCUPIED
            ).count(),
            1
        )

    def test_occupied_room_cannot_be_freed_manually(self):

        self.checkin()

        with self.assertRaises(ValidationError):

            change_room_status(
                self.room.pk,
                Room.Status.FREE,
                self.admin
            )

    def test_guest_operations_after_checkin(self):

        self.checkin()

        self.booking.refresh_from_db()

        self.assertFalse(
            can_cancel_booking(self.booking)
        )

        self.assertFalse(
            can_precheckin(self.booking)
        )

        self.assertTrue(
            can_order_services(self.booking)
        )

        task = order_service(
            self.booking.pk,
            self.user,
            self.service.pk,
            1
        )

        self.assertEqual(
            task.status,
            Task.Status.CREATED
        )

    def test_checkin_forbidden_for_guest_and_manager(self):

        for user in [self.user, self.manager]:

            self.client.force_login(user)

            response = self.client.get(
                reverse(
                    'booking_checkin',
                    args=[self.booking.pk]
                )
            )

            self.assertEqual(response.status_code, 403)

            with self.assertRaises(ValidationError):

                complete_checkin(
                    self.booking.pk,
                    self.room.pk,
                    user,
                    True,
                    self.document_data
                )

    def test_checkin_form_requires_consent_and_verification(self):

        self.client.force_login(self.admin)

        data = self.document_data.copy()
        data.pop('consent')

        data['room'] = self.room.pk

        response = self.client.post(
            reverse(
                'booking_checkin',
                args=[self.booking.pk]
            ),
            data
        )

        self.assertEqual(response.status_code, 200)

        self.assertIn(
            'document_verified',
            response.context['form'].errors
        )

        self.assertIn(
            'consent',
            response.context['document_form'].errors
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CONFIRMED
        )

@override_settings(
    DOCUMENT_ENCRYPTION_KEY=Fernet.generate_key().decode()
)
class CheckoutTest(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.today = timezone.localdate()

        cls.user = User.objects.create_user(
            email='guest@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        cls.admin = User.objects.create_user(
            email='admin@test.ru',
            password='TestPassword123!',
            role=User.Role.ADMIN
        )

        cls.manager = User.objects.create_user(
            email='manager@test.ru',
            password='TestPassword123!',
            role=User.Role.MANAGER
        )

        cls.guest = Guest.objects.create(
            user=cls.user,
            full_name='Тестовый гость',
            email=cls.user.email,
            phone='+70000000000'
        )

        cls.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        cls.room = Room.objects.create(
            room_type=cls.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        Rate.objects.create(
            room_type=cls.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=cls.today,
            valid_to=cls.today + timedelta(days=30),
            free_cancel_hours=48,
            active=True
        )

        cls.service = Service.objects.create(
            name='Завтрак',
            price=Decimal('800.00'),
            active=True
        )

        cls.transfer = Service.objects.create(
            name='Трансфер',
            price=Decimal('1500.00'),
            active=True
        )

        cls.arrival = cls.today
        cls.departure = cls.today + timedelta(days=3)

        quote = quote_room(
            cls.room,
            cls.arrival,
            cls.departure
        )

        cls.booking = create_direct_booking(
            cls.guest,
            cls.room.pk,
            cls.arrival,
            cls.departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        document_data = {
            'full_name': 'Тестов Иван Иванович',
            'email': 'guest@example.com',
            'phone': '+70000000000',
            'passport_series': '0000',
            'passport_number': '000000',
            'consent': True
        }

        cls.booking = complete_checkin(
            cls.booking.pk,
            cls.room.pk,
            cls.admin,
            True,
            document_data
        )

    def create_order(self, service=None):

        return order_service(
            self.booking.pk,
            self.user,
            (service or self.service).pk,
            1
        )

    def test_checkout_view_success(self):

        self.client.force_login(self.admin)

        response = self.client.post(
            reverse(
                'admin_booking_checkout',
                args=[self.booking.pk]
            ),
            {
                'confirm_checkout': True
            }
        )

        self.assertRedirects(
            response,
            reverse(
                'admin_booking_detail',
                args=[self.booking.pk]
            )
        )

        self.booking.refresh_from_db()
        self.room.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.COMPLETED
        )

        self.assertEqual(
            self.room.status,
            Room.Status.CLEANING
        )

        self.assertIsNotNone(self.booking.checkout_at)

        self.assertEqual(
            self.booking.checked_out_by,
            self.admin
        )

        self.assertEqual(
            self.booking.departure,
            self.departure
        )

        task = self.booking.tasks.get(
            kind=Task.Kind.CLEANING
        )

        self.assertEqual(task.room, self.room)

        self.assertEqual(
            task.status,
            Task.Status.CREATED
        )

        self.assertEqual(
            task.due_at,
            self.booking.checkout_at + timedelta(hours=2)
        )

        self.assertTrue(
            RoomStatusHistory.objects.filter(
                room=self.room,
                old_status=Room.Status.OCCUPIED,
                new_status=Room.Status.CLEANING,
                actor=self.admin
            ).exists()
        )

        self.assertEqual(
            self.booking.payments.get().status,
            Payment.Status.PAID
        )

    def test_checkout_form_requires_confirmation(self):

        self.client.force_login(self.admin)

        url = reverse(
            'admin_booking_checkout',
            args=[self.booking.pk]
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        response = self.client.post(url, {})

        self.assertIn(
            'confirm_checkout',
            response.context['form'].errors
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CHECKED_IN
        )

    def test_checkout_warning_requires_confirmation(self):

        task = self.create_order()

        self.client.force_login(self.admin)

        url = reverse(
            'admin_booking_checkout',
            args=[self.booking.pk]
        )

        response = self.client.get(url)

        self.assertIn(
            task,
            response.context['pending_tasks']
        )

        response = self.client.post(url, {
            'confirm_checkout': True
        })

        self.assertIn(
            'confirm_unfinished',
            response.context['form'].errors
        )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CHECKED_IN
        )

        response = self.client.post(url, {
            'confirm_checkout': True,
            'confirm_unfinished': True
        })

        self.assertRedirects(
            response,
            reverse(
                'admin_booking_detail',
                args=[self.booking.pk]
            )
        )

        task.refresh_from_db()

        self.assertEqual(
            task.status,
            Task.Status.CANCELLED
        )

    def test_checkout_rejects_pending_without_confirmation(self):

        task = self.create_order()

        with self.assertRaises(ValidationError):

            complete_checkout(
                self.booking.pk,
                self.admin
            )

        self.booking.refresh_from_db()
        self.room.refresh_from_db()
        task.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CHECKED_IN
        )

        self.assertEqual(
            self.room.status,
            Room.Status.OCCUPIED
        )

        self.assertEqual(
            task.status,
            Task.Status.CREATED
        )

        self.assertFalse(
            self.booking.tasks.filter(
                kind=Task.Kind.CLEANING
            ).exists()
        )

    def test_checkout_cancels_only_unfinished_services(self):

        completed_task = self.create_order()

        completed_task.status = Task.Status.COMPLETED
        completed_task.completed_at = timezone.now()

        completed_task.save(update_fields=[
            'status',
            'completed_at'
        ])

        created_task = self.create_order()

        progress_task = self.create_order(
            self.transfer
        )

        progress_task.status = Task.Status.IN_PROGRESS

        progress_task.save(
            update_fields=['status']
        )

        self.assertEqual(
            unfinished_service_tasks(
                self.booking
            ).count(),
            2
        )

        complete_checkout(
            self.booking.pk,
            self.admin,
            confirm_unfinished=True
        )

        completed_task.refresh_from_db()
        created_task.refresh_from_db()
        progress_task.refresh_from_db()

        self.assertEqual(
            completed_task.status,
            Task.Status.COMPLETED
        )

        self.assertEqual(
            created_task.status,
            Task.Status.CANCELLED
        )

        self.assertEqual(
            progress_task.status,
            Task.Status.CANCELLED
        )

    def test_repeated_checkout(self):

        complete_checkout(
            self.booking.pk,
            self.admin
        )

        with self.assertRaises(ValidationError):

            complete_checkout(
                self.booking.pk,
                self.admin
            )

        self.assertEqual(
            self.booking.tasks.filter(
                kind=Task.Kind.CLEANING
            ).count(),
            1
        )

    def test_checkout_forbidden_for_inactive_booking(self):

        for status in [
            Booking.Status.CONFIRMED,
            Booking.Status.CANCELLED,
            Booking.Status.COMPLETED
        ]:

            with self.subTest(status=status):

                self.booking.status = status
                self.booking.save(update_fields=['status'])

                self.assertFalse(
                    can_checkout(self.booking)
                )

                with self.assertRaises(ValidationError):

                    complete_checkout(
                        self.booking.pk,
                        self.admin
                    )

    def test_checkout_forbidden_for_non_admins(self):

        for user in [self.user, self.manager]:

            self.client.force_login(user)

            response = self.client.get(
                reverse(
                    'admin_booking_checkout',
                    args=[self.booking.pk]
                )
            )

            self.assertEqual(response.status_code, 403)

            with self.assertRaises(ValidationError):

                complete_checkout(
                    self.booking.pk,
                    user
                )

    def test_checkout_requires_occupied_room(self):

        self.room.status = Room.Status.CLEANING
        self.room.save(update_fields=['status'])

        with self.assertRaises(ValidationError):

            complete_checkout(
                self.booking.pk,
                self.admin
            )

        self.booking.refresh_from_db()

        self.assertEqual(
            self.booking.status,
            Booking.Status.CHECKED_IN
        )

    def test_room_availability_after_checkout(self):

        complete_checkout(
            self.booking.pk,
            self.admin
        )

        self.assertFalse(
            available_rooms(
                self.today,
                self.today + timedelta(days=1)
            ).filter(pk=self.room.pk).exists()
        )

        self.assertTrue(
            available_rooms(
                self.today + timedelta(days=1),
                self.today + timedelta(days=2)
            ).filter(pk=self.room.pk).exists()
        )

    def test_guest_operations_after_checkout(self):

        complete_checkout(
            self.booking.pk,
            self.admin
        )

        self.booking.refresh_from_db()

        self.assertFalse(
            can_order_services(self.booking)
        )

        self.assertFalse(
            can_cancel_booking(self.booking)
        )

        self.assertFalse(
            can_checkin(self.booking)
        )

        with self.assertRaises(ValidationError):
            self.create_order()

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse(
                'admin_booking_detail',
                args=[self.booking.pk]
            )
        )

        self.assertIsNone(
            response.context['document']
        )

@override_settings(
    DOCUMENT_ENCRYPTION_KEY=Fernet.generate_key().decode()
)
class TaskManagementTest(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.today = timezone.localdate()

        cls.admin = User.objects.create_user(
            email='admin@test.ru',
            password='TestPassword123!',
            role=User.Role.ADMIN
        )

        cls.staff = User.objects.create_user(
            email='staff@test.ru',
            password='TestPassword123!',
            role=User.Role.STAFF
        )

        cls.other_staff = User.objects.create_user(
            email='otherstaff@test.ru',
            password='TestPassword123!',
            role=User.Role.STAFF
        )

        cls.user = User.objects.create_user(
            email='guest@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        cls.guest = Guest.objects.create(
            user=cls.user,
            full_name='Тестовый гость',
            email=cls.user.email,
            phone='+70000000000'
        )

        cls.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        cls.cleaning_room = Room.objects.create(
            room_type=cls.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        cls.service_room = Room.objects.create(
            room_type=cls.room_type,
            number='102',
            status=Room.Status.FREE,
            active=True
        )

        Rate.objects.create(
            room_type=cls.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=cls.today,
            valid_to=cls.today + timedelta(days=30),
            free_cancel_hours=48,
            active=True
        )

        cls.service = Service.objects.create(
            name='Завтрак',
            price=Decimal('800.00'),
            active=True
        )

        departure = cls.today + timedelta(days=3)

        quote = quote_room(
            cls.cleaning_room,
            cls.today,
            departure
        )

        booking = create_direct_booking(
            cls.guest,
            cls.cleaning_room.pk,
            cls.today,
            departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        complete_checkin(
            booking.pk,
            cls.cleaning_room.pk,
            cls.admin,
            True,
            {
                'full_name': 'Тестов Иван Иванович',
                'email': 'guest@example.com',
                'phone': '+70000000000',
                'passport_series': '0000',
                'passport_number': '000000',
                'consent': True
            }
        )

        cls.completed_booking = complete_checkout(
            booking.pk,
            cls.admin
        )

        cls.cleaning_task = cls.completed_booking.tasks.get(
            kind=Task.Kind.CLEANING
        )

        arrival = cls.today + timedelta(days=7)
        departure = cls.today + timedelta(days=9)

        quote = quote_room(
            cls.service_room,
            arrival,
            departure
        )

        cls.booking = create_direct_booking(
            cls.guest,
            cls.service_room.pk,
            arrival,
            departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        cls.service_task = order_service(
            cls.booking.pk,
            cls.user,
            cls.service.pk,
            2
        )

    def assign(self, task, staff=None):

        return assign_task(
            task.pk,
            (staff or self.staff).pk,
            self.admin
        )

    def finish_task(self, task):

        self.assign(task)

        change_task_status(
            task.pk,
            self.staff,
            Task.Status.IN_PROGRESS
        )

        change_task_status(
            task.pk,
            self.staff,
            Task.Status.COMPLETED
        )

        task.refresh_from_db()

    def test_admin_assigns_task_view(self):

        self.client.force_login(self.admin)

        response = self.client.post(
            reverse(
                'admin_task_assign',
                args=[self.cleaning_task.pk]
            ),
            {
                'assignee': self.staff.pk
            }
        )

        self.assertRedirects(
            response,
            reverse('admin_task_list')
        )

        self.cleaning_task.refresh_from_db()

        self.assertEqual(
            self.cleaning_task.assignee,
            self.staff
        )

        self.assertEqual(
            self.cleaning_task.status,
            Task.Status.CREATED
        )

    def test_assignment_requires_admin_and_active_staff(self):

        with self.assertRaises(ValidationError):

            assign_task(
                self.cleaning_task.pk,
                self.staff.pk,
                self.user
            )

        with self.assertRaises(ValidationError):

            assign_task(
                self.cleaning_task.pk,
                self.user.pk,
                self.admin
            )

        self.other_staff.is_active = False

        self.other_staff.save(
            update_fields=['is_active']
        )

        with self.assertRaises(ValidationError):

            self.assign(
                self.cleaning_task,
                self.other_staff
            )

        self.cleaning_task.refresh_from_db()

        self.assertIsNone(self.cleaning_task.assignee)

    def test_reassignment_resets_progress(self):

        self.assign(self.cleaning_task)

        change_task_status(
            self.cleaning_task.pk,
            self.staff,
            Task.Status.IN_PROGRESS
        )

        self.assign(
            self.cleaning_task,
            self.other_staff
        )

        self.cleaning_task.refresh_from_db()

        self.assertEqual(
            self.cleaning_task.assignee,
            self.other_staff
        )

        self.assertEqual(
            self.cleaning_task.status,
            Task.Status.CREATED
        )

        with self.assertRaises(ValidationError):

            change_task_status(
                self.cleaning_task.pk,
                self.staff,
                Task.Status.IN_PROGRESS
            )

    def test_same_assignee_preserves_progress(self):

        self.assign(self.cleaning_task)

        change_task_status(
            self.cleaning_task.pk,
            self.staff,
            Task.Status.IN_PROGRESS
        )

        self.assign(self.cleaning_task)

        self.cleaning_task.refresh_from_db()

        self.assertEqual(
            self.cleaning_task.status,
            Task.Status.IN_PROGRESS
        )

    def test_staff_sees_only_own_tasks(self):

        self.client.force_login(self.staff)

        response = self.client.get(
            reverse('staff_task_list')
        )

        self.assertEqual(
            len(response.context['tasks']),
            0
        )

        self.assign(self.cleaning_task)

        self.assign(
            self.service_task,
            self.other_staff
        )

        response = self.client.get(
            reverse('staff_task_list')
        )

        self.assertEqual(
            list(response.context['tasks']),
            [self.cleaning_task]
        )

    def test_status_route_is_protected(self):

        self.assign(self.cleaning_task)

        url = reverse(
            'staff_task_status',
            args=[self.cleaning_task.pk]
        )

        self.client.force_login(self.staff)

        response = self.client.get(url)

        self.assertEqual(response.status_code, 405)

        self.client.force_login(self.other_staff)

        response = self.client.post(url, {
            'status': Task.Status.IN_PROGRESS
        })

        self.assertEqual(response.status_code, 404)

        self.client.force_login(self.user)

        response = self.client.post(url, {
            'status': Task.Status.IN_PROGRESS
        })

        self.assertEqual(response.status_code, 403)

    def test_cleaning_workflow_releases_room(self):

        self.assign(self.cleaning_task)

        self.client.force_login(self.staff)

        url = reverse(
            'staff_task_status',
            args=[self.cleaning_task.pk]
        )

        self.client.post(url, {
            'status': Task.Status.IN_PROGRESS
        })

        self.cleaning_task.refresh_from_db()

        self.assertEqual(
            self.cleaning_task.status,
            Task.Status.IN_PROGRESS
        )

        response = self.client.post(url, {
            'status': Task.Status.COMPLETED
        })

        self.assertRedirects(
            response,
            reverse('staff_task_list')
        )

        self.cleaning_task.refresh_from_db()
        self.cleaning_room.refresh_from_db()

        self.assertEqual(
            self.cleaning_task.status,
            Task.Status.COMPLETED
        )

        self.assertIsNotNone(
            self.cleaning_task.completed_at
        )

        self.assertEqual(
            self.cleaning_room.status,
            Room.Status.FREE
        )

        self.assertTrue(
            RoomStatusHistory.objects.filter(
                room=self.cleaning_room,
                old_status=Room.Status.CLEANING,
                new_status=Room.Status.FREE,
                actor=self.staff
            ).exists()
        )

        self.assertTrue(
            available_rooms(
                self.today,
                self.today + timedelta(days=1)
            ).filter(
                pk=self.cleaning_room.pk
            ).exists()
        )

    def test_completed_service_can_be_ordered_again(self):

        self.finish_task(self.service_task)

        self.service_room.refresh_from_db()

        self.assertEqual(
            self.service_room.status,
            Room.Status.FREE
        )

        self.assertEqual(
            self.service_task.status,
            Task.Status.COMPLETED
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                'booking_services',
                args=[self.booking.pk]
            )
        )

        self.assertEqual(
            response.context['orders'][0]['task'].status,
            Task.Status.COMPLETED
        )

        new_task = order_service(
            self.booking.pk,
            self.user,
            self.service.pk,
            1
        )

        self.assertNotEqual(
            self.service_task.pk,
            new_task.pk
        )

    def test_invalid_status_transitions(self):

        self.assign(self.cleaning_task)

        with self.assertRaises(ValidationError):

            change_task_status(
                self.cleaning_task.pk,
                self.staff,
                Task.Status.COMPLETED
            )

        change_task_status(
            self.cleaning_task.pk,
            self.staff,
            Task.Status.IN_PROGRESS
        )

        with self.assertRaises(ValidationError):

            change_task_status(
                self.cleaning_task.pk,
                self.staff,
                Task.Status.CREATED
            )

        change_task_status(
            self.cleaning_task.pk,
            self.staff,
            Task.Status.COMPLETED
        )

        with self.assertRaises(ValidationError):

            change_task_status(
                self.cleaning_task.pk,
                self.staff,
                Task.Status.IN_PROGRESS
            )

    def test_closed_tasks_cannot_be_assigned(self):

        self.finish_task(self.service_task)

        with self.assertRaises(ValidationError):

            self.assign(
                self.service_task,
                self.other_staff
            )

        self.cleaning_task.status = Task.Status.CANCELLED

        self.cleaning_task.save(
            update_fields=['status']
        )

        with self.assertRaises(ValidationError):
            self.assign(self.cleaning_task)

    def test_overdue_tasks(self):

        self.assertFalse(
            is_task_overdue(self.service_task)
        )

        self.service_task.due_at = (
            timezone.now() - timedelta(hours=1)
        )

        self.service_task.save(
            update_fields=['due_at']
        )

        self.assertTrue(
            is_task_overdue(self.service_task)
        )

        self.assign(self.service_task)

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse('admin_task_list')
        )

        self.assertContains(response, 'Просрочена')

        self.client.force_login(self.staff)

        response = self.client.get(
            reverse('staff_task_list')
        )

        self.assertContains(response, 'Просрочена')

        self.finish_task(self.service_task)

        self.assertFalse(
            is_task_overdue(self.service_task)
        )

    def test_cleaning_waits_for_other_tasks(self):

        another_task = Task.objects.create(
            room=self.cleaning_room,
            kind=Task.Kind.CLEANING,
            status=Task.Status.CREATED,
            description='Дополнительная уборка',
            due_at=timezone.now() + timedelta(hours=2)
        )

        self.finish_task(self.cleaning_task)

        self.cleaning_room.refresh_from_db()

        self.assertEqual(
            self.cleaning_room.status,
            Room.Status.CLEANING
        )

        self.finish_task(another_task)

        self.cleaning_room.refresh_from_db()

        self.assertEqual(
            self.cleaning_room.status,
            Room.Status.FREE
        )

    def test_cleaning_does_not_override_repair(self):

        self.cleaning_room.status = Room.Status.REPAIR

        self.cleaning_room.save(
            update_fields=['status']
        )

        self.finish_task(self.cleaning_task)

        self.cleaning_room.refresh_from_db()

        self.assertEqual(
            self.cleaning_room.status,
            Room.Status.REPAIR
        )

    def test_cleaning_releases_room_with_future_booking(self):

        arrival = self.today + timedelta(days=7)
        departure = self.today + timedelta(days=9)

        quote = quote_room(
            self.cleaning_room,
            arrival,
            departure
        )

        booking = create_direct_booking(
            self.guest,
            self.cleaning_room.pk,
            arrival,
            departure,
            quote_snapshot(quote),
            uuid4().hex
        )

        self.finish_task(self.cleaning_task)

        self.cleaning_room.refresh_from_db()
        booking.refresh_from_db()

        self.assertEqual(
            self.cleaning_room.status,
            Room.Status.FREE
        )

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )

    def test_task_pages_role_restrictions(self):

        self.client.force_login(self.staff)

        response = self.client.get(
            reverse('admin_task_list')
        )

        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.user)

        response = self.client.get(
            reverse('staff_task_list')
        )

        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.admin)

        response = self.client.get(
            reverse('staff_task_list')
        )

        self.assertEqual(response.status_code, 403)

@override_settings(
    DOCUMENT_ENCRYPTION_KEY=Fernet.generate_key().decode()
)
class OTABookingTest(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.today = timezone.localdate()

        cls.admin = User.objects.create_user(
            email='admin@test.ru',
            password='TestPassword123!',
            role=User.Role.ADMIN
        )

        cls.user = User.objects.create_user(
            email='guest@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        cls.guest = Guest.objects.create(
            user=cls.user,
            full_name='Тестовый гость',
            email=cls.user.email,
            phone='+70000000000'
        )

        cls.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        cls.room = Room.objects.create(
            room_type=cls.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        cls.other_room = Room.objects.create(
            room_type=cls.room_type,
            number='102',
            status=Room.Status.FREE,
            active=True
        )

        Rate.objects.create(
            room_type=cls.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=cls.today,
            valid_to=cls.today + timedelta(days=10),
            free_cancel_hours=48,
            active=True
        )

        Rate.objects.create(
            room_type=cls.room_type,
            name='Повышенный',
            night_price=Decimal('3500.00'),
            valid_from=cls.today + timedelta(days=10),
            valid_to=cls.today + timedelta(days=30),
            free_cancel_hours=72,
            active=True
        )

        cls.arrival = cls.today + timedelta(days=7)
        cls.departure = cls.today + timedelta(days=9)

    def create_ota(
        self,
        external_ref='OTA-TEST-001',
        room=None,
        arrival=None,
        departure=None,
        actor=None
    ):

        return create_ota_booking(
            actor or self.admin,
            (room or self.room).pk,
            arrival or self.arrival,
            departure or self.departure,
            external_ref,
            'Тестовый OTA-гость',
            'ota@example.com',
            '+70000000000'
        )

    def create_direct(self):

        quote = quote_room(
            self.room,
            self.arrival,
            self.departure
        )

        return create_direct_booking(
            self.guest,
            self.room.pk,
            self.arrival,
            self.departure,
            quote_snapshot(quote),
            uuid4().hex
        )

    def test_ota_create_view(self):

        self.client.force_login(self.admin)

        users_count = User.objects.count()

        response = self.client.post(
            reverse('admin_ota_create'),
            {
                'external_ref': 'OTA-TEST-001',
                'full_name': 'Тестовый OTA-гость',
                'email': 'ota@example.com',
                'phone': '+70000000000',
                'room': self.room.pk,
                'arrival': self.arrival.isoformat(),
                'departure': self.departure.isoformat()
            }
        )

        booking = Booking.objects.get(
            source=Booking.Source.OTA,
            external_ref='OTA-TEST-001'
        )

        self.assertRedirects(
            response,
            reverse(
                'admin_booking_detail',
                args=[booking.pk]
            )
        )

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )

        self.assertEqual(
            booking.total_amount,
            Decimal('6000.00')
        )

        self.assertIsNone(booking.guest.user_id)

        self.assertEqual(
            User.objects.count(),
            users_count
        )

        self.assertEqual(
            booking.rate_segments.count(),
            1
        )

        self.assertFalse(booking.payments.exists())

    def test_ota_form_rejects_invalid_data(self):

        self.client.force_login(self.admin)

        response = self.client.post(
            reverse('admin_ota_create'),
            {
                'external_ref': '',
                'full_name': 'Тестовый OTA-гость',
                'email': 'ota@example.com',
                'phone': 'abc',
                'room': self.room.pk,
                'arrival': (
                    self.today - timedelta(days=1)
                ).isoformat(),
                'departure': self.departure.isoformat()
            }
        )

        self.assertEqual(response.status_code, 200)

        self.assertIn(
            'external_ref',
            response.context['form'].errors
        )

        self.assertIn(
            'phone',
            response.context['form'].errors
        )

        self.assertFalse(
            Booking.objects.filter(
                source=Booking.Source.OTA
            ).exists()
        )

    def test_duplicate_external_ref(self):

        self.create_ota()

        guests_count = Guest.objects.count()

        with self.assertRaises(ValidationError):

            self.create_ota(
                room=self.other_room
            )

        self.assertEqual(
            Guest.objects.count(),
            guests_count
        )

        self.assertEqual(
            Booking.objects.filter(
                source=Booking.Source.OTA
            ).count(),
            1
        )

    def test_blank_external_ref(self):

        with self.assertRaises(ValidationError):

            self.create_ota(
                external_ref='   '
            )

    def test_ota_overlap_ota(self):

        self.create_ota()

        with self.assertRaises(ValidationError):

            self.create_ota(
                external_ref='OTA-TEST-002',
                arrival=self.arrival + timedelta(days=1),
                departure=self.departure + timedelta(days=1)
            )

    def test_direct_booking_blocks_ota(self):

        self.create_direct()

        with self.assertRaises(ValidationError):
            self.create_ota()

    def test_ota_blocks_direct_booking_and_search(self):

        quote = quote_room(
            self.room,
            self.arrival,
            self.departure
        )

        self.create_ota()

        results = search_rooms(
            self.arrival,
            self.departure
        )

        self.assertNotIn(
            self.room.pk,
            [result['room'].pk for result in results]
        )

        with self.assertRaises(ValidationError):

            create_direct_booking(
                self.guest,
                self.room.pk,
                self.arrival,
                self.departure,
                quote_snapshot(quote),
                uuid4().hex
            )

    def test_adjacent_ota_bookings(self):

        self.create_ota()

        booking = self.create_ota(
            external_ref='OTA-TEST-002',
            arrival=self.departure,
            departure=self.departure + timedelta(days=1)
        )

        self.assertEqual(
            booking.arrival,
            self.departure
        )

    def test_ota_uses_multiple_tariffs(self):

        booking = self.create_ota(
            arrival=self.today + timedelta(days=9),
            departure=self.today + timedelta(days=11)
        )

        self.assertEqual(
            booking.total_amount,
            Decimal('6500.00')
        )

        self.assertEqual(
            booking.rate_segments.count(),
            2
        )

        self.assertEqual(
            booking.cancel_hours,
            72
        )

    def test_ota_cancel_releases_room(self):

        booking = self.create_ota()

        cancel_ota_booking(
            booking.pk,
            self.admin
        )

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CANCELLED
        )

        self.assertTrue(
            available_rooms(
                self.arrival,
                self.departure
            ).filter(pk=self.room.pk).exists()
        )

        self.assertFalse(booking.payments.exists())

        with self.assertRaises(ValidationError):

            cancel_ota_booking(
                booking.pk,
                self.admin
            )

    def test_ota_cancellation_ignores_free_cancel_deadline(self):

        booking = self.create_ota(
            arrival=self.today + timedelta(days=1),
            departure=self.today + timedelta(days=2)
        )

        self.assertFalse(
            can_cancel_booking(booking)
        )

        self.assertTrue(
            can_cancel_ota(booking)
        )

        cancel_ota_booking(
            booking.pk,
            self.admin
        )

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CANCELLED
        )

    def test_ota_cancel_view_confirmation(self):

        booking = self.create_ota()

        self.client.force_login(self.admin)

        url = reverse(
            'admin_ota_cancel',
            args=[booking.pk]
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )

        response = self.client.post(url)

        self.assertRedirects(
            response,
            reverse(
                'admin_booking_detail',
                args=[booking.pk]
            )
        )

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CANCELLED
        )

    def test_ota_cancel_rejects_direct_booking(self):

        booking = self.create_direct()

        self.assertFalse(
            can_cancel_ota(booking)
        )

        with self.assertRaises(ValidationError):

            cancel_ota_booking(
                booking.pk,
                self.admin
            )

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )

    def test_ota_guest_can_checkin_and_checkout(self):

        booking = self.create_ota(
            arrival=self.today,
            departure=self.today + timedelta(days=3)
        )

        complete_checkin(
            booking.pk,
            self.room.pk,
            self.admin,
            True,
            {
                'full_name': 'Тестовый OTA-гость',
                'email': 'ota@example.com',
                'phone': '+70000000000',
                'passport_series': '0000',
                'passport_number': '000000',
                'consent': True
            }
        )

        booking.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.CHECKED_IN
        )

        self.assertFalse(
            can_cancel_ota(booking)
        )

        complete_checkout(
            booking.pk,
            self.admin
        )

        booking.refresh_from_db()
        self.room.refresh_from_db()

        self.assertEqual(
            booking.status,
            Booking.Status.COMPLETED
        )

        self.assertEqual(
            self.room.status,
            Room.Status.CLEANING
        )

        self.assertTrue(
            booking.tasks.filter(
                kind=Task.Kind.CLEANING
            ).exists()
        )

        self.assertFalse(
            booking.payments.exists()
        )

    def test_ota_role_restrictions(self):

        booking = self.create_ota()

        self.client.force_login(self.user)

        response = self.client.get(
            reverse('admin_ota_create')
        )

        self.assertEqual(response.status_code, 403)

        response = self.client.get(
            reverse(
                'admin_ota_cancel',
                args=[booking.pk]
            )
        )

        self.assertEqual(response.status_code, 403)

        with self.assertRaises(ValidationError):

            self.create_ota(
                external_ref='OTA-TEST-002',
                actor=self.user
            )

        with self.assertRaises(ValidationError):

            cancel_ota_booking(
                booking.pk,
                self.user
            )

class ConcurrentOTABookingTest(TransactionTestCase):

    def setUp(self):

        self.today = timezone.localdate()

        self.admin = User.objects.create_user(
            email='admin@test.ru',
            password='TestPassword123!',
            role=User.Role.ADMIN
        )

        self.user = User.objects.create_user(
            email='guest@test.ru',
            password='TestPassword123!',
            role=User.Role.GUEST
        )

        self.guest = Guest.objects.create(
            user=self.user,
            full_name='Тестовый гость',
            email=self.user.email,
            phone='+70000000000'
        )

        self.room_type = RoomType.objects.create(
            name='Стандарт',
            capacity=2,
            description='Стандартный номер'
        )

        self.room = Room.objects.create(
            room_type=self.room_type,
            number='101',
            status=Room.Status.FREE,
            active=True
        )

        Rate.objects.create(
            room_type=self.room_type,
            name='Базовый',
            night_price=Decimal('3000.00'),
            valid_from=self.today,
            valid_to=self.today + timedelta(days=30),
            free_cancel_hours=48,
            active=True
        )

        self.arrival = self.today + timedelta(days=7)
        self.departure = self.today + timedelta(days=9)

    def test_only_one_booking_created(self):

        quote = quote_room(
            self.room,
            self.arrival,
            self.departure
        )

        expected_quote = quote_snapshot(quote)

        barrier = Barrier(2)

        def worker(source):

            try:

                barrier.wait(timeout=10)

                if source == 'direct':

                    create_direct_booking(
                        self.guest,
                        self.room.pk,
                        self.arrival,
                        self.departure,
                        expected_quote,
                        uuid4().hex
                    )

                else:

                    create_ota_booking(
                        self.admin,
                        self.room.pk,
                        self.arrival,
                        self.departure,
                        'OTA-RACE-001',
                        'Тестовый OTA-гость',
                        'ota@example.com',
                        '+70000000000'
                    )

                return True

            except ValidationError:

                return False

            finally:

                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:

            results = list(
                executor.map(
                    worker,
                    ['direct', 'ota']
                )
            )

        self.assertCountEqual(
            results,
            [True, False]
        )

        self.assertEqual(
            Booking.objects.filter(
                room=self.room
            ).count(),
            1
        )

        booking = Booking.objects.get(
            room=self.room
        )

        self.assertEqual(
            booking.status,
            Booking.Status.CONFIRMED
        )

        expected_payments = (
            1
            if booking.source == Booking.Source.DIRECT
            else 0
        )

        self.assertEqual(
            booking.payments.count(),
            expected_payments
        )