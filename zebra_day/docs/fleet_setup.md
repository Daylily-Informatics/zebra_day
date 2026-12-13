# Provision Zebra Day fleet management

This release changes access and storage. Keep the prior application and its configuration together until the deployment owner has supplied the new grants, template pack and isolated worker. No simulator or periodic task starts with the web app.

```mermaid
flowchart LR
    Browser -->|Authenticated| Zebra[Zebra Day]
    Zebra -->|Explicit live targets| Physical[Site printers]
    Zebra --> Registry[(Fleet TapDB)]
    Zebra -->|Private Unix socket| Worker[Simulator worker]
    Worker -->|Private loopback| Virtual[Virtual printers]
    Worker --> Separate[(Simulation TapDB)]
    Collector[Optional collector] --> Physical
    Collector --> Registry
    Kahlo -->|Scoped health| Zebra
```

## Provision the registry and scope

Use the release checkout's existing `zday tapdb prepare-templates` operation for each dedicated database with its own approved configuration and attribution. The package's fleet records require the matching TapDB template pack. Keep the existing domain, tenant controls and issuance registry. Load the same pack in the simulation deployment. No application startup action creates, resets or deletes databases.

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

## Move existing designs

The original mutable catalogue is a single organizational resource. Only one organization can use `library: existing`. An edit to that catalogue requires activation access to all its consuming labs. Choose **Labels → Import existing template**, supply the dimensions and native head density, and save the private copy. Resolve external printer assets and ambiguous names with the owner before activation. Select explicit mappings for printer defaults and label profiles. Activate the required versions independently in each lab, then set `library: versioned` for that lab. The managed runtime must be reconfigured to apply YAML changes.

A new public contribution uses the reviewed export's `art` object, a maintainer-selected catalogue key, an explicit revision and license in the checked-in public collection. Increment the revision when changing it. Public edits never mutate private copies.

## Isolated simulation

Use a dedicated nonproduction deployment and OS process. Its service YAML must omit the live `fleet` section. The worker requires its own physical database name and database user. Set its own absolute `ZEBRA_DAY_CONFIG_PATH` in its environment. Give the application no simulator DB password and the worker no production credentials. Provision a Linux network namespace with loopback and access only to the simulation database. Do not publish printer ports. Virtual ZPL and HTTP listeners bind to distinct loopback addresses on ports 9100 and 18080.

Create a private socket directory accessible only to the application and worker. Mount only that directory between them. In the worker environment the foreground entry point is

```bash
python -m zebra_day.simulation --deployment simulation --socket /run/zebra-simulation/control.sock
```

Use one worker per socket. Session ownership survives web requests and page reloads. Exiting the worker closes sockets. A restarted worker requires a new session. Operators cannot choose arbitrary IPs in the simulation panel. Restrict the Unix socket directory to trusted processes because the worker accepts the web service's attribution there.

## Monitoring and Kahlo

The website reads stored observations. Use **Fleet → Details → Monitoring interval** to set a periodic interval or leave it blank for manual updates. Site settings govern both manual and scheduled refreshes. With no freshness override, scheduled readings become stale after two missed periods. Manual readings without a maximum age display their timestamp without promising readiness.

The collector is a separately operated foreground process. With an authorized CLI attribution file, `zday printer collect` makes one pass. The optional `--wake-seconds` argument repeats that pass at the configured cadence. The cadence determines the time resolution of scheduled readings and queued work. Rate-limited requests remain visible while waiting. A stopped collector cannot serve queued work. An operator can request another reading once eligible. Ordinary printing keeps its own pre-dispatch observations.

Use an independent random bearer token for Kahlo. Supply its SHA-256 hex digest as `ZEBRA_FLEET_OBSERVER_SHA256` to Zebra Day and the token through Kahlo's approved observability credential. Grant `observe` only to the intended lab scopes. The v1 printer collection is under `checks.printer_fleet` on authenticated health. Public probes contain no fleet records. Configure Kahlo's viewer grants independently. No dashboard view initiates printer reads or external notifications.

## Rollback

Keep the former tag, deployment YAML and original named templates available. Pause the optional collector and close simulator sessions before withdrawing the new application. Route back to the former tagged image and corresponding settings if required. Retain TapDB history and never replay pending or uncertain print or configuration requests during a rollback.
