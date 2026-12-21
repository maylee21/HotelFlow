import json

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ValidationError


def get_fernet():

    key = settings.DOCUMENT_ENCRYPTION_KEY

    if not key:
        raise ValidationError(
            'Ключ шифрования не настроен.'
        )

    try:
        return Fernet(key.encode('ascii'))

    except ValueError:
        raise ValidationError(
            'Некорректный ключ шифрования.'
        )


def encrypt_document(data):

    document = json.dumps(
        data,
        ensure_ascii=False
    ).encode('utf-8')

    return get_fernet().encrypt(document)


def decrypt_document(encrypted_data):

    if not encrypted_data:
        return None

    try:

        document = get_fernet().decrypt(
            bytes(encrypted_data)
        )

        return json.loads(
            document.decode('utf-8')
        )

    except (InvalidToken, ValueError, TypeError):

        raise ValidationError(
            'Не удалось расшифровать данные документа.'
        )