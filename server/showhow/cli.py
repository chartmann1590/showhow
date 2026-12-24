"""Command line: showhow serve | create-user | reset-password."""
import argparse
import getpass
import os
import sys

from fastapi import HTTPException

from . import auth, db


def _password() -> str:
    pw = os.environ.get("SHOWHOW_PASSWORD") or getpass.getpass("Password (10 characters or more): ")
    if len(pw) < 10:
        sys.exit("The password must be at least 10 characters.")
    return pw


def main() -> None:
    p = argparse.ArgumentParser(prog="showhow")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the web server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--trust-proxy", default="127.0.0.1", help="comma separated proxy addresses to trust")
    c = sub.add_parser("create-user", help="add an account")
    c.add_argument("email")
    c.add_argument("--name", required=True)
    c.add_argument("--admin", action="store_true")
    r = sub.add_parser("reset-password", help="set a new password and sign out every device")
    r.add_argument("email")
    a = p.parse_args()
    if a.cmd == "serve":
        import uvicorn
        uvicorn.run("showhow.main:app", host=a.host, port=a.port, proxy_headers=True, forwarded_allow_ips=a.trust_proxy,
                    server_header=False, timeout_graceful_shutdown=5, access_log=False)
        return
    db.init()
    if a.cmd == "create-user":
        try:
            auth.create_user(a.email, a.name, _password(), "admin" if a.admin else "member")
        except HTTPException as exc:
            sys.exit(exc.detail)
        print(f"Added {a.email}.")
    else:
        user = db.one("SELECT * FROM users WHERE email=?", a.email)
        if not user:
            sys.exit("No account with that email.")
        auth.set_password(user["id"], _password())
        db.run("DELETE FROM sessions WHERE user_id=?", user["id"])
        print("Password changed.")


if __name__ == "__main__":
    main()
