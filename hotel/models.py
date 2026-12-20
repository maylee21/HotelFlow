from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager


class UserManager(BaseUserManager):

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('Необходимо указать email')

        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)

        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', 'admin')

        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):

    class Role(models.TextChoices):
        GUEST = 'guest', 'Гость'
        ADMIN = 'admin', 'Администратор'
        MANAGER = 'manager', 'Менеджер'
        STAFF = 'staff', 'Сотрудник обслуживания'

    username = None
    email = models.EmailField(unique=True)

    role = models.CharField(
        max_length=10,
        choices=Role.choices,
        default=Role.GUEST
    )

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        db_table = 'app_user'

    def __str__(self):
        return self.email


class RoomType(models.Model):
    name = models.CharField(max_length=100, unique=True)
    capacity = models.PositiveIntegerField()
    description = models.TextField(blank=True)

    class Meta:
        db_table = 'room_type'
        constraints = [
            models.CheckConstraint(
                condition=models.Q(capacity__gt=0),
                name='ck_room_type_capacity'
            )
        ]

    def __str__(self):
        return self.name


class Room(models.Model):

    class Status(models.TextChoices):
        FREE = 'free', 'Свободен'
        OCCUPIED = 'occupied', 'Занят'
        CLEANING = 'cleaning', 'Уборка'
        REPAIR = 'repair', 'Ремонт'

    room_type = models.ForeignKey(
        RoomType,
        on_delete=models.PROTECT
    )

    number = models.CharField(max_length=20, unique=True)

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.FREE
    )

    active = models.BooleanField(default=True)

    class Meta:
        db_table = 'room'
        ordering = ['number']

    def __str__(self):
        return self.number


class RoomStatusHistory(models.Model):

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        related_name='history'
    )

    actor = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    old_status = models.CharField(
        max_length=10,
        choices=Room.Status.choices
    )

    new_status = models.CharField(
        max_length=10,
        choices=Room.Status.choices
    )

    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'room_status_history'
        ordering = ['-changed_at']
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(
                    old_status=models.F('new_status')
                ),
                name='ck_history_status_changed'
            )
        ]

    def __str__(self):
        return f'Номер {self.room.number}: {self.old_status} - {self.new_status}'