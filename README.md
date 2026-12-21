# Smart Trip App

Full-stack travel planner: **FastAPI** backend (PostgreSQL) + **Vue 3 / Vite** frontend.

| Component | Tech | Port |
|---|---|---|
| Frontend | Vue 3 + Vite | `http://localhost:5173` |
| Backend API | FastAPI + Uvicorn | `http://localhost:8000` (`/docs`) |
| Database | PostgreSQL 15 (Docker) | `localhost:5432` |
| DB Admin | pgAdmin 4 (Docker) | `http://localhost:5050` |

## Structure

```
trip_app/
├── trip_backend/          # FastAPI + SQLAlchemy
│   ├── main.py            # routes + CORS
│   ├── database.py        # engine / session
│   ├── models.py          # SQLAlchemy models
│   ├── schemas.py         # Pydantic schemas
│   ├── auth.py            # JWT + Argon2id (pwdlib)
│   ├── docker-compose.yaml# db + pgadmin
│   ├── init.sql          # auto-creates test_trip_db on first PostgreSQL init
│   └── .env.example       # copy to .env
└── trip_frontend/         # Vue 3 + Vite
    ├── src/services/api.js
    └── .env.example       # copy to .env
```

## Local setup

### 1. Backend

```bash
cd trip_backend
cp .env.example .env
# edit .env: set your own DB credentials + a strong SECRET_KEY
python -c "import secrets; print(secrets.token_urlsafe(64))"

docker compose up -d db          # PostgreSQL on :5432
docker compose up -d pgadmin     # optional, on :5050

# On the first run with an empty volume, PostgreSQL auto-creates the main DB
# (POSTGRES_DB) and the test DB (test_trip_db) via init.sql.

python -m venv venv
```

Both `DATABASE_URL` and `TEST_DATABASE_URL` must use the `postgresql+psycopg://` scheme.

Activate the virtual environment for your shell:

- Windows Git Bash: `source venv/Scripts/activate`
- Windows PowerShell: `.\venv\Scripts\Activate.ps1`
- Linux/macOS: `source venv/bin/activate`

```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Tables are created automatically on first startup (`Base.metadata.create_all`).

### 2. Frontend

Requires Node.js `^22.22.2 || ^24.15.0 || >=26.0.0` and npm `>=9.0.0`. After cloning, use `npm ci` to install the versions in the lockfile.

```bash
cd trip_frontend
cp .env.example .env             # VITE_API_URL=http://localhost:8000
npm ci
npm run dev                      # http://localhost:5173
```

Run `npm run lint` to apply automatic fixes, or `npm run lint:ci` to check without changing files.

> The frontend port is the Vite default (`5173`). The backend CORS policy allows
> `http://localhost:5173` and `http://localhost:3000` — adjust
> `allow_origins` in `trip_backend/main.py` if you change the port.

## API

Interactive docs: <http://localhost:8000/docs>

`POST /register` · `POST /login` · `GET/POST /trips/` · `GET/DELETE /trips/{id}` ·
categories · items · participants. All endpoints except `/register` and `/login`
require `Authorization: Bearer <token>`.

## Testing

### Backend

```bash
cd trip_backend
# .env must contain TEST_DATABASE_URL pointing to test_trip_db
python -m pytest tests -q
```

- Tests run against a dedicated DB `test_trip_db` (never the dev DB `trip_db`).
- `test_trip_db` is auto-created by `init.sql` on the first PostgreSQL init.
- To reset the whole environment (drops all data, including dev DB): `docker compose down -v && docker compose up -d db`.

### Frontend

After `npm ci`, run the frontend tests once or in watch mode:

```bash
cd trip_frontend
npm test                         # run once
npm run test:watch               # rerun on changes
```

Component tests in `trip_frontend/tests/` use Vitest, Vue Test Utils, and jsdom. No backend or database is required.

## Security notes

- `.env` files are **git-ignored**; only `.env.example` templates are committed.
- Never commit real credentials — rotate `SECRET_KEY` if it is ever exposed.
- `SECRET_KEY` must be set, otherwise JWT signing fails at import time.
- `ACCESS_TOKEN_EXPIRE_MINUTES` is optional and defaults to 60 minutes.
