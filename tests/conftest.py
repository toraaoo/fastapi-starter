import os

# Settings require a database URL at import time; route tests never connect.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://test:test@localhost:5432/test"
)
