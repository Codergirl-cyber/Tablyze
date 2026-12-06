import os
from supabase import create_client

SUPABASE_URL = "https://lttegoacdexetogpduau.supabase.co"
SUPABASE_PUBLISHABLE_KEY = "sb_publishable_0Satb3UeLJSumGOsrpkbIA_m0ubZ1gu"
SUPABASE_JWKS_URL = "https://lttegoacdexetogpduau.supabase.co/auth/v1/.well-known/jwks.json"

print("Testing Supabase connection...")

try:
    supabase = create_client(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY)
    print("Supabase client created successfully!")

    response = supabase.auth.get_session()
    print("Supabase Auth endpoint is accessible.")

except Exception as e:
    print("Connection failed:")
    print(e)