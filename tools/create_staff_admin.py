"""Initialize the local staff database and create its first administrator."""

from getpass import getpass

from fastapi import HTTPException
from pydantic import ValidationError

from backend.staff_api import NewAccount
from backend.staff_auth import HASHER, StaffStore


def main():
    store = StaffStore()
    with store.connect() as db:
        if db.execute("SELECT 1 FROM users WHERE role='administrator' LIMIT 1").fetchone():
            raise SystemExit("An administrator already exists. Use Administration for account management.")
    print("Create the first TerraScope administrator.")
    username = input("Username: ").strip()
    full_name = input("Display name: ").strip()
    email = input("Email: ").strip()
    password = getpass("Password (12 or more characters): ")
    if password != getpass("Confirm password: "):
        raise SystemExit("The passwords do not match.")
    try:
        fields = NewAccount(username=username, full_name=full_name, email=email, role="administrator", password=password)
        password_hash = HASHER.hash(fields.password)
        with store.connect(write=True) as db:
            if db.execute("SELECT 1 FROM users WHERE role='administrator' LIMIT 1").fetchone():
                raise SystemExit("Staff setup was already completed.")
            user = store.create_account(db, fields, password_hash)
            store.log("administrator_initialized", user, resource=user["id"], db=db)
    except ValidationError as error:
        detail = "\n".join(f"{item['loc'][0]}: {item['msg']}" for item in error.errors(include_input=False))
        raise SystemExit(detail) from None
    except HTTPException as error:
        raise SystemExit(error.detail) from None
    print(f"Created administrator {user['username']}. Open Staff Login in TerraScope.")


if __name__ == "__main__":
    main()
