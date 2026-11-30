"""Check the App Store Connect API key secrets before spending a macOS build on them.

Signs a token exactly like altool does (ES256, team key: kid + iss), asks App Store
Connect for the app with this bundle ID, and determines the next whole-number build
number (higher than any existing TestFlight build for this version, pubspec.yaml's
build number, and github.run_number). Exits non-zero with a plain explanation if the
key is rejected or can't see the app.

Env: KEY_ID, ISSUER_ID, KEY_P8 (the .p8 text, or base64 of it), BUNDLE_ID.
Optional env: BUILD_NAME, PUBSPEC_PATH (default: pubspec.yaml), RUN_NUMBER, GITHUB_OUTPUT.
Needs: pip install "pyjwt[crypto]"
"""

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import jwt
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_private_key,
)


def fail(message: str) -> None:
    print(f"::error::{message}")
    sys.exit(1)


def parse_pubspec_version(pubspec_path: Path) -> tuple[str, int]:
    """Read (version_name, build_number) from pubspec.yaml, returning ('', 0) if absent."""
    if not pubspec_path.is_file():
        return "", 0
    for line in pubspec_path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*version\s*:\s*['\"]?([^'\"#\s]+)", line)
        if not match:
            continue
        raw = match.group(1)
        if "+" in raw:
            name, build = raw.split("+", 1)
            return name, int(build) if build.isdigit() else 0
        return raw, 0
    return "", 0


def parse_build_head(version_str: str) -> int:
    """Extract the leading integer from an Apple CFBundleVersion string (e.g. '12' or '12.1')."""
    head = version_str.strip().split(".", 1)[0]
    return int(head) if head.isdigit() else 0


def asc_get_json(url: str, token: str) -> dict:
    """GET JSON from App Store Connect API with a bearer JWT."""
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def find_highest_asc_build(app_id: str, build_name: str, token: str) -> int:
    """Return the highest integer build number on App Store Connect for this app/version."""
    params = {
        "filter[app]": app_id,
        "fields[builds]": "version",
        "limit": "200",
    }
    if build_name:
        params["filter[preReleaseVersion.version]"] = build_name
    next_url: str | None = f"https://api.appstoreconnect.apple.com/v1/builds?{urllib.parse.urlencode(params)}"

    highest = 0
    for _ in range(25):  # safety cap against unexpected pagination loops
        if not next_url:
            break
        payload = asc_get_json(next_url, token)
        for item in payload.get("data", []):
            ver = item.get("attributes", {}).get("version", "")
            highest = max(highest, parse_build_head(str(ver)))
        next_url = payload.get("links", {}).get("next")
    return highest


def compute_next_build_number(highest_asc: int, run_number: int, pubspec_build: int) -> int:
    """Pick a whole-number build number strictly above existing TestFlight builds."""
    return max(highest_asc + 1, run_number, pubspec_build, 1)


def main() -> None:
    key_id = os.environ.get("KEY_ID", "").strip()
    issuer_id = os.environ.get("ISSUER_ID", "").strip()
    key_p8 = os.environ.get("KEY_P8", "").replace("\r", "").strip()
    bundle_id = os.environ.get("BUNDLE_ID", "").strip()

    if not re.fullmatch(r"[A-Z0-9]{10}", key_id):
        fail(f"APP_STORE_CONNECT_KEY_ID should be 10 capital letters/digits (the part after AuthKey_ in the "
             f".p8 file name); it is {len(key_id)} characters long.")
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", issuer_id):
        fail("APP_STORE_CONNECT_ISSUER_ID should look like 9bb02849-fe6e-465c-a8b7-fa524f3f9dd3 "
             "(Users and Access > Integrations > App Store Connect API > Team Keys).")
    if "BEGIN PRIVATE KEY" not in key_p8:
        try:
            key_p8 = base64.b64decode("".join(key_p8.split())).decode().replace("\r", "").strip()
        except ValueError:
            pass
    if "BEGIN PRIVATE KEY" not in key_p8:
        fail("APP_STORE_CONNECT_KEY_P8 should be the whole .p8 file, from -----BEGIN PRIVATE KEY----- "
             "to -----END PRIVATE KEY-----.")

    def fingerprint(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:12]

    # GitHub masks secret values in logs; these short hashes reveal nothing but can be compared
    # with the hashes of the known-good values to see which secret differs.
    try:
        public_key = load_pem_private_key(key_p8.encode(), password=None).public_key().public_bytes(
            Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        p8_print = fingerprint(public_key)
    except Exception:
        p8_print = "unreadable"
    print(f"Fingerprints: key id {fingerprint(key_id.encode())}, issuer {fingerprint(issuer_id.encode())}, "
          f"p8 public key {p8_print}")

    now = int(time.time())
    try:
        token = jwt.encode(
            {"iss": issuer_id, "iat": now, "exp": now + 600, "aud": "appstoreconnect-v1"},
            key_p8,
            algorithm="ES256",
            headers={"kid": key_id, "typ": "JWT"},
        )
    except Exception as exc:  # malformed key text
        fail(f"APP_STORE_CONNECT_KEY_P8 is not a usable private key ({exc.__class__.__name__}). "
             "Paste the .p8 file again, unchanged.")

    query = urllib.parse.urlencode({"filter[bundleId]": bundle_id, "fields[apps]": "name,bundleId"})
    try:
        apps = asc_get_json(f"https://api.appstoreconnect.apple.com/v1/apps?{query}", token).get("data", [])
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        if exc.code == 401:
            fail(f"Apple rejected the API key (401). Key ID {key_id} must be the ID of the same key whose "
                 ".p8 you pasted (the .p8 file is named AuthKey_<Key ID>.p8), it must be a Team key "
                 "(not an Individual key), and the Issuer ID must be the one shown above the Team Keys list.")
        if exc.code == 403:
            fail(f"The API key works but isn't allowed to read apps (403). Give it the App Manager or "
                 f"Admin role. Apple said: {body[:300]}")
        fail(f"App Store Connect answered {exc.code}: {body[:300]}")
    except urllib.error.URLError as exc:
        fail(f"Couldn't reach App Store Connect: {exc.reason}")

    match = [a for a in apps if a.get("attributes", {}).get("bundleId") == bundle_id]
    if not match:
        fail(f"The API key works, but App Store Connect has no app with bundle ID {bundle_id}. "
             "Create it under Apps > + > New App first.")

    app = match[0]
    print(f"API key {key_id} OK. App Store Connect app: {app['attributes'].get('name')} "
          f"({bundle_id}, Apple ID {app['id']}).")

    pubspec_name, pubspec_build = parse_pubspec_version(
        Path(os.environ.get("PUBSPEC_PATH", "pubspec.yaml"))
    )
    build_name = os.environ.get("BUILD_NAME", "").strip() or pubspec_name
    run_number_raw = os.environ.get("RUN_NUMBER", "1").strip()
    run_number = int(run_number_raw) if run_number_raw.isdigit() else 1

    highest_asc = 0
    try:
        highest_asc = find_highest_asc_build(app["id"], build_name, token)
    except (urllib.error.HTTPError, urllib.error.URLError) as exc:
        print(f"::warning::Could not query existing App Store Connect builds ({exc}); "
              f"falling back to run number {run_number}.")

    next_build = compute_next_build_number(highest_asc, run_number, pubspec_build)
    print(f"Version {build_name or '(unknown)'}: highest App Store Connect build={highest_asc}, "
          f"run_number={run_number}, pubspec_build={pubspec_build} -> using build number {next_build}.")

    github_output = os.environ.get("GITHUB_OUTPUT", "").strip()
    if github_output:
        with open(github_output, "a", encoding="utf-8") as fh:
            fh.write(f"build_number={next_build}\n")
            if build_name:
                fh.write(f"build_name={build_name}\n")


if __name__ == "__main__":
    main()
