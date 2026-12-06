"""Authentic staff sessions for tests with isolated SQLite state."""

import secrets

from fastapi.testclient import TestClient

from backend.staff_api import NewAccount
from backend.staff_auth import HASHER, StaffStore


def add_account(store, username, full_name, role):
    password = secrets.token_urlsafe(24)
    fields = NewAccount(username=username, email=username + "@example.test", full_name=full_name,
                        role=role, password=password)
    with store.connect(write=True) as db:
        user = store.create_account(db, fields, HASHER.hash(password))
    return user, password


def sign_in(client, user, password, remember=False, *, legacy_role=None):
    response = client.post("/api/staff/login", headers={"X-TerraScope-Auth": "1"}, json={
        "identifier": user["username"], "password": password, "remember": remember,
        **({"role": legacy_role} if legacy_role is not None else {}),
    })
    if response.is_success:
        client.headers["X-TerraScope-CSRF"] = response.json()["csrf"]
    return response


def staff_client(app, database, full_name):
    app.state.staff_store = StaffStore(database)
    user, password = add_account(app.state.staff_store, "test-admin", full_name, "administrator")
    client = TestClient(app)
    response = sign_in(client, user, password)
    if not response.is_success:
        client.close()
        raise AssertionError(response.text)
    return client
