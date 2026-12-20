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

class Guest(models.Model):

    user = models.OneToOneField(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    full_name = models.CharField(max_length=150)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)

    document_data = models.BinaryField(null=True, blank=True)
    consent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'guest'
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(document_data__isnull=True)
                    | models.Q(consent_at__isnull=False)
                ),
                name='ck_guest_document_consent'
            )
        ]

    def __str__(self):
        return self.full_name

class Rate(models.Model):

    room_type = models.ForeignKey(
        RoomType,
        on_delete=models.PROTECT
    )

    name = models.CharField(max_length=100)

    night_price = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    valid_from = models.DateField()
    valid_to = models.DateField()

    free_cancel_hours = models.PositiveIntegerField(default=24)
    active = models.BooleanField(default=True)

    class Meta:
        db_table = 'rate'
        constraints = [
            models.CheckConstraint(
                condition=models.Q(night_price__gte=0),
                name='ck_rate_price'
            ),
            models.CheckConstraint(
                condition=models.Q(
                    valid_from__lt=models.F('valid_to')
                ),
                name='ck_rate_dates'
            )
        ]

    def __str__(self):
        return self.name

class Booking(models.Model):

    class Status(models.TextChoices):
        CONFIRMED = 'confirmed', 'Подтверждена'
        CHECKED_IN = 'checked_in', 'Заселён'
        COMPLETED = 'completed', 'Завершена'
        CANCELLED = 'cancelled', 'Отменена'

    class Source(models.TextChoices):
        DIRECT = 'direct', 'Прямое бронирование'
        OTA = 'ota', 'Внешний канал'

    guest = models.ForeignKey(
        Guest,
        on_delete=models.PROTECT,
        related_name='bookings'
    )

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        related_name='bookings'
    )

    rate = models.ForeignKey(
        Rate,
        on_delete=models.PROTECT
    )

    arrival = models.DateField()
    departure = models.DateField()

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.CONFIRMED
    )

    source = models.CharField(
        max_length=10,
        choices=Source.choices,
        default=Source.DIRECT
    )

    external_ref = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    cancel_hours = models.PositiveIntegerField(default=24)

    precheckin_at = models.DateTimeField(null=True, blank=True)
    checkin_at = models.DateTimeField(null=True, blank=True)
    checkout_at = models.DateTimeField(null=True, blank=True)

    checked_in_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='checkins'
    )

    checked_out_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='checkouts'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'booking'

        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    arrival__lt=models.F('departure')
                ),
                name='ck_booking_dates'
            ),
            models.CheckConstraint(
                condition=models.Q(total_amount__gte=0),
                name='ck_booking_amount'
            ),
            models.UniqueConstraint(
                fields=['source', 'external_ref'],
                name='uq_booking_external_ref'
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        source='direct',
                        external_ref__isnull=True
                    )
                    | (
                        models.Q(
                            source='ota',
                            external_ref__isnull=False
                        )
                        & ~models.Q(external_ref='')
                    )
                ),
                name='ck_booking_external_ref'
            )
        ]

        indexes = [
            models.Index(
                fields=['room', 'arrival', 'departure'],
                name='ix_booking_room_dates'
            )
        ]

    def __str__(self):
        return f'Бронирование №{self.pk}'

class Service(models.Model):

    name = models.CharField(max_length=100, unique=True)

    price = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    active = models.BooleanField(default=True)

    class Meta:
        db_table = 'service'
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gte=0),
                name='ck_service_price'
            )
        ]

    def __str__(self):
        return self.name

class Task(models.Model):

    class Kind(models.TextChoices):
        CLEANING = 'cleaning', 'Уборка'
        DELIVERY = 'delivery', 'Доставка'
        REPAIR = 'repair', 'Ремонт'
        OTHER = 'other', 'Другое'

    class Status(models.TextChoices):
        CREATED = 'created', 'Новая'
        IN_PROGRESS = 'in_progress', 'В работе'
        COMPLETED = 'completed', 'Выполнена'
        CANCELLED = 'cancelled', 'Отменена'

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT
    )

    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='tasks'
    )

    service = models.ForeignKey(
        Service,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    assignee = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True
    )

    kind = models.CharField(
        max_length=12,
        choices=Kind.choices
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.CREATED
    )

    description = models.TextField()
    due_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    quantity = models.PositiveIntegerField(
        null=True,
        blank=True
    )

    unit_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True
    )

    class Meta:
        db_table = 'task'

        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        service__isnull=True,
                        quantity__isnull=True,
                        unit_price__isnull=True
                    )
                    | models.Q(
                        service__isnull=False,
                        booking__isnull=False,
                        quantity__isnull=False,
                        quantity__gt=0,
                        unit_price__isnull=False,
                        unit_price__gte=0
                    )
                ),
                name='ck_task_service'
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status='completed',
                        completed_at__isnull=False
                    )
                    | models.Q(
                        status__in=[
                            'created',
                            'in_progress',
                            'cancelled'
                        ],
                        completed_at__isnull=True
                    )
                ),
                name='ck_task_completion'
            )
        ]

    def __str__(self):
        return self.description

class Payment(models.Model):

    class Method(models.TextChoices):
        ONLINE = 'online', 'Онлайн'
        ON_SITE = 'on_site', 'При заселении'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает оплаты'
        PAID = 'paid', 'Оплачен'
        FAILED = 'failed', 'Ошибка оплаты'
        CANCELLED = 'cancelled', 'Отменён'
        REFUNDED = 'refunded', 'Возвращён'

    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name='payments'
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    method = models.CharField(
        max_length=10,
        choices=Method.choices
    )

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING
    )

    provider_ref = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True
    )

    idempotency_key = models.CharField(
        max_length=100,
        unique=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    refunded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'payment'

        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='ck_payment_amount'
            ),
            models.UniqueConstraint(
                fields=['booking'],
                condition=models.Q(status='paid'),
                name='uq_payment_paid_booking'
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status='paid',
                        paid_at__isnull=False,
                        refunded_at__isnull=True
                    )
                    | models.Q(
                        status='refunded',
                        paid_at__isnull=False,
                        refunded_at__isnull=False
                    )
                    | models.Q(
                        status__in=[
                            'pending',
                            'failed',
                            'cancelled'
                        ],
                        paid_at__isnull=True,
                        refunded_at__isnull=True
                    )
                ),
                name='ck_payment_lifecycle'
            )
        ]

    def __str__(self):
        return f'Платёж №{self.pk}'

class BookingRateSegment(models.Model):

    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        related_name='rate_segments'
    )

    rate = models.ForeignKey(
        Rate,
        on_delete=models.PROTECT
    )

    start_date = models.DateField()
    end_date = models.DateField()

    night_price = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    free_cancel_hours = models.PositiveIntegerField()

    class Meta:
        db_table = 'booking_rate_segment'
        ordering = ['start_date']

        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    start_date__lt=models.F('end_date')
                ),
                name='ck_segment_dates'
            ),
            models.CheckConstraint(
                condition=models.Q(night_price__gte=0),
                name='ck_segment_price'
            ),
            models.UniqueConstraint(
                fields=['booking', 'start_date'],
                name='uq_booking_segment_start'
            )
        ]

    @property
    def nights(self):
        return (self.end_date - self.start_date).days

    @property
    def amount(self):
        return self.night_price * self.nights