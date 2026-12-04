# Contributing

## Run the checks

You need Docker, [uv](https://docs.astral.sh/uv/), Node.js, and a PostgreSQL the tests may empty.

```sh
uv sync --extra dev
docker run -d --name hg-test-db -e POSTGRES_USER=hg -e POSTGRES_PASSWORD=hg -e POSTGRES_DB=hg_test -p 127.0.0.1:55432:5432 postgres:18-alpine
export HG_TEST_DATABASE_URL=postgresql://hg:hg@127.0.0.1:55432/hg_test

uv run ruff check . && uv run mypy
uv run pytest tests/unit tests/shipped tests/integration      # rules, the packages that ship, and the API on a real database
tests/e2e/run.sh                                              # the image, installed, with real turns and a real browser
```

The end-to-end run builds the image from your tree, installs it as the README says, runs real turns in real
containers, walks every page of the console in a browser (it needs Playwright: `npm install playwright`, with
`NODE_PATH` naming where), updates in place, and removes what it made.

## How the code is laid out

```
src/harnessgateway/
  domain/      the platform's rules as pure code: the model line, requests and responses, sandboxes, egress, permissions
  store/       what is kept in PostgreSQL and in the blob store
  driver/      sandboxes as Docker containers, and their folders
  proxy/       the egress proxy
  runner/      what takes queued turns and runs each to its end
  api/         the public API, and the internal one the proxy calls
  edition.py   everything an extension may import
console/       the web pages, as plain JavaScript modules with no build step
packages/      the harness packages that ship
tests/         unit, shipped, integration, and e2e
```

## What we hold to

- **Small, and one job each** (KISS, DRY, SRP). A module's first lines say what it is for.
- **Tests first, at every level**: a rule as a unit test, a route on a real database, and the whole thing end to end
  and in a browser.
- **Say what must never happen, and test it.** A secret never enters a sandbox. A key never does more than its
  identity. A turn is never counted twice. Each of these is a test you can find by its name.
- **The Responses API is the only schema.** Nothing is added to it.
- **No per-agent code in the server.** An agent is a package.

Changes go to `next` by pull request. A push to `main` with a new version is a release.
