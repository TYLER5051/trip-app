from datetime import datetime, timezone, timedelta
import jwt
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError, HashVerificationError
from dotenv import load_dotenv
import os
import logging

load_dotenv()

logger = logging.getLogger("trip_api.auth")

SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY не задано. Додайте змінну SECRET_KEY у файл .env")
ALGORITHM = os.getenv("ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60))
password_hash = PasswordHash.recommended()

def verify_password(plain_password, hashed_password):
    """Перевіряє, чи відповідає введений пароль збереженому хешу."""
    try:
        return password_hash.verify(plain_password, hashed_password)
    except (UnknownHashError, HashVerificationError) as exc:
        logger.warning(
            "Password hash verification failed: %s",
            type(exc).__name__
        )
        return False

def get_password_hash(password):
    """Хешує пароль перед тим, як зберегти його в базу."""
    return password_hash.hash(password)

def create_access_token(data: dict):
    """Генерує JWT-токен (перепустку) для користувача."""
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})

    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt