# Running Zebra Day

A hosted print has three dependencies. The caller reaches Zebra Day over HTTPS, Zebra Day reads and writes its fleet and jobs in TapDB, and the process sending ZPL has a network route to the printer. Each dependency answers a different operational question.

```mermaid
flowchart LR
    O["Operator browser"] -->|HTTPS| G["Dayhoff HTTPS ingress"]
    A["Authorized API client"] -->|HTTPS| G
    O <-->|Sign-in| B["Dayhoff login broker"]
    G --> Z["Zebra Day · FastAPI"]
    Z -->|Exchange login handoff| B
    Z <-->|Fleet, templates, observations, jobs| D[("TapDB")]
    Z -->|ZPL over private TCP 9100| P["Lab printer"]
    P -->|Reply to device status query| Z
```

## Hosted configuration

Set `ZEBRA_DAY_PUBLIC_BASE_URL` to the service origin reachable from the operator’s device, including the scheme and any required port. Dayhoff supplies this setting for managed deployments. Exported recovery cards use it for both the QR code and the clickable link. If it is absent or invalid, the card download returns HTTP 503 and identifies the setting to correct.

Dayhoff runs the `zebra-day` Compose service from an image pinned by digest. Its entry point starts the GUI and the versioned API in the same FastAPI process. Dayhoff terminates HTTPS upstream. The container listens for HTTP on its configured `HOST` and `PORT`. The DAY installation uses port 8118. The managed deployment uses `external_broker` for browser sessions and supplies credentials with defined scopes for machine callers.

The container receives the deployment code, an absolute `ZEBRA_DAY_CONFIG_PATH`, and the authentication mode from Dayhoff. The service YAML identifies the TapDB configuration, namespace and registries. Lab codes, printer EUIDs and metadata, label profiles, shared ZPL templates, observations, drift records and print jobs live in TapDB. The filesystem holds deployment configuration, logs, and generated previews. Packaging a new version does not populate a fleet or select an image for a running deployment.

Set `deployment.is_production` to the YAML boolean `true` for a production service or `false` for a nonproduction one. The deployment name can be `day` in either case. Production startup requires a dedicated DAG read identity. Set `authentication.dag_read_actor` and provide its token through the environment variable named by `authentication.dag_read_service_token_env`. The token must be at least 32 characters and distinct from the internal API key. Read the effective value under **Production Deployment** in **Config** or as `is_production` in `GET /api/v1/config`. Printer access is configured through the private network route described below.

The GUI footer displays the Git ref, tag and commit supplied by the deployment. On Dayhoff, the service build receipt identifies the source tag and commit for the pinned image. The selected-service operator and full bootstrap use those fields for the footer. The activation receipt identifies the image actually selected for DAY. The Python distribution reports its version through `importlib.metadata.version("zebra_day")`.

## Keep printers reachable across releases

Allocate a stable address for each printer and provide a private route from the sending service to that address, with outbound TCP 9100 allowed. In the reviewed DAY installation, a dedicated private interface and host routes reach specific printer addresses through the site's existing router. That setup requires no inbound printer connection or public printer port. ZPL discovery and printing use the same private path. Printer web administration is a separate service and is optional for discovery.

| Change | What carries forward | What the deployment must supply |
| --- | --- | --- |
| Replace the Zebra container on the same host | The lab and printer records in TapDB and the host's existing route | The same TapDB configuration and access to the routed network |
| Replace the host | The records remain in the existing TapDB namespace | Attach the intended network interface or provision an equivalent private route and egress policy on the new host |
| Start another environment | That environment reads its configured TapDB namespace | Its own configuration, authorization, reachable printer addresses and intended lab registrations |

A December 2026 hosted installation retained seven registered printers across a service release. Each later returned a device status reply. Separately, an operator collected name labels from all seven. These observations establish inventory persistence, reachability and physical output at the times each was observed.

## Choose the observation that answers the question

| Question | Source | What it establishes |
| --- | --- | --- |
| Is the application ready to serve? | `/healthz`, then `/readyz` when readiness is the question | Liveness and initialization of the service's TapDB client |
| Which printers are registered in this lab? | **Printers** or `GET /api/v1/labs/{lab}/printers` | Stored EUIDs, names, addresses and record status |
| Can this runtime reach the hardware now? | `zday --json printer list --lab "$LAB_CODE" --live` from the configured, printer-routed runtime | Device identification and status queries from that machine |
| Was a specific hosted job sent? | The response to `POST /api/v1/print`, or the retained job by its request UUID | The recorded outcome of the socket write for that request |

The live CLI probes from the machine where it runs. A laptop can have a different path to the printers from the hosted service. The installed package's [hardware guide](hardware_config_guide.md) explains the five fault flags and what an unknown value means.

## Local service and CLI

From a source checkout with Conda installed, choose a deployment name and activate it. Activation sets up the deployment-scoped Conda environment. For a new local deployment, `zday config init` creates the service configuration. An operator must supply its corresponding TapDB configuration, credentials, registries and provisioned namespace before fleet operations can run. A managed deployment receives these from its deployment owner.

```bash
source ./activate "$DEPLOYMENT_CODE"
zday config status
zday --json printer list --lab "$LAB_CODE"
zday --json template list
zday gui start --foreground --cert "$TLS_CERT" --key "$TLS_KEY"
```

In this example, `DEPLOYMENT_CODE` selects the configured deployment, `LAB_CODE` is an existing lab, and `TLS_CERT` and `TLS_KEY` are paths to the local certificate pair. The global `--json` option precedes the command group. Local `zday gui start` requests HTTPS by default and needs resolvable certificates. For deliberately local HTTP, use `zday gui start --foreground --no-ssl`. The managed container entry point has its own TLS arrangement described above.

## When something looks wrong

- **The lab is empty.** Check that the caller selected the intended deployment and lab. Discovery needs the printer network's IPv4 prefix as seen from the scanning process. Use the [registration workflow](zebra_day_ui_guide.md#register-a-lab-and-its-printers) for a new installation.
- **The fleet is saved but a device is unreachable.** The registration survives a network interruption. Inspect the service host's route, outbound TCP 9100 policy, the printer address and the device's own display. A fresh container on a replacement host can have valid configuration and still need private routing.
- **The job says dispatch requires reconciliation.** Retain the original request UUID. Some bytes or copies may already have been sent. Read the [job outcome rules](programatic_guide.md#print-receipts-and-retries) before deciding whether another physical copy is wanted.
