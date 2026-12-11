# The scale test

**What it is:** a fake Microsoft, a fake company of up to 25,000 people, and the real product
run against both. It answers one question — *when a big organisation's history is collected,
does anything go missing or get stored twice?* — and prints the answer in words before the
figures.

**What it is not:** a unit test. Nothing here stands in for the product. Every stage is the same
function the scheduler calls in a real deployment, and no real tenant, no real Microsoft and no
real Azure OpenAI is contacted.

The specification is `docs/scale-test.md`. The figures from each run are written down in
`docs/scale-results.md`.

## Running it

The quick version, the one CI runs on every commit — 500 people, one day, all five fault
profiles, every wait shrunk. About **3 minutes**:

```
pytest -m scale -s tests/scale
```

One profile at a time, at whatever size you like:

```
python tests/scale/run.py --profile calm --users 500 --days 1 --smoke
python tests/scale/run.py --profile crash --users 25000 --days 30        # hours
```

| Flag | What it does |
|---|---|
| `--profile` | `calm`, `graph-throttled`, `aoai-quota-exhausted`, `slow-pages`, `crash` |
| `--users` | People in the fake company. Default 25,000 |
| `--days` | Days of history to collect. Default 30 |
| `--analysis-max` | Cap on conversations analysed. Default is the product's own cap |
| `--smoke` | Shrink every wait, as CI does. Without it the Purview poll and every `Retry-After` are on a real clock |
| `--fresh` | Discard every table in the scratch database, including its migration record, then migrate from the beginning |

It exits `0` only if nothing was missed and nothing was stored twice.

### Timing the pages against a database that is already full

The harness times the pages against the data it has just collected, which is hours away if all you
wanted was a page figure. `time_pages_against.py` does that half on its own, against a database
somebody else already populated:

```
python tests/scale/time_pages_against.py postgresql+psycopg://user:password@host:5432/scale_db
```

Same apparatus as the harness — the same `time_pages`, the same frontend request batches, the same
real signed token against the real app, the same targets — with the collection taken off. It prints
the table with separate rows for Laggards and Coaching pairs, and writes the same
figures as JSON so a later run can be diffed against this one rather
than re-described, and prints beside the figures the facts they need to be quotable: how many
people, conversations and messages were really in there, which migration head it is at, which
required indexes were present, and how many rounds ran.

| Flag | What it does |
|---|---|
| `--rounds` | How many times to open each page. Default 3, as the harness uses. Under 20 rounds the p95 is the worst round, not an interpolation |
| `--window-days` | How many days of history the database holds, which decides the filtered pass's date range. Default 30 |
| `--json` | Where to write the figures. Default `page-timings.json` |

**It runs no collection and no migrations, and writes nothing to the database** — the connection is
opened with PostgreSQL's `default_transaction_read_only`, so a write raises rather than lands. That
is deliberate: the database worth measuring is the one that took hours to fill, and it is usually
somebody else's. It exits `2` without measuring if the database is SQLite (concurrent reads are off
there, so the figure would describe a code path the product does not run), if it is empty, or if it
is missing `ix_messages_typed_prompt`, `ix_messages_prompt_origin_cover` or
`ix_messages_locale_cover` — the same gate the harness refuses to collect without, called rather
than copied.

One consequence of writing nothing: `time_pages` signs its requests as a local `scale-timing`
account with the organisation view, and this script will not create one. A database that has been
through `run.py` already has it. On one filled another way, run the harness against it once with
`--no-pages`, or make the account with `scripts/local_account.py`, and then measure. The guards are
checked by `tests/test_time_pages_against.py`, which runs in the ordinary `pytest` job.

### Database setup

Use a **throwaway scratch database**, never a deployment database. The CLI and smoke suite
run the real Alembic migrations before collection, including the partial prompt indexes from
0026, 0027 and 0029 that model-table creation alone does not create. Setup queries the database
for `ix_messages_typed_prompt`, `ix_messages_prompt_origin_cover` and `ix_messages_locale_cover`
and refuses to start without them. Repeated setup on a versioned database preserves existing data
and applies newer migrations.

Old harness databases created without a migration record are refused, not assigned a guessed
version. The refusal leaves the tables intact. To keep that data, set `DATABASE_URL` to a new
empty scratch database and rerun. For SQLite, choose a filename that does not exist, for example:

```
DATABASE_URL=sqlite+aiosqlite:///./copilot_scale_new.db python tests/scale/run.py --profile calm --users 500 --days 1 --smoke
```

If you can discard the old scratch data instead, rerun with `--fresh`. A version marker with
missing indexes is refused with the same guidance. Do not use `--fresh` on data you need to keep:
every table in that database's default schema is removed.

SQLite uses the suite's existing `sqlite+aiosqlite` configuration. Historical migrations use
PostgreSQL's `now()` default; a UTC clock function is registered only on SQLite harness connections
so those defaults work without rewriting migration history or changing the production engine.
Migration 0015 renames 21 index names only on PostgreSQL, so SQLite retains their legacy task-shaped
names; tables, columns and all three required prompt indexes are correct, and this names-only difference
does not change index behaviour or page timings.

`tests/test_scale_database.py` checks real SQLite index names, columns and partial predicates,
repeated setup, fresh resets, refusal of unversioned schemas and a timestamp-default insert.
`tests/scale_database_on_postgres.py` runs the same populated setup checks as the last step in
CI's existing PostgreSQL job. No full-size page timing is established by these setup checks.

The scale tests are **excluded from the ordinary `pytest` run** (`pyproject.toml`), because they
take minutes where every other test takes seconds. `-m scale` puts them back.

## The five fault profiles, and what each one has to prove

| Profile | The fault | What it proves |
|---|---|---|
| `calm` | None | The baseline: everything is collected, and collecting the same window again stores nothing twice |
| `graph-throttled` | Half the pages of history refused once each with a `429` and a `Retry-After`, plus an opening burst | Throttling makes collection **slower**, never smaller |
| `aoai-quota-exhausted` | Azure OpenAI refuses every call | The failure lands on the conversations, as rows somebody can see and re-run — not on the collection that paid to gather them |
| `slow-pages` | A share of people answer very slowly | A few slow people hold the run up without holding anything back |
| `crash` | The backfill is stopped part-way and started again | The restart collects the rest and duplicates nothing |

Each fault is aimed at **the work, not the clock**: which pages are refused and which people are
slow is decided by a digest of who is being asked for, so the same run twice gives the same
figures. A refused page is refused **once** and served on the retry, because the client gives up
after six refusals and a page refused forever would test the retry limit rather than the recovery.
`Simulator.throttle` says what the first version of this got wrong, and why.

A profile only proves its point if the fault actually happened, so each is asserted on its own
evidence: the throttled run must have been refused at least once, the quota-exhausted run must
have had every model call refused, and the stopped run must have left work for the restart
(`ScaleResult.crash_left_work`). A crash profile whose backfill finished before the stop landed
prints **"THE STOP PROVED NOTHING"** rather than passing quietly.

## The files

| File | What it holds |
|---|---|
| `run.py` | The harness: starts the simulator, points the product at it, runs the six stages in order, counts what landed in the database, prints the report. The command line lives here too |
| `time_pages_against.py` | The page timings on their own, against a database that is already populated. Reuses `pages.py` and `run.py`'s machinery; collects nothing, migrates nothing and writes nothing |
| `pages.py` | The page timing apparatus both of the above use: drives the real app through an ASGI transport with a real signed token, replays the frontend's own request batches, and reports against the 3-second target |
| `test_smoke.py` | The CI version — every profile at 500 people, with the assertions |
| `tenant.py` | The fake company. People, departments, managers, licences, conversations and messages, all derived from a seed so the same tenant comes back every time |
| `simulator.py` | The fake Microsoft: a FastAPI app serving the Graph, Purview and Azure Cost Management endpoints the product calls, with the real ones' fussiness kept (both date bounds and `$top` on interaction history, `ConsistencyLevel` on a counted group query) |
| `faults.py` | The five profiles, and `smoke()`, which shrinks the waits and nothing else |
| `model.py` | The fake Azure OpenAI, behind the `Provider` seam the product already has |

## How it points the product at the fake Microsoft

**By configuration only.** No collection code knows it is in a test. Four settings are written
onto the live settings object for the length of the run — the Graph address, the Graph beta
address, the Azure Resource Manager address, and a static Graph token — and every one is put
back afterwards. The Graph client each stage uses is still built by
`worker.ingest.build_graph_client` from the stored configuration, exactly as in a deployment.

The static token is the one that matters: with it set, no sign-in happens at all, so the fake
tenant id and client secret in `run.py` are made-up strings rather than credentials. Four
guards make that safe:

- **The product refuses to start** with any of those four settings set, if `APP_ENV` is
  production (`shared/config.py`).
- **A redirected address with no static token refuses to run** — otherwise the product would
  ask Entra for a real tenant token and post it to whatever is on the other end
  (`worker/graph.py`).
- **A static token with the addresses still pointing at Microsoft refuses to run** — that is a
  fake bearer aimed at the real Graph.
- **A Graph client pointed away from Microsoft refuses to be built** unless its sign-in is the
  static one. The three above read the process settings; the addresses can also be handed to a
  single client directly, and that path has to refuse the same thing.

The middle two mean the two settings only work as a **pair**. Either one alone is a mistake the
product stops for rather than carries out, and the fourth guard says the same thing again for
one client rather than the whole process.

The run prints that out loud when it starts: *"Using GRAPH_STATIC_TOKEN against a simulated
Graph. No real tenant is being read and Entra is not contacted."*

## What the figures mean

The report leads with a verdict, then three groups: what was collected, what the simulated
Microsoft saw, and how long each stage took. Two lines are worth explaining:

- **"messages N of N expected"** — the expected figure is not a hard-coded number. It is the
  fake tenant asked what those people actually did in that window. Anything less than it means
  collection lost something.
- **"audit records N, enriching N conversations (N described a conversation that was never
  collected)"** — that last figure being non-zero is **normal, not a fault**. Purview's audit
  window reaches further back than the history being collected, so some records describe
  conversations from before the collected period.

Timings are printed, never asserted. A timing assertion on a shared machine fails for reasons
that have nothing to do with the product.

## The company in the fake data

**Strant Heavy Industries**, `strantheavy.example`. Every name, department and prompt is
generated from a seed. No real person, customer or tenant appears anywhere in this directory,
and the prompt text is invented.


## Daily and weekly source catch-up

The collector checks durable daily seven-day and weekly thirty-day rereads on
normal runs. The simulator exposes only the History window declared by the test
profile, so wider requested bounds do not silently expand a one-day smoke fixture.
Its Cowork audit envelopes carry explicit tenant, workload and prompt-message
references; this supports matched prompt validation for that subset, not all-app
audit completeness. `tests/test_replay_policy.py` separately injects late publication
and failure/cancellation. Synthetic delay coverage is not a Microsoft delay bound.
