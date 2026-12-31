"""Write the demo logins to data/auth_users.json with bcrypt password hashes.

    python scripts/seed_users.py                  # password from DEMO_PASSWORD (default Demo@2026)
    python scripts/seed_users.py --password 'S0mething-long'

The accounts are real rows of ../synthetic-rbi/sql/data/app_users.csv (one per tenant and role in
app/security/auth.py DEMO_ACCOUNTS). Log in with the username (employee code) or the email.
The API also creates this file on first use if it's missing.
"""
import argparse, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.security import auth  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--password")
a = ap.parse_args()
auth.seed_users(a.password)
print(f"{'username':12s} {'tenant':6s} {'role':20s} name")
for u in auth.demo_logins():
    print(f"{u['username']:12s} {u['tenant']:6s} {u['role']:20s} {u['name']}")
