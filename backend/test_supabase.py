import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env", override=False)

SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()

if not SUPABASE_URL or not SUPABASE_PUBLISHABLE_KEY:
    print("Missing SUPABASE_URL or SUPABASE_PUBLISHABLE_KEY in environment.")
    sys.exit(1)

SUPABASE_JWKS_URL = os.getenv(
    "SUPABASE_JWKS_URL",
    f"{SUPABASE_URL.rstrip('/')}/auth/v1/.well-known/jwks.json",
).strip()

print("Testing Supabase connection...")

try:
    supabase = create_client(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY)
    print("Supabase client created successfully!")

    response = supabase.auth.get_session()
    print("Supabase Auth endpoint is accessible.")

except Exception as e:
    print("Connection failed:")
    print(e)