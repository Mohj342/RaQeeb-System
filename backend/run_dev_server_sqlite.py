"""Throwaway dev server for live frontend<->backend E2E verification.

Docker/Postgres are not installed on this machine, so this runs the REAL
app against a real (file-based, not in-memory - needs to survive across
the uvicorn worker) SQLite DB instead, seeded with one user per role for
manual/browser testing. Not for production use - it exists only so the
frontend can be exercised against a genuinely running backend right now.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.models.enums import UserRole
from app.models.organization import AppUser, Zone

DB_PATH = Path(__file__).parent / "_dev_sqlite.db"
if DB_PATH.exists():
    DB_PATH.unlink()

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base.metadata.create_all(engine)


def override_get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db

db = SessionLocal()
zone = Zone(name_ar="صنعاء - تجريبي", region="North")
db.add(zone)
db.commit()
db.refresh(zone)

PASSWORD = "DevTest123!"
for username, role in [
    ("traffic1", UserRole.TRAFFIC_OFFICER),
    ("security1", UserRole.SECURITY_OFFICER),
    ("manager1", UserRole.MANAGER),
    ("admin1", UserRole.SUPER_ADMIN),
]:
    db.add(AppUser(username=username, password_hash=hash_password(PASSWORD), role=role, zone_id=zone.zone_id))
db.commit()
db.close()

print("Seeded users (password for all: DevTest123!):")
print("  traffic1  / traffic_officer")
print("  security1 / security_officer")
print("  manager1  / manager")
print("  admin1    / super_admin")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
