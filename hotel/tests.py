from django.test import TestCase
from django.db import IntegrityError, transaction
from .models import (
    User, RoomType, Room, RoomStatusHistory,
    Guest, Rate, Booking, Service, Task, Payment
)
from datetime import date, timedelta
from decimal import Decimal
from django.utils import timezone
from django.urls import reverse
from .services.pricing import find_rate, calculate_total, calculate_stay
from django.core.exceptions import ValidationError
from .services.reservations import search_rooms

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