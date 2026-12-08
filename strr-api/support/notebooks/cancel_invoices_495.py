"""REGBACKLOG-495: cancel the early renewals' unpaid invoices.

Run it a cell at a time in VS Code: each "# %%" line starts a cell. Setup, settings and how to read the results are in
cancel_invoices_495.md, next to this file.

The cancel cells (5 and 6) do nothing until CONFIRM = True is set in them. Never type the secret into this file.
"""

# %% 1. Settings
# Reads the settings from environment variables, and asks for any that aren't set.
import base64
import csv
import glob
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path

# The data folder, outside the repo: it holds the input list and receives every results CSV
DATA_DIR = Path(os.getenv("CANCEL_495_DATA_DIR") or input("Data folder (outside the repo): ")).expanduser().resolve()
assert DATA_DIR.is_dir(), f"not a folder: {DATA_DIR}"
inside_repo = [parent for parent in (DATA_DIR, *DATA_DIR.parents) if (parent / ".git").exists()]
assert not inside_repo, f"the data folder is inside the git repository {inside_repo[0]}; use a folder outside it"
INVOICES_CSV = (
    DATA_DIR / "invoices_to_cancel_495.csv"
)  # application_id, application_number, invoice_id, payment_account
URGENT = ["11411878", "10081420"]  # windows open 2026-12-13 and 2026-12-14
DELAY = 0.3  # seconds between invoices

# Addresses per environment, from strr-api's Cloud Run settings (2026-12-08); environment variables override them
DEFAULTS = {
    "dev": {
        "PAY_API_URL": "https://pay-api-dev-142173140222.northamerica-northeast1.run.app",
        "KEYCLOAK_AUTH_TOKEN_URL": "https://dev.loginproxy.gov.bc.ca/auth/realms/bcregistry/protocol/openid-connect/token",
    },
    "test": {
        "PAY_API_URL": "https://pay-api-test-129641755850.northamerica-northeast1.run.app",
        "KEYCLOAK_AUTH_TOKEN_URL": "https://test.loginproxy.gov.bc.ca/auth/realms/bcregistry/protocol/openid-connect/token",
    },
    "prod": {
        "PAY_API_URL": "https://pay-api-prod-758264625079.northamerica-northeast1.run.app",
        "KEYCLOAK_AUTH_TOKEN_URL": "https://loginproxy.gov.bc.ca/auth/realms/bcregistry/protocol/openid-connect/token",
    },
}
ENVIRONMENT = (os.getenv("CANCEL_495_ENV") or input("Environment (dev, test or prod): ")).strip().lower()
assert ENVIRONMENT in DEFAULTS, f"environment must be dev, test or prod, not {ENVIRONMENT!r}"

# As in the STRR API: PAY_API_URL without the version, plus PAY_API_VERSION
version = os.getenv("PAY_API_VERSION") or "/api/v1"
PAY_API_URL = (os.getenv("PAY_API_URL") or DEFAULTS[ENVIRONMENT]["PAY_API_URL"]).rstrip("/")
if not PAY_API_URL.endswith(version):
    PAY_API_URL += version
TOKEN_URL = os.getenv("KEYCLOAK_AUTH_TOKEN_URL") or DEFAULTS[ENVIRONMENT]["KEYCLOAK_AUTH_TOKEN_URL"]
CLIENT_ID = os.getenv("STRR_SERVICE_ACCOUNT_CLIENT_ID") or input("STRR_SERVICE_ACCOUNT_CLIENT_ID: ").strip()
SECRET = os.getenv("STRR_SERVICE_ACCOUNT_SECRET") or getpass("STRR_SERVICE_ACCOUNT_SECRET: ").strip()

# Guard against mixing environments, e.g. Production addresses with CANCEL_495_ENV=test
pay_host, token_host = urllib.parse.urlparse(PAY_API_URL).netloc, urllib.parse.urlparse(TOKEN_URL).netloc
assert f"pay-api-{ENVIRONMENT}" in pay_host, f"pay-api host {pay_host} isn't {ENVIRONMENT}'s"
expected_token_host = urllib.parse.urlparse(DEFAULTS[ENVIRONMENT]["KEYCLOAK_AUTH_TOKEN_URL"]).netloc
assert token_host == expected_token_host, f"token host {token_host} isn't {ENVIRONMENT}'s ({expected_token_host})"

print("environment:", ENVIRONMENT.upper())
print("data folder:", DATA_DIR)
print("pay-api:", PAY_API_URL)
print("token:", TOKEN_URL)
print("service account:", "set" if CLIENT_ID else "MISSING", "/ secret:", "set" if SECRET else "MISSING")


# %% 2. Helpers and login check
# Logs in once as the service account. No invoice is read.
UNPAID = "CREATED"
# Statuses that mean the invoice can no longer be paid; anything else after a cancellation is marked "check"
CANCELLED_STATUSES = {"DELETED", "DELETE_ACCEPTED", "CANCELLED"}
FIELDS = [
    "application_id",
    "application_number",
    "invoice_id",
    "before_http",
    "before_status",
    "delete_http",
    "after_http",
    "after_status",
    "checked_at_utc",
    "outcome",
]


class Token:
    """A client-credentials token, refreshed shortly before it expires."""

    def __init__(self):
        self.value, self.expires_at = None, 0.0

    def get(self):
        if self.value is None or time.monotonic() > self.expires_at - 30:
            basic = base64.b64encode(f"{CLIENT_ID}:{SECRET}".encode()).decode()
            request = urllib.request.Request(
                TOKEN_URL,
                data=b"grant_type=client_credentials",
                method="POST",
                headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                body = json.load(response)
            self.value = body["access_token"]
            self.expires_at = time.monotonic() + int(body.get("expires_in", 300))
        return self.value


token = Token()


def call(method, url, account):
    """Send a request; return the HTTP status and the JSON body, if any. HTTP error statuses are returned, not raised."""
    request = urllib.request.Request(
        url,
        method=method,
        headers={"Authorization": f"Bearer {token.get()}", "Account-Id": account, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw, status = response.read(), response.status
    except urllib.error.HTTPError as err:
        raw, status = err.read(), err.code
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


def invoice_status(body):
    return str((body or {}).get("statusCode", "")) or "unknown"


def process(row, execute):
    """Read the invoice; if it's unpaid and execute is set, cancel it and read it again."""
    url = f"{PAY_API_URL}/payment-requests/{int(row['invoice_id'])}"
    account = str(row["payment_account"])
    result = {key: row[key] for key in ("application_id", "application_number", "invoice_id")}
    before_http, body = call("GET", url, account)
    result.update(before_http=before_http, before_status=invoice_status(body) if before_http == 200 else "")
    if before_http != 200:
        result["outcome"] = "check"
    elif result["before_status"] != UNPAID:
        result["outcome"] = "skipped (not CREATED)"
    elif not execute:
        result["outcome"] = "would cancel"
    else:
        delete_http, _ = call("DELETE", url, account)
        after_http, body = call("GET", url, account)
        after_status = invoice_status(body) if after_http == 200 else ""
        result.update(delete_http=delete_http, after_http=after_http, after_status=after_status)
        gone = after_http == 404 or after_status in CANCELLED_STATUSES
        result["outcome"] = "cancelled" if 200 <= delete_http < 300 and gone else "check"
    result["checked_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return result


def run(rows, results_csv, execute):
    """Process the rows, writing each result to a new CSV as it goes; return the outcome counts."""
    outcomes = {}
    results_csv = DATA_DIR / results_csv
    with open(results_csv, "x", newline="") as handle:  # "x": never overwrite an earlier record
        print(f"{'CANCELLING' if execute else 'dry run'}: {len(rows)} invoices -> {results_csv}", flush=True)
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for number, row in enumerate(rows, 1):
            try:
                result = process(row, execute)
            except Exception as err:
                result = {key: row[key] for key in ("application_id", "application_number", "invoice_id")}
                result.update(outcome="error", checked_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                print(f"  invoice {row['invoice_id']}: error {type(err).__name__}", flush=True)
            writer.writerow(result)
            handle.flush()
            outcomes[result["outcome"]] = outcomes.get(result["outcome"], 0) + 1
            if result["outcome"] in ("check", "error") or number % 25 == 0:
                print(f"  {number}/{len(rows)} invoice {row['invoice_id']}: {result['outcome']}", flush=True)
            time.sleep(DELAY)
    print("done:", outcomes)
    return outcomes


# Login check: fails here, before any invoice is touched, if the service account details are wrong
try:
    token.get()
    print(f"logged in at {urllib.parse.urlparse(TOKEN_URL).netloc} as the service account")
except urllib.error.HTTPError as err:
    raise RuntimeError(
        f"login failed (HTTP {err.code}): check STRR_SERVICE_ACCOUNT_CLIENT_ID and _SECRET are {ENVIRONMENT}'s"
    ) from None


# %% 3. Load the list
with open(INVOICES_CSV, newline="") as handle:
    ALL_ROWS = list(csv.DictReader(handle))
# The urgent invoices are Production's: in Dev and Test, every invoice is cancelled with the rest
urgent = set(URGENT) if ENVIRONMENT == "prod" else set()
missing_urgent = urgent - {row["invoice_id"] for row in ALL_ROWS}
assert not missing_urgent, f"urgent invoices not in the list: {missing_urgent}"
URGENT_ROWS = [row for row in ALL_ROWS if row["invoice_id"] in urgent]
REST_ROWS = [row for row in ALL_ROWS if row["invoice_id"] not in urgent]
print(f"{len(ALL_ROWS)} invoices: {len(URGENT_ROWS)} urgent, {len(REST_ROWS)} others")


# %% 4. Dry run
# Reads every invoice and cancels nothing.
dry_run = run(ALL_ROWS, "dryrun_495.csv", execute=False)


# %% 5. Cancel the two urgent invoices
CONFIRM = False
if CONFIRM:
    urgent = run(URGENT_ROWS, "cancelled_urgent_495.csv", execute=True)
else:
    print("not run: set CONFIRM = True")


# %% 6. Cancel the rest
# Only after the urgent two came back `cancelled`.
CONFIRM = False
if CONFIRM:
    rest = run(REST_ROWS, "cancelled_rest_495.csv", execute=True)
else:
    print("not run: set CONFIRM = True")


# %% 7. Summary
# Combines the cancel runs. Every renewal it lists must come out of `EARLY_RENEWALS` in the migration (PR #1979) before that's merged, unless a re-run cancels its invoice.
runs = {}  # invoice id -> its results, oldest run first
for path in sorted(glob.glob(str(DATA_DIR / "cancelled_*_495*.csv")), key=os.path.getmtime):
    with open(path, newline="") as handle:
        for row in csv.DictReader(handle):
            runs.setdefault(row["invoice_id"], []).append(row)


def final(rows):
    """An invoice's result over all runs: cancelled if any run cancelled it, else its latest result."""
    for row in rows:
        if row["outcome"] == "cancelled" or row["before_status"] in CANCELLED_STATUSES:
            return {**row, "outcome": "cancelled"}
    return rows[-1]


results = {invoice: final(rows) for invoice, rows in runs.items()}
counts = {}
for row in results.values():
    counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
print(f"{len(results)} of {len(ALL_ROWS)} invoices processed: {counts}")

not_cancelled = [row for row in results.values() if row["outcome"] != "cancelled"]
print(f"not cancelled, so take the renewal out of EARLY_RENEWALS: {len(not_cancelled)}")
for row in not_cancelled:
    before = row["before_status"] or f"HTTP {row['before_http'] or '-'}"
    after = row["after_status"] or (f"HTTP {row['after_http']}" if row["after_http"] else "")
    reason = "pay-api shows it paid or in payment" if row["outcome"].startswith("skipped") else row["outcome"]
    print(
        f"  {row['application_id']}/{row['application_number']}  invoice {row['invoice_id']}  "
        f"{before}{' -> ' + after if after else ''}  ({reason})"
    )
if not_cancelled:
    print("application ids:", ", ".join(sorted((row["application_id"] for row in not_cancelled), key=int)))
not_done = {row["invoice_id"] for row in ALL_ROWS} - set(results)
print(f"not processed yet: {len(not_done)}")
