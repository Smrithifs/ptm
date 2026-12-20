"""Turn on "Continue with Google".

1. console.cloud.google.com > APIs & Services > Credentials >
   Create credentials > OAuth client ID > Web application.
2. Authorised redirect URI: http://localhost:8510/oauth2callback
3. Put the client ID and secret in .env (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET).
4. python scripts/google_auth_setup.py, then restart the app.
"""
import json
import os
import secrets
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    load_dotenv(ROOT / ".env")
    cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not (cid and secret):
        sys.exit("Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env first.")
    target = ROOT / ".streamlit" / "secrets.toml"      # git-ignored
    if target.exists():
        sys.exit(f"{target} already exists; edit or remove it yourself.")
    values = {
        "redirect_uri": "http://localhost:8510/oauth2callback",
        "cookie_secret": secrets.token_hex(32),
        "client_id": cid,
        "client_secret": secret,
        "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
    }
    target.write_text("[auth]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in values.items()))
    target.chmod(0o600)
    print("Google sign-in is on. Restart the app.")


if __name__ == "__main__":
    main()
