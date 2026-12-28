# Running Zebra Day

[Configure the fleet registry, lab access and observability](fleet_setup.md) before changing the deployed application. The optional [web simulator](fleet_setup.md#isolated-simulation) runs in a separate loopback-only worker. Share its private Unix socket with the web service. Give the worker no database credentials or fleet network access. All virtual devices and their settings live in memory until the session stops or the worker exits.

A hosted print has three dependencies. The caller reaches Zebra Day over HTTPS, Zebra Day reads and writes its fleet and jobs in TapDB, and the process sending ZPL has a network route to the printer. Each dependency answers a different operational question.

```mermaid
flowchart LR
    O["Operator browser"] -->|HTTPS| G["Dayhoff HTTPS ingress"]
    A["Authorized API client"] -->|HTTPS| G
    O <-->|Sign-in| B["Dayhoff login broker"]
    G --> Z["Zebra Day · FastAPI"]
    Z -->|Exchange handoff, check or revoke child| B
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

## Operator sessions

Hosted Zebra Day uses the registered `zebra-day` service credential to call `POST /auth/handoff/consume` on Login. A sign-in starts from the Zebra Day login page. Login returns a one-use code to the registered callback. Zebra verifies the initiating browser state, service, return URL, account and role. The response must include a `staff_session` for that service and canonical subject, with an opaque `child_id` and integer Unix `expires_at`. Older cookies need a new sign-in.

Each protected browser request sends `{"session":{"action":"introspect","child_id":"<child>","subject":"<canonical subject>"}}` to the same endpoint with `X-LSMC-Service-ID: zebra-day` and the registered bearer credential. Login checks the current child, browser parent and service access. The reply must contain the matching `staff_session`. This applies to GUI pages, API calls, generated previews and embedded TapDB. The current lab grants still apply. Explicit machine authorization uses its own route permissions, independent of browser state.

Use **Account and settings → Sign out** to open the confirmation form. A POST to `/auth/logout` requires the current form token and Zebra origin. The server sends the same session request with `action` set to `revoke`. Login returns `{"child_id":"<child>","status":"revoked"}` on success, including repeat revocations. This ends only Zebra Day in the current browser. A confirmed form also completes local sign-out if Login explicitly reports the session ended or the original cookie expires before submission. The browser must still present that cookie and its form token.

Sign-out rotates a host-only marker. A late callback cannot restore access because its signed cookie carries the generation and deadline from the start of that attempt. A different marker always blocks access. If the original marker expires naturally, a later login can continue until its own deadline. Callbacks never renew markers.

Authorized automation can select this child with Login’s `GET /api/v1/me/sessions` and revoke it with `POST /api/v1/me/sessions/revoke`, using its workforce token pair, a unique request ID, scope `child` and the selected child ID as target.

An ended browser session leads to the local sign-in page on navigation or HTTP 401 on API requests. A denied identity receives HTTP 403. If the session decision is unavailable, Zebra blocks work with HTTP 503. Retry an interrupted sign-out from the same form. No browser logout redirects to the broker or upstream provider in hosted mode.

## Keep printers reachable across releases

Allocate a stable address for each printer and provide a private route from the sending service to that address, with outbound TCP 9100 allowed. In the reviewed DAY installation, a dedicated private interface and host routes reach specific printer addresses through the site's existing router. That setup requires no inbound printer connection or public printer port. ZPL discovery and printing use the same private path. Printer web administration is a separate service and is optional for discovery.

| Change | What carries forward | What the deployment must supply |
| --- | --- | --- |
| Replace the Zebra container on the same host | The lab and printer records in TapDB and the host's existing route | The same TapDB configuration and access to the routed network |
| Replace the host | The records remain in the existing TapDB namespace | Attach the intended network interface or provision an equivalent private route and egress policy on the new host |
| Start another environment | That environment reads its configured TapDB namespace | Its own configuration, authorization, reachable printer addresses and intended lab registrations |

A December 2026 hosted installation retained seven registered printers across a service release. Each later returned a device status reply. Separately, an operator collected name labels from all seven. These observations establish inventory persistence, reachability and physical output at the times each was observed.

## Edit a printer's identity

Open **Printers**, choose the lab and select **Details → Identity & recovery**. A home lab manager can use **Read metadata** to identify the chassis by serial and see its current settings. **Empty** means the printer returned an empty string. **Unavailable** means it did not provide a usable value. An unavailable field stays locked.

| Printer setting | Purpose | How to change it |
| --- | --- | --- |
| `device.location` | Site and lab | Choose **Use** with the home lab code or enter the location. Up to 128 printable ASCII characters are allowed. Quotes, backslashes, carets and tildes are excluded. |
| `device.user_p1` | Aquarium printer ID | Enter the numeric `printer_id` used for printing, up to 20 digits. The instrument and label template have separate IDs. |
| `device.user_p2` | Zebra Day printer EUID | Select **Assign** when P2 is empty. Zebra Day takes the complete EUID from TapDB. Resolve a conflicting P2 before editing. |

Select **Apply changes to printer** and review the proposed changes. Only active printers can receive edits. The write checks the physical serial and the previous values. If they changed, read the printer again. Changing location does not move a printer between labs. This action does not change network, label or calibration settings, print anything, or update Aquarium.

The operator API accepts `POST` at `/api/v1/labs/{lab}/printers/{printer_euid}/device-metadata/read` and `/api/v1/labs/{lab}/printers/{printer_euid}/device-metadata`. For edits send a UUID `request_id`, an `expected` object with the observed string for each selected key and only the changes required. Use `location`, `aquarium_id` and `assign_euid: true` with `expected.zebra_euid` empty. The server rejects a caller-supplied EUID. Reusing the same request ID and intent returns the original operation.

TapDB links each write receipt to the printer. A `sent` receipt distinguishes the [JSON setter's returned values](https://docs.zebra.com/us/en/printers/software/zpl-pg/r-sgd-sgd-printer-commands/c-sgd-json-javascript-object-notation-/c-sgd-configuring-json-usage-communications/c-sgd-setvar-using-json.html) from a line-mode SGD transmission without a device acknowledgment. A `not_sent` receipt means dispatch did not start. For `dispatch_unknown`, resolve the current values before trying a new request. Some fields may have changed.

## Choose the observation that answers the question

| Question | Source | What it establishes |
| --- | --- | --- |
| Is the application ready to serve? | `/healthz`, then `/readyz` when readiness is the question | Liveness and initialization of the service's TapDB client |
| Which printers are registered in this lab? | **Printers** or `GET /api/v1/labs/{lab}/printers` | Stored EUIDs, names, addresses and record status |
| Can this runtime reach the hardware now? | `zday --attribution "$ACTOR_FILE" --json printer list --lab "$LAB_CODE" --live` from the configured, printer-routed runtime | Device identification and status queries from that machine |
| Was a specific hosted job sent? | The response to `POST /api/v1/print`, or the retained job by its request UUID | The recorded outcome of the socket write for that request |

A CLI live refresh uses the same site allowance as the web app and stores its reading in the selected registry. The CLI connects from the machine where it runs. A laptop can have a different path to the printers from the hosted service. The installed package's [hardware guide](hardware_config_guide.md) explains the five fault flags and what an unknown value means.

## Local service and CLI

From a source checkout with Conda installed, choose a deployment name and activate it. Activation sets up the deployment-scoped Conda environment. For a new local deployment, `zday config init` creates the service configuration. An operator must supply its corresponding TapDB configuration, credentials, registries and provisioned namespace before fleet operations can run. A managed deployment receives these from its deployment owner.

```bash
source "$ZEBRA_SOURCE/activate" "$DEPLOYMENT_CODE"
export ZEBRA_DAY_CONFIG_PATH="$SERVICE_YAML"
zday config path
zday --attribution "$ACTOR_FILE" config status
zday --attribution "$ACTOR_FILE" --json printer list --lab "$LAB_CODE"
zday --attribution "$ACTOR_FILE" --json template library --lab "$LAB_CODE"
zday gui start --foreground --cert "$TLS_CERT" --key "$TLS_KEY"
```

Set `ZEBRA_SOURCE`, `SERVICE_YAML` and `ACTOR_FILE` to the absolute paths of the checkout, service configuration and CLI attribution file. In this example, `DEPLOYMENT_CODE` selects the configured deployment, `LAB_CODE` is an existing lab, and `TLS_CERT` and `TLS_KEY` are paths to the local certificate pair. The global `--json` option precedes the command group. Local `zday gui start` requests HTTPS by default and requires an explicit certificate and key pair. For deliberately local HTTP, use `zday gui start --foreground --no-ssl`. The managed container entry point has its own TLS arrangement described above.

## When something looks wrong

- **The lab is empty.** Check that the caller selected the intended deployment and lab. Discovery needs an approved address list, management rights and a working network path from the scanning process.
- **The fleet is saved but a device is unreachable.** The registration survives a network interruption. Inspect the service host's route, outbound TCP 9100 policy, the printer address and the device's own display. A fresh container on a replacement host can have valid configuration and still need private routing.
- **The job says dispatch requires reconciliation.** Retain the original request UUID. Some bytes or copies may already have been sent. Read the [job outcome rules](programatic_guide.md#print-receipts-and-retries) before deciding whether another physical copy is wanted.
