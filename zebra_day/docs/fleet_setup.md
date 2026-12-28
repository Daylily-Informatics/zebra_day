# Provision Zebra Day fleet management

Keep the prior application and its configuration together until the deployment owner has supplied the live fleet grants and template pack. Simulation is optional. No simulator or periodic task starts with the web app.

```mermaid
flowchart LR
    Browser -->|Authenticated| Zebra[Zebra Day]
    Zebra -->|Explicit live targets| Physical[Site printers]
    Zebra --> Registry[(Fleet TapDB)]
    Zebra -->|Private Unix socket| Worker[Simulator worker]
    Worker -->|Private loopback| Virtual[Virtual printers]
    Worker --> Sessions[Session memory]
    Collector[Optional collector] --> Physical
    Collector --> Registry
    Kahlo -->|Scoped health| Zebra
```

## Provision the registry and scope

Follow [TapDB ownership and upgrade](upgrade_11.md#tapdb-ownership-and-upgrade) first. Use the installed `zday tapdb prepare-templates` operation for the live fleet database with its approved configuration and attribution. The package's fleet records require the matching TapDB template pack. Keep the existing domain, tenant controls and issuance registry. No application startup action creates, resets or deletes databases.

Add a `fleet` section to the service YAML used by the web service, CLI and collector. The following is illustrative. Use actual organization and site identifiers, authorized addresses and stable identity claims supplied by the deployment owner.

```yaml
fleet:
  labs:
    EXAMPLE:
      organization: ExampleOrg
      site: ExampleSite
      library: versioned
      discovery: []
      http_port: null
      grants:
        "https://login.example.org|operator-subject": [view, print]
        "https://login.example.org|manager-subject": [view, print, design, share, activate, manage, simulate, migrate]
        "zebra-day|fleet_observer": [observe]
        "example-issuer|collection-principal": [collect]
  rates:
    ExampleSite:
      updates: 6
      period_seconds: 60
      manual_stale_seconds: 900
      stale_seconds: null
  simulator_socket: /run/zebra-simulation/control.sock
```

A lab may also define `role_grants` keyed by authentication issuer and verified human role. For example, add the following inside the lab mapping. Named grants and role grants combine within that lab. Service tokens and CLI attribution files cannot supply browser roles. Grant CLI identities separately.

```yaml
role_grants:
  "https://login.example.org/auth/login":
    OPERATOR: [view, print]
    ADMIN: [view, print, manage, design, share, activate, migrate, simulate]
```

Use the exact attribution issuer and subject separated by a vertical bar. For broker login the issuer is the configured broker login URL. The service token, Bloom and Atlas subjects are `service_token`, `bloom` and `atlas_labels` under the `zebra-day` issuer. Map each required integration explicitly to its own labs. An issuer with the same subject as a different issuer has no implicit grant. Existing route-level token restrictions and operator roles still apply.

| Grant | Scope |
| --- | --- |
| view, print | View the selected lab, or print using an active destination. Provide both for printing. |
| design, share, activate | Create versions, manage design sharing from the owning lab, or switch the selected lab's version. Grant independently. |
| manage | Bind the configured lab, manage its printers, share access and set intervals. Site limits require management rights in every lab at that site. |
| simulate | Operate isolated sessions. A manager with simulation permission can stop abandoned sessions in the same lab. |
| raw | Send one-off ZPL or a private ad hoc raster in addition to print permission. |
| migrate | Copy an existing named template with explicit dimensions and density. Requires design access. |
| observe, collect | Read stored fleet observations through scoped health, or run the foreground collector for approved home labs. |

Use distinct lab and site codes within the registry. Never assign a site to two organizations. Organization membership does not grant lab access. Missing grants block access. An empty list of discovery targets disables live discovery for that lab. Each configured target must be an explicit IPv4 address. The optional HTTP port only adds observations for review.

**Bind existing labs** using `POST /api/v1/fleet/{lab}/bind` as a manager. This creates missing lab records, binds ownership through typed lineage and retains printer IDs. A live scan also binds the selected existing lab. Configure the actual printer addresses and access before allowing live discovery.

## Manage several networks in one lab

The deployment owner lists every target in `discovery`. Optional `discovery_groups` give managers named subsets. Use IPv4 networks or individual IPv4 addresses. Each group must match at least one approved address. Adding a subnet selector never adds targets or changes routing.

For example, the following lab fields describe three documentation addresses. The bench and floor groups overlap.

```yaml
discovery: [192.0.2.12, 192.0.2.18, 198.51.100.25]
discovery_groups:
  Floor: [192.0.2.0/24]
  Bench: [192.0.2.18, 198.51.100.25]
```

In **Discovery** select either group or both. The CLI accepts repeated `--group` options. Selecting both in this example scans three addresses. Review totals by group separately from the unique reply count. Every reply is reconciled once against the same organization and home lab.

```bash
zday --attribution "$ACTOR_FILE" printer scan --lab "$LAB_CODE" --group Floor --group Bench
```

## Move existing designs

The original mutable catalogue is a single organizational resource. Only one organization can use `library: existing`. An edit to that catalogue requires activation access to all its consuming labs. Use the following sequence for each lab.

1. Open **Labels → Import existing template** to see each printer default, profile and activation state. An empty default has no implied size or design. The CLI inventory is `zday template migration --lab LAB`. Use JSON output for revision numbers and asset names.
2. Select the original template and review the names and affected printers. Enter artwork dimensions and printhead density. Supply the matching PNG for each simple `^XG` graphic reference. The copy contains the resulting inline bitmap. Resolve downloaded fonts, stored formats and other external dependencies with the owner first.
3. Save the inactive copy. The original source and its profile mappings remain in place. The private edition records the imported revisions. Lab-specific bindings preserve the original profile and template names even when the private design has a different name.
4. Preview with representative fields, activate the desired version in each lab and review the default and profile list. Resolve ambiguous names, missing graphics and unknown sizes before switching. Select `library: versioned` in the managed configuration and apply it to that lab. Later edits to the original catalogue cannot redirect versioned jobs.

The CLI command `zday template import-existing --lab LAB --file FILE` takes the same JSON as `POST /api/v1/fleet/{lab}/migrate`. Supply `name`, `revision`, `profiles` and the source's graphic names from `GET /api/v1/fleet/{lab}/migration`, a private `destination`, `width` and `height` in millimeters, and `density` in dots/mm. The `graphics` object maps graphic names to base64 PNG data. Pass the latest private edition ID as `previous` when adding a version.

A new public contribution uses the reviewed export's `art` object, a maintainer-selected catalogue key, an explicit revision and license in the checked-in public collection. Increment the revision when changing it. Public edits never mutate private copies.

## Isolated simulation

The web service authenticates the operator, checks the lab’s `simulate` grant and forwards the authorized action over a private Unix socket. The worker keeps each session in memory. It uses no TapDB database, issuance profile, registry files, deployment YAML or credentials. The web service retains its own configuration and resolves any authorized private label before sending the rendered example to the worker.

1. Set `fleet.simulator_socket` in the web service YAML. Share only its private socket directory with the worker. Restrict access to the trusted web service and worker. Both must have access as the socket owner because the socket mode is `0600`.
2. Run one worker per socket in a separate Linux network namespace with loopback only. Virtual devices listen on private loopback addresses for ZPL on port 9100 and HTTP on port 18080. Leave both ports unpublished.
3. Start the foreground worker using the socket configured above.

```bash
python -m zebra_day.simulation --socket /run/zebra-simulation/control.sock
```

The same account and lab can [reopen the running session](zebra_day_ui_guide.md#explore-without-office-printers) across page reloads. The worker assigns the addresses. Session handles and virtual P2 markers have no meaning in the live fleet. Stopping a session closes its listeners and discards all drafts, readings, settings snapshots and captures. Restarting the worker ends every session. No EUIDs or restorable backups are created. Keep any former simulation database under its existing retention policy. The worker never opens or migrates it.

## Monitoring and Kahlo

The website reads stored observations. Use **Fleet → Details → Monitoring interval** to set a periodic interval or leave it blank for manual updates. Site settings govern both manual and scheduled refreshes. With no freshness override, scheduled readings become stale after two missed periods. Manual readings without a maximum age display their timestamp without promising readiness.

The collector is a separately operated foreground process. With an authorized CLI attribution file, `zday printer collect` makes one pass. The optional `--wake-seconds` argument repeats that pass at the configured cadence. For one machine-readable pass use the root option `--json`. For a recurring stream use `--jsonl`, which writes one JSON object per pass. The cadence determines the time resolution of scheduled readings and queued work. Rate-limited requests remain visible while waiting. A stopped collector cannot serve queued work. An operator can request another reading once eligible. Ordinary printing keeps its own pre-dispatch observations.

Use an independent random bearer token for Kahlo. Supply its SHA-256 hex digest as `ZEBRA_FLEET_OBSERVER_SHA256` to Zebra Day and the token through Kahlo's approved observability credential. Grant `observe` only to the intended lab scopes. The v1 printer collection is under `checks.printer_fleet` on authenticated health. Public probes contain no fleet records. Configure Kahlo's viewer grants independently. No dashboard view initiates printer reads or external notifications.

## Documentation in Kahlo

Kahlo reads the packaged [label preview guide](label_preview.md),
[print receipt guide](print_receipts.md) and Zebra Day glossary from the
authenticated `GET /obs_documentation` endpoint. The provider publishes
only the entries listed in `zebra_day.documentation`. No printer records,
addresses, job data, label contents or deployment settings are included.

Authenticated deployments advertise this endpoint in `GET /obs_services`
with `kind` set to `documentation`, `auth` set to `bearer_token`
and contract `dayhoff.documentation.v1`. Use the existing fleet observer
credential for Kahlo. The service identifier is `zebra-day`. The version
comes from the installed package. Each document has an ID, title, summary
and Markdown body. Each glossary entry has an ID, term and definition.

The endpoint is absent when authentication is disabled. Zebra Day does
not contact Kahlo to serve this content. Adding a packaged guide to the
publication list makes it available to every authorized observer.

## Rollback

Keep the former tag, deployment YAML and original named templates available. Pause the optional collector and close simulator sessions before withdrawing the new application. Route back to the former tagged image and corresponding settings if required. Retain TapDB history and never replay pending or uncertain print or configuration requests during a rollback.
