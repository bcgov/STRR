# Cancelling the early renewals' invoices (REGBACKLOG-495)

[cancel_invoices_495.ipynb](cancel_invoices_495.ipynb) cancels the unpaid invoices of the 169 early renewals in the pay system. It calls `DELETE /api/v1/payment-requests/{invoice_id}` for each invoice, logged in as the STRR service account.

Run it before the migration in [PR #1979](https://github.com/bcgov/STRR/pull/1979) deletes the renewals. If a renewal were deleted while its invoice could still be paid, a host could pay with no renewal to attach the payment to.

## What it does

For each invoice, the notebook:

1. reads the invoice from pay-api, and skips it unless its status is `CREATED` (unpaid);
2. cancels it;
3. reads it again, to confirm it's cancelled.

Each run writes a results CSV with one row per invoice: its status before and after, the HTTP codes and the time. Those files are the record of the cancellations that REGBACKLOG-495 asks for.

Safeguards:

- An invoice is only cancelled if pay-api still shows it as unpaid, so running a cancel cell again skips the ones already cancelled.
- The cancel cells do nothing until `CONFIRM = True` is set in them.
- A results file is never overwritten.
- Every CSV lives in a data folder outside the repo, because they hold payment accounts. The notebook refuses a folder inside a git repository.
- It checks the login before touching any invoice, and refuses addresses from the wrong environment, for example Production's pay-api with `CANCEL_495_ENV=test`.
- Outputs show only counts, ids and statuses: no response bodies or tokens.

## One-time setup

### 1. VS Code extensions

Install these in VS Code. When working in WSL, install them in WSL, not on Windows: the Extensions view shows an *Install in WSL* button.

- **Python** (`ms-python.python`)
- **Jupyter** (`ms-toolsai.jupyter`), which adds Jupyter Keymap and Jupyter Notebook Renderers with it

To use Jupyter in a browser instead of VS Code, skip this step and see [In Jupyter in a browser](#in-jupyter-in-a-browser).

### 2. A Python environment for notebooks

The notebook uses only the Python standard library, but VS Code needs `ipykernel` to run it. Create an environment outside the repo:

```bash
python3 -m venv ~/.venvs/notebooks
~/.venvs/notebooks/bin/pip install ipykernel
```

### 3. The data folder and the input list

Create a folder outside the repo that only you can read, one per environment, and put `invoices_to_cancel_495.csv` in it:

```bash
mkdir -m 700 -p ~/regbacklog-495-data-prod
```

The CSV has the columns `application_id`, `application_number`, `invoice_id` and `payment_account`, one row per renewal listed in the migration. pay-api needs each invoice's payment account in the `Account-Id` header. To make it, run this read-only query against Production from `psql` started in the data folder, with the ids from `EARLY_RENEWALS` in the migration in [PR #1979](https://github.com/bcgov/STRR/pull/1979), `20261207_1200_delete_early_payment_due_renewals.py`:

```sql
\copy (SELECT id AS application_id, application_number, invoice_id, payment_account FROM application WHERE id IN (<ids>) ORDER BY invoice_id) TO 'invoices_to_cancel_495.csv' WITH CSV HEADER
```

Keep the folder as the data-handling rules require.

## Settings

The notebook reads these environment variables, using the STRR API's names where there is one. In the first cell it asks for any that aren't set, and asks for the secret without showing it.

| Variable | What it is |
| --- | --- |
| `CANCEL_495_ENV` | `test` or `prod` |
| `CANCEL_495_DATA_DIR` | the data folder, e.g. `~/regbacklog-495-data-prod` |
| `STRR_SERVICE_ACCOUNT_CLIENT_ID` | the STRR service account |
| `STRR_SERVICE_ACCOUNT_SECRET` | its secret |
| `PAY_API_URL`, `PAY_API_VERSION` | optional: pay-api's address |
| `KEYCLOAK_AUTH_TOKEN_URL` | optional: the login (token) address |

Without the last three, the notebook uses these addresses, taken from strr-api's Cloud Run settings on 2026-12-08:

| | Test | Production |
| --- | --- | --- |
| pay-api | `https://pay-api-test-129641755850.northamerica-northeast1.run.app/api/v1` | `https://pay-api-prod-758264625079.northamerica-northeast1.run.app/api/v1` |
| token | `https://test.loginproxy.gov.bc.ca/auth/realms/bcregistry/protocol/openid-connect/token` | `https://loginproxy.gov.bc.ca/auth/realms/bcregistry/protocol/openid-connect/token` |

### The client id and secret

They're plain environment variables on the strr-api Cloud Run service, in region `northamerica-northeast1`. Test and Production have different ones.

| Environment | Service | Project |
| --- | --- | --- |
| Test | `strr-api-test` | `bcrbk9-test` |
| Production | `strr-api-prod` | `bcrbk9-prod` |

The commands below read them with `gcloud`, which must be logged in (`gcloud auth login`) with permission to view the service. You can also copy them from the Google Cloud console: Cloud Run → the service → *Revisions* → the revision serving traffic → *Variables & Secrets*.

The secret is a live credential. Don't type or paste it into a cell, chat, ticket or any file in the repo.

## Running it

A notebook's kernel gets the environment its editor was started with. VS Code is usually already running, so variables you export won't reach the notebook: let it ask for them instead. Jupyter started from a terminal does get them.

### In VS Code

1. Open [cancel_invoices_495.ipynb](cancel_invoices_495.ipynb).
2. Click **Select Kernel** at the top right, then **Python Environments**, then `~/.venvs/notebooks/bin/python`. If it isn't listed, choose **Enter interpreter path** and type `~/.venvs/notebooks/bin/python`.
3. Run the first cell with **Shift+Enter**. VS Code asks for each setting in a box at the top of the window: the environment, the data folder, then the client id and secret. To paste the client id and secret without displaying them, copy each one to the Windows clipboard from a WSL terminal:

   ```bash
   gcloud run services describe strr-api-prod --project bcrbk9-prod --region northamerica-northeast1 --format=json \
     | python3 -I -c 'import json, sys; print(next(e["value"] for e in json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0]["env"] if e["name"] == sys.argv[1]), end="")' STRR_SERVICE_ACCOUNT_CLIENT_ID \
     | clip.exe
   ```

   Then run it again with `STRR_SERVICE_ACCOUNT_SECRET` in place of `STRR_SERVICE_ACCOUNT_CLIENT_ID` when the notebook asks for the secret. For Test, use `strr-api-test` and `bcrbk9-test`.
4. Carry on with [the steps](#the-steps).

The secret lives only in the kernel's memory: restarting the kernel or closing the notebook means entering it again.

### In Jupyter in a browser

1. Install Jupyter in the notebook environment (once): `~/.venvs/notebooks/bin/pip install notebook`.
2. In a terminal, set every variable straight from the Cloud Run service, with nothing printed. For Test, use `strr-api-test`, `bcrbk9-test` and `CANCEL_495_ENV=test`.

   ```bash
   eval "$(gcloud run services describe strr-api-prod --project bcrbk9-prod --region northamerica-northeast1 --format=json \
     | python3 -I -c 'import json, shlex, sys; env = {e["name"]: e.get("value", "") for e in json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0]["env"]}; print("\n".join(f"export {n}={shlex.quote(env[n])}" for n in ("STRR_SERVICE_ACCOUNT_CLIENT_ID", "STRR_SERVICE_ACCOUNT_SECRET", "PAY_API_URL", "PAY_API_VERSION", "KEYCLOAK_AUTH_TOKEN_URL")))')"
   export CANCEL_495_ENV=prod CANCEL_495_DATA_DIR=~/regbacklog-495-data-prod
   ```

   Check it worked without showing the secret: `echo ${STRR_SERVICE_ACCOUNT_SECRET:+secret set}`.
3. From the same terminal, start Jupyter: `~/.venvs/notebooks/bin/jupyter notebook strr-api/support/notebooks/cancel_invoices_495.ipynb`.
4. Carry on with [the steps](#the-steps), running each cell with **Shift+Enter**.

### The steps

Run the cells one at a time, top to bottom.

1. **Settings.** Check what it prints: the environment (`PROD`), the data folder, both addresses, and `service account: set / secret: set`.
2. **Helpers and login check.** Expect `logged in at loginproxy.gov.bc.ca as the service account`. A wrong client id or secret stops here with `login failed (HTTP 401)`.
3. **Load the list.** Expect `169 invoices: 2 urgent, 167 others`.
4. **Dry run.** Expect `would cancel` for all 169.
   - `unknown` statuses mean pay-api names the status field differently: stop, and fix `invoice_status` in the helpers.
   - `check` means an invoice couldn't be read (for example, a 401 or 403 for the service account, or a 404): sort that out first.
5. **Cancel the two urgent invoices**, 11411878 and 10081420, whose renewal windows open on 2026-12-13 and 2026-12-14. Set `CONFIRM = True` in the cell, then run it. Expect `cancelled: 2`. This is the first real check that the service account may cancel invoices.
6. **Cancel the rest**, once the urgent two came back `cancelled`. Set `CONFIRM = True` and run it.
7. **Summary.** See [Reading the summary](#reading-the-summary).

To try it in Test first, against a test invoice: use Test's client id and secret, set the environment to `test`, and use a separate data folder (say, `~/regbacklog-495-data-test`) whose `invoices_to_cancel_495.csv` lists the test invoice.

### Running a step again

To run a cancel cell again, for example after fixing a problem, change the results file name in the cell (say, `cancelled_rest_495_retry.csv`). The summary combines all the runs: an invoice counts as cancelled if any run cancelled it, and otherwise by its latest result.

## Reading the summary

| Outcome | Meaning |
| --- | --- |
| `cancelled` | pay-api accepted the cancellation, and the invoice now reads `DELETED`, `DELETE_ACCEPTED` or `CANCELLED`, or is gone (404). |
| `skipped (not CREATED)` | pay-api no longer shows the invoice as unpaid, so it wasn't touched. |
| `check` | Something unexpected: the invoice couldn't be read, or the cancellation was refused or didn't take. |
| `error` | The call failed, for example on a network error. |

The summary lists every renewal whose invoice wasn't cancelled, then their application ids. Before [PR #1979](https://github.com/bcgov/STRR/pull/1979) is merged, take each of them out of `EARLY_RENEWALS` in the migration, and list them on REGBACKLOG-495 for follow-up:

- **`check` or `error`:** the invoice may still be payable. Running the cancel step again may fix it; otherwise take the renewal out.
- **`skipped (not CREATED)`:** pay-api shows the invoice paid or being paid. Take the renewal out whatever STRR shows: STRR can still record it as unpaid while the payment update is on its way, and the migration would then delete a paid renewal.

"Not processed yet" should be 0.

Don't change `EXPORTED_AT` in the migration or export again: the export already covers the renewals that stay.

## Afterwards

- Clear the clipboard, for example by copying something else.
- Before committing any change to the notebook, clear its outputs (**Clear All Outputs** in the notebook toolbar).
