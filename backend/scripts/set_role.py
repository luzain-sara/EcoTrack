"""Secure provisioning of admin / driver accounts.

Needs the service-role key from backend/.env, so only someone with server access
can run it. The person must have registered first. Run from the backend folder:

    python -m scripts.set_role user@example.com admin
    python -m scripts.set_role user@example.com admin --incident-officer
    python -m scripts.set_role user@example.com driver
    python -m scripts.set_role user@example.com citizen
"""
import argparse
import sys

from app.db import get_db
from app.services.events import audit


def find_user_id(db, email: str) -> str | None:
    page = 1
    while True:
        users = db.auth.admin.list_users(page=page, per_page=100)
        for user in users:
            if (user.email or "").lower() == email.lower():
                return user.id
        if len(users) < 100:
            return None
        page += 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Set a user's role")
    parser.add_argument("email")
    parser.add_argument("role", choices=["citizen", "admin", "driver"])
    parser.add_argument("--incident-officer", action="store_true",
                        help="allow this admin to see serious incidents")
    args = parser.parse_args()
    if args.incident_officer and args.role != "admin":
        parser.error("--incident-officer is only valid with the admin role")

    db = get_db()
    user_id = find_user_id(db, args.email)
    if user_id is None:
        print("No account with that email. Register it first.")
        return 1
    values = {"role": args.role, "is_incident_officer": args.incident_officer}
    if not db.table("profiles").update(values).eq("id", user_id).execute().data:
        print("The account has no profile row. Run the database migration first.")
        return 1
    audit(db, None, "ROLE_CHANGED", "profile", user_id, values)
    print(f"Role set to {args.role}" + (" (incident officer)" if args.incident_officer else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
