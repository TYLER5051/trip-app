"""
Налаштування pytest для бекенду.

Запуск тестів (з папки trip_backend):
    venv/Scripts/python -m pytest tests -v

ВАЖЛИВО:
- перед запуском має бути піднята БД (docker compose up -d db);
- тести працюють ТІЛЬКИ з окремою тестовою БД test_trip_db
  (змінна TEST_DATABASE_URL у .env), ніколи з dev-базою;
- усі деструктивні операції (drop_all/create_all, очищення) спочатку
  перевіряють current_database() і блокуються, якщо це не тестова БД;
- schema-фікстура створює/перестворює схему; модельні (model-only) тести
  працюють без TestClient через фікстуру db_session.

Структура тестів — доменні підпакети (auth/, trips/, items/, categories/,
budget/, database/, activity/, perf/), див. tests/README.md
"""
import os
import sys

# Кладемо корінь бекенду (тут лежать main.py, models.py, ...) у sys.path,
# щоб python міг робити "import main" з тестів.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text, create_engine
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

if test_db_url.port != 5432 or test_db_url.host not in ("localhost", "127.0.0.1") or test_db_url.query or test_db_url.drivername != "postgresql+psycopg":
    raise RuntimeError("TEST_DATABASE_URL задано не правильно")

def _assert_test_db(conn):
    db_name = conn.execute(text("SELECT current_database()")).scalar()
    if db_name != test_db_url.database:
        raise RuntimeError(
            f"Очікувалась тестова БД {test_db_url.database!r}, "
            f"але current_database() = {db_name!r}"
        )

check_engine = create_engine(test_db_url)

try:
    with check_engine.connect() as conn:
        _assert_test_db(conn)
finally:
    check_engine.dispose()

os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import main
import models
from database import engine, SessionLocal

main.app.state.limiter.enabled = False

# Таблиці, які будемо чистити перед кожним тестом.
# Порядок важливий: спочатку залежні таблиці, потім батьківські.
TABLES = ["activities", "expense_shares", "expenses", "contributions", "item_assignments", "items", "categories", "trip_users", "financial_transactions", "trips", "users"]

SEQUENCED_TABLES = ["items", "categories", "financial_transactions", "trips", "users", "contributions", "expenses", "expense_shares"]

def _cleanup():
    """Очищає всі таблиці та скидає лічильники id (щоб id не росли між тестами)."""
    with engine.begin() as conn:
        _assert_test_db(conn)

        for table in TABLES:
            conn.execute(text(f"DELETE FROM {table}"))
        for table in SEQUENCED_TABLES:
            conn.execute(text(
                "SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                "COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {t}".format(t=table)
            ))


@pytest.fixture(scope="session", autouse=True)
def schema():
    """
    Одноразово (на сесію) перестворює схему в тестовій БД.
    Винесено з client, щоб model-only тести працювали без TestClient.
    """
    with engine.begin() as conn:
        _assert_test_db(conn)
        models.Base.metadata.drop_all(bind=conn)
        models.Base.metadata.create_all(bind=conn)
    yield


@pytest.fixture
def db_session(schema):
    """Окрема ORM-сесія для модельних тестів (без TestClient)."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(scope="session")
def client(schema):
    """Клієнт, який «ходить» у наш API замість браузера (без HTTP-сервера)."""
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def fresh_db(schema):
    """Гарантує, що кожен тест починається з порожньої тестової БД."""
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
