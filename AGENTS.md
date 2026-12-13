# Shell Session Defaults

- Default to an interactive shell for shell work. On this Mac, use the user's default shell unless the user explicitly asks for another shell.
- For AWS EC2, ParallelCluster, and other remote Linux hosts, default to an interactive `bash` login shell as `ubuntu`. Do not use `root` unless the user explicitly grants permission for that specific work; use targeted `sudo` from `ubuntu` when escalation is required.
- For Daylily/DayOA/DAY-EC headnode workflow work, use an interactive `ubuntu` tmux/login-shell pane for controllers and workflow commands. Run setup as separate commands in that pane (`source dyoainit`, then `dy-a ...`, then `dy-r ...`) so aliases/functions are defined before use.
- SSM Run Command is for simple inspection or for writing helper scripts through the supported helpers. Do not launch workflow controllers or rely on `dy-*` aliases from non-interactive SSM scripts.

# AGENTS.md — zebra_day Project Directives

## What This Repo Is

`zebra_day` is a Python library + CLI + web GUI for managing fleets of Zebra label printers.
It speaks ZPL over TCP (port 9100), provides a FastAPI web UI, and stores shared fleet state,
templates, label profiles, observations, and print jobs in `daylily-tapdb`.

## Production Exercise Records

- Production exercises use normal deployed record types, APIs, authorization,
  persistence, lineage, and behavior.
- Use "demo" or "user testing" only in descriptions. These descriptions must
  not select a separate record type, bypass, execution path, or lifecycle.
- Let the owning deployed service persist records and allocate their real IDs.
  Do not create replacement identifiers or rewrite historical records merely
  to change terminology.

## Architecture Quick Reference

| Layer | Key Files | Notes |
|-------|-----------|-------|
| CLI | `zebra_day/cli/__init__.py` | Built on `cli-core-yo` (`create_app(spec)` + plugin `register()` pattern) |
| Core | `zebra_day/client.py`, `zebra_day/printer_protocol.py`, `zebra_day/cmd_mgr.py` | TapDB-backed domain logic, remote API client, and raw printer protocol helpers |
| Storage | `zebra_day/client.py`, `config/tapdb_templates/` | TapDB is the only supported shared datastore |
| Web | `zebra_day/web/` | FastAPI app, Jinja2 templates in `zebra_day/templates/modern/` |
| Simulator | `zebra_day/simulator.py` | Mock ZPL printer for testing (TCP 9100 + HTTP) |
| Paths | `zebra_day/paths.py` | XDG Base Directory helpers |

## CLI Rules

- The CLI uses **cli-core-yo** as its foundation. All command modules expose a `register(registry, spec)` function.
- **Global `--json/-j` flag** lives on the root callback. Do NOT add per-command `--json` flags.
- Use `output.*` primitives (`heading`, `success`, `warning`, `error`, `action`, `detail`, `bullet`, `emit_json`, `print_text`) — never raw `print()` or `console.print()` for user-facing output.
- In JSON mode, `output.error()` and other display primitives are **auto-suppressed**. Use `output.emit_json()` to emit machine-readable payloads.
- Pin cli-core-yo, typer, and rich versions per `pyproject.toml` ranges.

## Activate Contract

- `source ./activate <deploy-name>` is env setup only.
- `activate` may create the conda env if missing, activate it, and run exactly one `python -m pip install -e .` on first create.
- Do not add package installs, dependency probes, TapDB bootstrap, config copying, registry writes, loader-path hacks, or `conda install` steps to `activate`.
- If a CLI is missing after activation, fix packaging entry points or `pyproject.toml`, not `activate`.
- If deployment-scoped config is missing, fix `zday config init` or the explicit config/bootstrap path, not `activate`.
- Fallback behavior is an antipattern in this workspace. Do not add, preserve, or rely on inferred config paths, deprecated CLI aliases, alternate TLS discovery, generated substitute values, compatibility shims, or silent printer/rendering success when required state is missing. Missing config, certs, TapDB namespace, printer state, renderer dependency, or malformed input must fail hard with a clear error.

## Dependency Boundary

- `environment.yaml` is for Python bootstrap and non-Python/system packages only.
- Do not add Python libraries to `environment.yaml`, including `pip:` blocks or editable/dev dependency installs.
- All Python libraries belong in `pyproject.toml` under `project.dependencies`.
- Do not add or rely on extras groups for this repo.
- Do not add any secondary install set such as `.[dev]`, `.[test]`, or `requirements-dev.txt`.
- If a test or runtime import is missing, fix `pyproject.toml` or the explicit setup command, not `environment.yaml` or `activate`.

## PATH / CLI Availability

- Console scripts declared in `[project.scripts]` must be available from the active conda env after activation.
- If a script is missing from `PATH`, treat that as a packaging/editable-install bug.
- Do not repair `PATH` by adding shell aliases or repo-local wrapper hacks in `activate`.

## Testing

- **Framework**: `pytest` + `pytest-cov`
- **Coverage focus**: TapDB-backed runtime paths, auth flows, CLI surface, and Playwright E2E auth coverage
- **Run all**: `pytest tests/ -v --tb=short`
- **Run one file**: `pytest tests/test_cli.py -v`
- **Linting**: `ruff check zebra_day tests && ruff format --check zebra_day tests`
- **Type checking**: `mypy zebra_day --ignore-missing-imports`

## Quality Gates (must pass before merge)

```bash
ruff check zebra_day tests
ruff format --check zebra_day tests
mypy zebra_day --ignore-missing-imports
pytest tests/ -v --tb=short
```

## Config Format

- Deployment runtime config is **YAML** and deployment-scoped by filename.
- Shared fleet state is stored in TapDB only.
- JSON is the preferred interchange format for APIs and TapDB seed assets.

## Network Scanner

- Discovery starts with `~HI` on TCP 9100. If identification fails and the caller supplied `scan_http_port`, the scanner tries HTTP on that port.
- The saved discovery source is `zpl` or `http(<port>)`. New candidates are persisted as draft records in the selected lab.

## Web UI

- FastAPI + Jinja2 templates in `zebra_day/templates/modern/`.
- API routes: `zebra_day/web/routers/api.py` (JSON), `zebra_day/web/routers/ui.py` (HTML).
- Local `zday gui start` requests HTTPS by default and requires resolvable certificates. The hosted container listens on HTTP behind Dayhoff HTTPS ingress. Its standard internal port is **8118**.
- Follow the API documentation exposure rules from global `~/.augment/rules/01_http_https_api_rules.md`.

## Versioning

- `setuptools_scm` — no hardcoded version. Tags are `X.Y.Z` (no `v` prefix).
- `_version.py` is generated — do not edit or commit it.
- Commit first, then tag the exact clean release commit.
- Use annotated tags for release provenance: `git tag -a 2.0.19 -m "Release 2.0.19"`.
- Lightweight tags are acceptable only for scratch/internal marks, not package releases.
- Do not move or overwrite pushed version tags. If a pushed tag is wrong, cut the next patch version.
- If signing is configured and expected, use signed annotated tags: `git tag -s 2.0.19 -m "Release 2.0.19"`.
- Verify tag type with `git cat-file -t 2.0.18`; `tag` means annotated and `commit` means lightweight.

## Runtime configuration

| Setting | Purpose |
| --- | --- |
| `ZEBRA_DAY_DEPLOYMENT_CODE` | Selects the deployment. The managed container receives it from Dayhoff. |
| `ZEBRA_DAY_CONFIG_PATH` | Absolute service YAML path required by the container entry point. |
| `ZEBRA_DAY_AUTH_MODE` | The hosted Dayhoff service uses `external_broker`. The standalone GUI uses its configured mode unless explicitly overridden. |
| `tapdb.client_id`, `tapdb.database_name` | Client and database namespace in service YAML. |
| `tapdb.config_path`, `tapdb.domain_registry_path`, `tapdb.prefix_ownership_registry_path` | Explicit TapDB connection configuration and registry paths. |
| `INTERNAL_API_KEY` | Internal machine credential where configured. Integration-specific credentials have their own route scopes. |
| `AWS_PROFILE` | Used for Cognito administration. Never pass `"default"` explicitly. |

The [operations guide](zebra_day/docs/hosted_operations.md) describes the deployment and the [API guide](zebra_day/docs/programatic_guide.md) defines print receipts.

## Do NOT

- Add per-command `--json` flags (use the global one).
- Use `datetime.UTC` (use `datetime.timezone.utc` for mypy compat).
- Use `console.print()` for user-facing output (use `output.*` primitives).
- Store real patient data or PHI in tests or examples.
- Edit `_version.py` manually.
- Move Python dependency management or config bootstrap logic back into `activate`.

## Dayhoff Service Exposure Security

- Zebra Day is an LSMC-internal only Dayhoff service. Do not configure it as an approved-network customer/collaborator service.
- Do not add globally public Zebra Day ingress, wildcard/fallback vhosts, old callback aliases, inferred return URLs, or service-side host discovery.
- Zebra Day should consume explicit broker/service claims and explicit Dayhoff-generated service config. Do not infer customer network access locally.
- `kahlo`, `bloom`, and `zebra_day` are LSMC-internal only; `login`, `atlas`, `dewey`, and `ursa` are approved-network customer/collaborator services.
- Service-host certs use DNS-01 renewal; do not depend on HTTP-01 public reachability for Zebra Day service hosts.
- Future dev, test, and stage deployments must use their own approved-source lists, credentials, certificates, fleet state, and tenant data, separate from production.
# DEPLOYED SERVICE GUI AUTH EVIDENCE

- For deployed service acceptance, API health checks and HTTP `302` redirects are not sufficient. Also use Playwright or the bundled Playwright CLI workflow to open each deployed GUI login page, snapshot the page, click through to the Google OAuth option, and capture screenshots.
- Store screenshots and records under `output/playwright/` or the deployment ledger evidence directory. Record service name, deploy name, URL, timestamp, screenshot paths, and status as `confirmed_success` or `confirmed_fail`.
- If the Google OAuth click reaches an expected external blocker, such as `redirect_uri_mismatch`, record the exact callback URI and mark the row blocked instead of treating the service as healthy.
- Debug and fix failures that are in repository/deployment scope. If the failure requires external configuration or human credentials, annotate the reason precisely. Do not enter real user credentials unless the user explicitly authorizes that in the current turn.
