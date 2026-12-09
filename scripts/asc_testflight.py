# /// script
# requires-python = ">=3.12"
# dependencies = ["httpx>=0.27", "pyjwt[crypto]>=2.9"]
# ///
"""Wait for an uploaded Self Sensored build to finish processing, write its What to Test, hand it to the owner.

Usage (from the repo root of the commit the build was made from):
    uv run scripts/asc_testflight.py <build-number> [--since <commit of the previous TestFlight build>]

What to Test lists the commit subjects since that commit; with no --since it says this is the first build, and a
build with no new commits says it renews TestFlight's 90-day limit.

Reads ASC_KEY_ID, ASC_ISSUER_ID and TESTFLIGHT_EMAIL from ~/.config/voice-in-my-head/secrets.env (the team's key is
shared with Voice in My Head) and the key from AuthKey_<ASC_KEY_ID>.p8 beside it. The internal group "Owner"
(created when missing) has access to every build. The tester is TESTFLIGHT_EMAIL, or the team's Account Holder
when it is empty.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

import httpx
import jwt

CONFIG_DIR = Path.home() / ".config" / "voice-in-my-head"
SECRETS = CONFIG_DIR / "secrets.env"
REPO = Path(__file__).resolve().parent.parent
# App Store Connect refuses a What to Test longer than this.
WHATS_NEW_MAX_CHARS = 4000
FIRST_BUILD_NOTE = "First TestFlight build of Self Sensored."
RENEWAL_NOTE = "Nothing new since the last build: this one renews TestFlight's 90-day limit."
API = "https://api.appstoreconnect.apple.com/v1"
BUNDLE_ID = "com.ladvien.selfsensored"
GROUP_NAME = "Owner"
TOKEN_LIFETIME_S = 1200
POLL_INTERVAL_S = 60
POLL_LIMIT_S = 60 * 60
HTTP_TIMEOUT_S = 60.0
ERROR_CHARS = 400


class AscError(Exception):
    pass


def read_secrets() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in SECRETS.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


class Asc:
    def __init__(self, key_id: str, issuer: str):
        self._key_id = key_id
        self._issuer = issuer
        self._key = (CONFIG_DIR / f"AuthKey_{key_id}.p8").read_text()
        self._http = httpx.Client(timeout=HTTP_TIMEOUT_S)

    def _headers(self) -> dict[str, str]:
        now = int(time.time())
        token = jwt.encode(
            {"iss": self._issuer, "iat": now, "exp": now + TOKEN_LIFETIME_S, "aud": "appstoreconnect-v1"},
            self._key, algorithm="ES256", headers={"kid": self._key_id, "typ": "JWT"},
        )
        return {"Authorization": f"Bearer {token}"}

    def request(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None,
                ok: tuple[int, ...] = (200, 201, 204)) -> httpx.Response:
        response = self._http.request(method, f"{API}{path}", params=params, json=body, headers=self._headers())
        if response.status_code not in ok:
            raise AscError(f"{method} {path}: HTTP {response.status_code}: {response.text[:ERROR_CHARS]}")
        return response


def find_app(asc: Asc) -> str:
    apps = asc.request("GET", "/apps", params={"filter[bundleId]": BUNDLE_ID}).json()["data"]
    if not apps:
        raise AscError(f"no App Store Connect app record for {BUNDLE_ID}: create it in App Store Connect first")
    return apps[0]["id"]


def whats_new(since: str | None) -> str:
    """Commit subjects since `since`, newest first, cut to what TestFlight takes; counted, never dropped unsaid."""
    if since is None:
        return FIRST_BUILD_NOTE
    log = subprocess.run(["git", "-C", str(REPO), "log", "--format=%s", f"{since}..HEAD"],
                         capture_output=True, text=True)
    if log.returncode != 0:
        raise AscError(f"git log {since}..HEAD failed: {log.stderr.strip()[:ERROR_CHARS]}")
    subjects = [s for s in log.stdout.splitlines() if s]
    if not subjects:
        return RENEWAL_NOTE
    text, shown = "", 0
    for subject in subjects:
        candidate = f"{text}\n- {subject}" if text else f"- {subject}"
        rest = len(subjects) - shown - 1
        if len(candidate) + len(more_line(rest)) > WHATS_NEW_MAX_CHARS:
            break
        text, shown = candidate, shown + 1
    return text + more_line(len(subjects) - shown)


def more_line(count: int) -> str:
    return f"\n\nAnd {count} more commits." if count else ""


def set_whats_new(asc: Asc, app_id: str, build_id: str, text: str) -> None:
    """Write the build's What to Test in the app's primary locale; an existing empty one is filled, not duplicated."""
    locale = asc.request("GET", f"/apps/{app_id}").json()["data"]["attributes"]["primaryLocale"]
    present = [loc for loc in asc.request("GET", f"/builds/{build_id}/betaBuildLocalizations").json()["data"]
               if loc["attributes"]["locale"] == locale]
    if present:
        asc.request("PATCH", f"/betaBuildLocalizations/{present[0]['id']}", body={"data": {
            "type": "betaBuildLocalizations", "id": present[0]["id"], "attributes": {"whatsNew": text},
        }})
        return
    asc.request("POST", "/betaBuildLocalizations", body={"data": {
        "type": "betaBuildLocalizations",
        "attributes": {"locale": locale, "whatsNew": text},
        "relationships": {"build": {"data": {"type": "builds", "id": build_id}}},
    }})


def wait_for_build(asc: Asc, app_id: str, build: str) -> str:
    deadline = time.monotonic() + POLL_LIMIT_S
    while True:
        builds = asc.request("GET", "/builds", params={"filter[app]": app_id, "filter[version]": build}).json()["data"]
        state = builds[0]["attributes"]["processingState"] if builds else "NOT YET LISTED"
        print(f"build {build}: {state}", flush=True)
        if state == "VALID":
            return builds[0]["id"]
        if state in ("FAILED", "INVALID"):
            raise AscError(f"build {build} finished processing as {state}")
        if time.monotonic() > deadline:
            raise AscError(f"build {build} still {state} after {POLL_LIMIT_S // 60} minutes")
        time.sleep(POLL_INTERVAL_S)


def owner_group(asc: Asc, app_id: str) -> str:
    groups = asc.request("GET", "/betaGroups", params={"filter[app]": app_id, "filter[name]": GROUP_NAME}).json()["data"]
    if groups:
        return groups[0]["id"]
    created = asc.request("POST", "/betaGroups", body={"data": {
        "type": "betaGroups",
        "attributes": {"name": GROUP_NAME, "isInternalGroup": True, "hasAccessToAllBuilds": True},
        "relationships": {"app": {"data": {"type": "apps", "id": app_id}}},
    }})
    return created.json()["data"]["id"]


def tester_user(asc: Asc, email: str | None) -> dict:
    params = {"filter[username]": email} if email else {"filter[roles]": "ACCOUNT_HOLDER"}
    users = asc.request("GET", "/users", params=params).json()["data"]
    if not users:
        raise AscError(f"no App Store Connect user {'named ' + email if email else 'with the Account Holder role'}")
    return users[0]["attributes"]


def add_tester(asc: Asc, group_id: str, user: dict) -> None:
    """Make the user a tester in the group; one who already is stays as is (assigning again is a 409)."""
    email = user["username"]
    members = asc.request("GET", "/betaTesters",
                          params={"filter[email]": email, "filter[betaGroups]": group_id}).json()["data"]
    if members:
        return
    created = asc.request("POST", "/betaTesters", ok=(201, 409), body={"data": {
        "type": "betaTesters",
        "attributes": {"email": email, "firstName": user.get("firstName"), "lastName": user.get("lastName")},
        "relationships": {"betaGroups": {"data": [{"type": "betaGroups", "id": group_id}]}},
    }})
    if created.status_code == 201:
        return
    testers = asc.request("GET", "/betaTesters", params={"filter[email]": email}).json()["data"]
    if not testers:
        raise AscError(f"creating tester {email} conflicted, but no tester has that email")
    asc.request("POST", f"/betaGroups/{group_id}/relationships/betaTesters",
                body={"data": [{"type": "betaTesters", "id": testers[0]["id"]}]})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("build")
    parser.add_argument("--since", help="the commit the previous TestFlight build was made from")
    args = parser.parse_args()
    values = read_secrets()
    missing = [k for k in ("ASC_KEY_ID", "ASC_ISSUER_ID") if not values.get(k)]
    if missing:
        print(f"asc_testflight: {', '.join(missing)} missing from {SECRETS}", file=sys.stderr)
        return 1
    try:
        notes = whats_new(args.since)
        asc = Asc(values["ASC_KEY_ID"], values["ASC_ISSUER_ID"])
        app_id = find_app(asc)
        build_id = wait_for_build(asc, app_id, args.build)
        set_whats_new(asc, app_id, build_id, notes)
        group_id = owner_group(asc, app_id)
        user = tester_user(asc, values.get("TESTFLIGHT_EMAIL") or None)
        add_tester(asc, group_id, user)
    except (AscError, httpx.HTTPError, OSError) as exc:
        print(f"asc_testflight: {exc}", file=sys.stderr)
        return 1
    print(f"build {args.build} VALID; group {GROUP_NAME}; tester {user['username']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
