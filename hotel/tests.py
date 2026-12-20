from django.test import TestCase
from django.db import IntegrityError, transaction
from .models import (
    User, RoomType, Room, RoomStatusHistory,
    Guest, Rate, Booking
)
from datetime import date
from decimal import Decimal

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