from django.test import TestCase
from django.db import IntegrityError, transaction
from .models import User, RoomType, Room, RoomStatusHistory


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