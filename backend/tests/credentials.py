from functools import lru_cache

from auth import hash_password
from models import AppUser

PASSWORD = "fixture-only-password"


@lru_cache(maxsize=1)
def fixture_password_hash():
    return hash_password(PASSWORD)


def add_admin(db):
    db.add(AppUser(login="admin", full_name="Администратор", role="ADMIN",
                   password_hash=fixture_password_hash(), is_active=True))


def sign_in(client, login):
    response = client.post("/api/auth/login", json={"login": login, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return response
