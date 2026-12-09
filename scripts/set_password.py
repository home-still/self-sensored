# /// script
# requires-python = ">=3.12"
# dependencies = ["argon2-cffi>=23.1", "httpx>=0.27"]
# ///
"""Set the Self Sensored account's password, and keep it where the iOS release build reads it.

Run it yourself in a terminal; it prompts with hidden input, so the password never reaches a chat or a log:
    uv run scripts/set_password.py [email]

It hashes the password with the API's own Argon2id parameters, updates that one row of `users` on the database
host, checks the new password against the live login endpoint, and writes SELF_SENSORED_EMAIL and
SELF_SENSORED_PASSWORD (mode 600) to ~/.config/voice-in-my-head/self-sensored.env, which
scripts/gen_secrets_xcconfig.sh turns into the app's built-in login.
"""
import getpass
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx
from argon2 import PasswordHasher, Type

DEFAULT_EMAIL = "cthomasbrittain@yahoo.com"
LOGIN_URL = "https://health.lolzlab.com/auth/login"
DB_HOST = "four"
DB_NAME = "self_sensored"
ENV_FILE = Path.home() / ".config" / "voice-in-my-head" / "self-sensored.env"
# Must equal api/src/handlers/auth_handler.rs `argon2()`: Argon2id v1.3, m=19 MiB, t=2, p=1, 32-byte output.
ARGON2_MEMORY_KIB = 19456
ARGON2_TIME_COST = 2
ARGON2_PARALLELISM = 1
ARGON2_HASH_BYTES = 32
ARGON2_SALT_BYTES = 16
EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
HTTP_TIMEOUT_S = 30.0


def main() -> int:
    email = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_EMAIL
    if not EMAIL_PATTERN.match(email):
        print(f"set_password: {email!r} is not a plain email address", file=sys.stderr)
        return 1
    password = getpass.getpass(f"New password for {email}: ")
    if len(password) < 8:
        print("set_password: the API refuses passwords under 8 characters", file=sys.stderr)
        return 1
    if getpass.getpass("Again: ") != password:
        print("set_password: the two entries differ", file=sys.stderr)
        return 1

    hasher = PasswordHasher(time_cost=ARGON2_TIME_COST, memory_cost=ARGON2_MEMORY_KIB,
                            parallelism=ARGON2_PARALLELISM, hash_len=ARGON2_HASH_BYTES,
                            salt_len=ARGON2_SALT_BYTES, type=Type.ID)
    hashed = hasher.hash(password)
    # The hash holds only [A-Za-z0-9$=,+/], and the email matched EMAIL_PATTERN: neither can break the literal.
    sql = f"update users set password_hash = '{hashed}' where email = '{email}';\n"
    done = subprocess.run(
        ["ssh", DB_HOST, f"sudo -n -u postgres psql -d {DB_NAME} -v ON_ERROR_STOP=1 -At"],
        input=sql, capture_output=True, text=True,
    )
    if done.returncode != 0 or done.stdout.strip() != "UPDATE 1":
        print(f"set_password: database update failed (exit {done.returncode}): "
              f"{done.stdout.strip()} {done.stderr.strip()[:400]}", file=sys.stderr)
        return 1

    answer = httpx.post(LOGIN_URL, json={"email": email, "password": password}, timeout=HTTP_TIMEOUT_S)
    if answer.status_code != 200:
        print(f"set_password: row updated, but the live login answered HTTP {answer.status_code}", file=sys.stderr)
        return 1

    ENV_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(f"SELF_SENSORED_EMAIL={email}\nSELF_SENSORED_PASSWORD={password}\n")
    print(f"password set for {email}; live login accepts it; wrote {ENV_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
