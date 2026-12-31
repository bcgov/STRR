[![License](https://img.shields.io/badge/License-BSD%203%20Clause-blue.svg)](../LICENSE)
[![Lifecycle:Experimental](https://img.shields.io/badge/Lifecycle-Experimental-339999)](<Redirect-URL>)


# Application Name
Short-Term Rental Registry (STRR)

# INTIAL SETUP
- global install python 3.12
- global install poetry using `pip3.12 install poetry`
- create `strr` postgres db
- run:
```
python -m venv .venv
source .venv/bin/activate
poetry config virtualenvs.in-project true
poetry install
pip3.12 install psycopg2-binary
```
- use `make` to build docker images

## Technology Stack Used
* Python, Flask
* Postgres -  SQLAlchemy, psycopg2-binary & alembic

# setup
Fork the repo and submitted a PR with accompanning tests.
```bash
gh repo fork bcgov/business-transparency-registry
```

Set to use the local repo for the virtual environment
```bash
poetry config virtualenvs.in-project true
```
Install the dependencies
```bash
poetry install
```

Configure the .env

### manage the DB
```bash
poetry shell
```

```bash
flask db upgrade
```

```bash
flask db migrate
```

## checking
You can pre-run the git hooks at the cmooand line
```bash
pre-commit run --all-files
```

## Shared database connections for jobs and queues

Jobs and database queue services use `strr_api.common.cloud_sql` through their existing
GitHub `strr-api` dependency on `main`. Refresh consumer lockfiles to pick up API
changes. Application-only Docker builds continue to work without an additional
package or build-context staging step.
The API's own connection configuration is unchanged.

`sqlalchemy_settings_from_env()` requires IAM when `CLOUD_RUN_JOB`, `K_SERVICE`, or
`CLOUDSQL_INSTANCE_CONNECTION_NAME` is set. It requires the instance connection name,
`DATABASE_NAME`, and `DATABASE_USERNAME`; missing settings raise an error. Local
`testing=True` uses `DATABASE_TEST_*` settings and preserves the consumer's test driver.
Cloud Run always takes the IAM path, including when a test configuration is selected.

The helper retains its Apache 2.0 license; see `LICENSE-APACHE` and its source header.

## Backend feature flags

Define flag keys in `strr_api/services/flags.py` and add their default values to
`tests/python-test-utils/src/strr_test_utils/flags.json` at the repository root.
Pass only the keys the service uses to `flags.init_app(app, (RENEWAL_GRACE_PERIOD,))`.
Inside the Flask app context, use `flags.is_on(RENEWAL_GRACE_PERIOD)` for a boolean
or `flags.value(key, user=user, account_id=account_id)` for a variation.
Missing keys and interrupted streams leave features off. Pass `td=ld` in tests
to use the shared offline fixture.

Skip initialization during migrations. With Gunicorn `--preload`, call the
initialized client's `postfork()` and register its listeners in each worker.
Call `flags.close(app)` when the worker or job exits, never after each request.

## How to Contribute

If you would like to contribute, please see our [CONTRIBUTING](./CONTRIBUTING.md) guidelines.

Please note that this project is released with a [Contributor Code of Conduct](./CODE_OF_CONDUCT.md).
By participating in this project you agree to abide by its terms.

## License
Copyright © 2023 Province of British Columbia

Licensed under the BSD 3 Clause License, (the "License");
you may not use this file except in compliance with the License.
The template for the license can be found here
   https://opensource.org/license/bsd-3-clause/

Redistribution and use in source and binary forms,
with or without modification, are permitted provided that the
following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS “AS IS”
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.
