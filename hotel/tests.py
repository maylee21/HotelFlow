from django.test import TestCase
from django.db import IntegrityError, transaction
from .models import (
    User, RoomType, Room, RoomStatusHistory,
    Guest, Rate, Booking, Service, Task, Payment
)
from datetime import date
from decimal import Decimal
from django.utils import timezone
from django.urls import reverse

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