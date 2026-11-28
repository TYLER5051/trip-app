"""
Налаштування pytest для бекенду.

Запуск тестів (з папки trip_backend):
    venv/Scripts/python -m pytest tests -v

ВАЖЛИВО: перед запуском має бути піднята БД:
    docker compose up -d db

Структура тестів — доменні підпакети (auth/, trips/, items/, categories/,
activity/, perf/), див. README.md
"""
import os
import sys

# Кладемо корінь бекенду (тут лежать main.py, models.py, ...) у sys.path,
# щоб python міг робити "import main" з тестів.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from dotenv import load_dotenv

load_dotenv()

SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL")
if not SQLALCHEMY_DATABASE_URL:
    raise RuntimeError("DATABASE_URL не задано. Додайте змінну DATABASE_URL у файл .env")

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError("TEST_DATABASE_URL не задано. Додайте змінну TEST_DATABASE_URL у файл .env")

test_db_url = make_url(TEST_DATABASE_URL)
db_url = make_url(SQLALCHEMY_DATABASE_URL)

if test_db_url.database == db_url.database or test_db_url.database != "test_trip_db":
    raise RuntimeError("TEST_DATABASE_URL задано не правильно")

os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import main 
import models
from database import engine

main.app.state.limiter.enabled = False

# Таблиці, які будемо чистити перед кожним тестом.
# Порядок важливий: спочатку залежні таблиці, потім батьківські.
TABLES = ["activities", "expense_shares", "expenses", "contributions", "item_assignments", "items", "categories", "trip_users", "trips", "users"]


def _cleanup():
    """Очищає всі таблиці та скидає лічильники id (щоб id не росли між тестами)."""
    with engine.begin() as conn:
        db_name = conn.execute(text("SELECT current_database()")).scalar()

        if db_name != test_db_url.database:
            raise RuntimeError("TEST_DATABASE_URL задано не правильно")

        for table in TABLES:
            conn.execute(text(f"DELETE FROM {table}"))
        for table in ["items", "categories", "trips", "users", "contributions", "expenses", "expense_shares"]:
            conn.execute(text(
                "SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                "COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {t}".format(t=table)
            ))


@pytest.fixture(scope="session")
def client():
    """Клієнт, який «ходить» у наш API замість браузера (без HTTP-сервера)."""
    with engine.begin() as conn:
        db_name = conn.execute(text("SELECT current_database()")).scalar()

        if db_name != test_db_url.database:
            raise RuntimeError("TEST_DATABASE_URL задано не правильно")

        models.Base.metadata.drop_all(bind=conn)
        models.Base.metadata.create_all(bind=conn)

    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def fresh_db():
    """Гарантує, що кожен тест починається з порожньої БД."""
    _cleanup()
    yield
    _cleanup()


@pytest.fixture
def auth_headers(client):
    """
    Повертає функцію, яка реєструє користувача і повертає заголовки
    з Bearer-токеном (так само робить фронтенд після логіну).
    """
    def _make(username, password="password123"):
        r = client.post("/register", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        r = client.post("/login", data={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}
    return _make
