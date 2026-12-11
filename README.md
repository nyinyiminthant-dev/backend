# NEXUS AI backend

Python 3.12+ backend foundation using FastAPI, Pydantic Settings, SQLAlchemy 2 async, Alembic, and PostgreSQL.

## Local setup

1. Create a PostgreSQL database, copy `.env.example` to `.env`, and set a random `NEXUS_JWT_SECRET_KEY` (for example, generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`). For Neon, copy its connection URL from the dashboard and set it as `NEXUS_DATABASE_URL`; standard `postgresql://` URLs with `sslmode=require&channel_binding=require` are normalized for the backend's asyncpg driver.
2. From this directory, create and activate a virtual environment:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -e ".[dev]"
   ```

3. Apply database migrations to create or update every application table, then start the API:

   ```powershell
   alembic upgrade head
   uvicorn app.main:app --reload
   ```

The liveness endpoint is `GET /health/live`; readiness is `GET /health/ready` and checks the configured database. Authentication routes are available at `/api/v1/auth`; refresh tokens are rotated in an HttpOnly cookie. Chat streams over `/ws/chat`.

Authentication uses a unique username and password; new accounts are signed in immediately after registration. Usernames are 3–32 characters, case-insensitive, and may contain letters, numbers, dots, underscores, and hyphens (the first and last characters must be alphanumeric). Migration `0005_username_auth` derives existing usernames from the local part of each account's email and adds a suffix if needed to resolve collisions. Existing email values remain optional legacy data and are not used to authenticate.

The agent supports OpenAI, Gemini, and Groq through OpenAI-compatible chat-completions APIs. Set `NEXUS_AI_PROVIDER` to the chosen provider and configure its matching key: `NEXUS_OPENAI_API_KEY`, `NEXUS_GEMINI_API_KEY`, or `NEXUS_GROQ_API_KEY`. Gemini uses `NEXUS_GEMINI_MODEL` (default: `gemini-3.5-flash-lite`); Groq uses `NEXUS_GROQ_MODEL` (default: `openai/gpt-oss-120b`). Weather lookup uses Open-Meteo and needs no API key; `NEXUS_DEFAULT_WEATHER_LOCATION` sets the default city (Yangon), and users can override the location in their message. Current date and time come from the server clock; `NEXUS_DEFAULT_TIMEZONE` sets the default IANA timezone (Asia/Yangon), and users can request another timezone. The `tzdata` dependency provides timezone rules on Windows. Store credentials only in the local `.env` file; never commit them or paste them into chat. Restart the API after changing `.env`.

The React/Vite frontend is in `../frontend`. Copy its `.env.example` to `.env` to configure the API base URL.

Run the current tests with `pytest`.

