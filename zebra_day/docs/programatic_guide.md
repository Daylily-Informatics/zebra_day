# Python and HTTP API guide

Use `ZebraDayApiClient` or an HTTPS client to submit jobs to a hosted Zebra Day service. The caller needs the service URL and a credential authorized for the intended routes. It needs a route to the service. The service needs a route to the physical printer.

## Choose the print path

| Entry point | Process that connects to the printer | Result |
| --- | --- | --- |
| GUI **Print**, `POST /api/v1/print`, or `ZebraDayApiClient.submit_print_job` | Zebra Day server | Tracked job with a request UUID, job EUID and dispatch status |
| `ZebraDayApiClient.resolve_print_request` | No printer connection | Resolved printer, template and ZPL from the server |
| `ZebraDayApiClient.print_label` | Calling Python process, after resolving through the service | ZPL string after a local socket send |
| `ZebraDayClient` | Direct runtime with its own TapDB and device access | Used by the server and configured admin tools. Mutating operations require write attribution |

A program on a workstation can use hosted submission even when only the server can reach the printer. Calling the similarly named `print_label` on the remote SDK deliberately selects workstation-side delivery.

## Select an issued printer ID

Use `GET /api/v1/labs` and `GET /api/v1/labs/{lab}/printers` to select the destination. The HTTP field is `printer_euid`. The Python record exposes it as `printer.euid`. Display names and IP addresses help the operator select the device. Print requests address it by lab and EUID.

```python
import os
from zebra_day import ZebraDayApiClient

with ZebraDayApiClient(os.environ["ZEBRA_URL"], api_key=os.environ["ZEBRA_TOKEN"]) as api:
    for printer in api.list_printers(os.environ["ZEBRA_LAB"]):
        print(printer.printer_name, printer.euid, printer.ip_address, printer.status)
```

The environment names in these examples are caller inputs. Use your deployment's HTTPS URL and its issued caller credential.

## Submit exactly one label

The following example sends one physical label to the printer explicitly selected above. Allocate and save one UUID in the calling application before sending. Supply that saved UUID as `PRINT_REQUEST_ID`. Use a different UUID when a second physical job is intended.

```python
import os
from uuid import UUID
from zebra_day import ZebraDayApiClient

request_id = str(UUID(os.environ["PRINT_REQUEST_ID"]))
with ZebraDayApiClient(os.environ["ZEBRA_URL"], api_key=os.environ["ZEBRA_TOKEN"]) as api:
    receipt = api.submit_print_job(
        lab=os.environ["ZEBRA_LAB"],
        printer_euid=os.environ["ZEBRA_PRINTER_EUID"],
        request_id=request_id,
        zpl_content="^XA^FO10,14^A0N,24,14^FDtesting 1-2-3-4-5^FS^XZ",
        copies=1,
    )

print(receipt["job_id"], receipt["job_euid"], receipt["status"], receipt["success"])
```

The equivalent HTTP request is a JSON `POST /api/v1/print` with `Authorization: Bearer <issued token>`. To use a saved label template, supply `label_zpl_style` and any fields that template uses (`uid_barcode`, `alt_a` through `alt_f`). Raw `zpl_content` takes precedence. When the style is omitted, the printer needs an explicit default profile. One-off ZPL also requires the lab’s raw permission. For versioned designs, supply named inputs in the JSON object `values`. `copies` defaults to 1 and accepts 1 through 100. Zebra Day sends the supplied format once per copy. If your raw ZPL sets its own print quantity, account for that too.

## Lab access and label versions

Use `GET /api/v1/fleet/scope` for the caller’s available labs and grants. Use `GET /api/v1/fleet/{lab}` for registered and shared printers. Choose an active destination. The [fleet setup guide](fleet_setup.md) describes integration grants and the transition from existing templates to private versions.

Use `POST /api/v1/print/resolve` with the intended payload to see the resolved printer, artwork and version. To bind submission to this preview, include the resolve response as `preview` on the print request. If the version, destination, rendered source or copy count changes, resolve again and review the change before submitting.

## Fleet operations

All paths below are relative to `/api/v1/fleet/{lab}`. Use a principal with the corresponding lab permission.

| Request | Effect |
| --- | --- |
| `POST /discovery` with `{"groups":["Floor","Bench"]}` | A manager selects named networks. Omitting `groups` selects every approved address. An empty array or unknown group is rejected. The result reports unique addresses checked, per-group target and reply counts, and the matching names on each reply. |
| `GET /api/v1/fleet/{lab}` | Read stored observations without a hardware request. Compare `observed_at`, `last_attempt`, `state`, `faults`, `waiting` and `next`. |
| `POST /printers/{printer_euid}/refresh` | Request one reading under the home site’s rate limit. A waiting response includes the next eligible time. |
| `GET /labels` | List visible versions and public entries. Designers also see `review` for packaged ZPL files requiring review. |
| `POST /labels/import` with `{"key":"tube-id","revision":1,"activate":false}` | Save the displayed public revision as a private draft. Include `previous` with the latest private edition ID for an update. A revision conflict returns 409. Activation requires the lab’s grant. |

## Simulate printers

Use `POST /api/v1/fleet/{lab}/simulation` for every action in **Discovery → Simulated printers**. The service enforces the lab’s `simulate` grant. A separate [worker](fleet_setup.md#isolated-simulation) holds the session in memory. No TapDB records, printer EUIDs, persistent backups or physical jobs are created by the worker.

Start one virtual printer with this JSON body.

```json
{"action":"start","profiles":[{"model":"ZD421","density":8,"state":"ready"}]}
```

Keep the returned `session` value. Send it with each subsequent action for that session using the same issuer, subject and lab. Use the device’s zero-based index in `devices` for `device`. Each identified printer has a separate `devices[].handle` for this session. The value is null until identified.

| Action | Inputs and result |
| --- | --- |
| `list`, `status` | List accessible sessions without a session key. Use `status` with the chosen session to reopen it when `can_reopen` is true. Managers with simulation access can also list and stop other sessions in that lab. |
| `scan`, `cancel` | Scan the virtual addresses or request cancellation of a running scan. Review the per-device outcomes in `report.results`. |
| `activate` | Select a verified draft from `printers`. For each `selected` entry, put the draft’s session handle in `euid` and its `record_revision` in `revision`. Supply the desired `name` and `location`. |
| `refresh`, `change`, `move` | Supply `device`. Read its state, change it with one entry in `profiles`, or move it to another worker-assigned address. Scan again after a move. |
| `assign`, `reset`, `conflict` | Supply `device` to set its virtual P2 marker, clear metadata or copy a different virtual device’s handle. The profile field `zebra_euid` carries this temporary marker. |
| `backup`, `configurations`, `compare`, `restore` | Use `device` to capture settings or list the session’s snapshots. Send the chosen `configuration_euid` handle as `snapshot` with that same device to compare or restore supported settings. |
| `preview`, `capture` | Use `device` and a public `sample` key from `examples`. For a private label, supply `design`, `density` and synthetic `values` with view and print grants. Repeat the inputs with `preview_id` to capture that preview. For a one-off ZPL capture, supply `device` and `label`. |
| `stop` | End the session and discard all its state. Restarting the worker ends every session. |

Use these handles only inside the originating simulation session. For a physical printer, [select its issued ID](#select-an-issued-printer-id) from the live fleet.

## Print receipts and retries

Zebra Day claims the request in TapDB before sending. The returned `job_id` is the request UUID. `job_euid` is the separately issued TapDB job identifier. For one request with several copies, one receipt covers all socket writes.

| JSON status | `success` | Meaning |
| --- | --- | --- |
| `dispatch_pending` | `false` | The claim exists. Its final dispatch outcome has not been recorded. A replay may see this state. |
| `submitted` | `true` | The service connected on TCP 9100 and completed the socket write for each requested copy. Physical label completion is outside this receipt. |
| `not_sent` | `false` | No printer write began. The identity read, printhead comparison or observation save failed. Resolve the cause before requesting another label. |
| `dispatch_unknown` | `false` | A send raised an exception. The printer may have received some or all of a label, or earlier copies in the job. |

HTTP 200 can carry any of these recorded outcomes. Read the JSON `status` and `success` fields. If the response is lost, request `GET /api/v1/print/jobs/{request_id}` with the original UUID. The lookup returns the job outcome and omits rendered label content. Replaying the same UUID and identical intent returns the existing record without another dispatch. A different payload under that UUID gets HTTP 409. A new UUID is a new print instruction.

The GUI creates a UUID at preview and shows it with the submission outcome. Open **Jobs** in the selected lab to find the saved receipt. A pending or uncertain request can already have reached the printer.

A 404 on the job lookup means that request UUID was not found. When recovering a submission, keep the original UUID and payload. A 404 on submission can mean the lab/printer or template could not be resolved. HTTP 422 reports request validation errors and HTTP 429 reports the service rate limit.

## Edit a printer or existing catalogue template

The mutable template routes in this table are for the existing catalogue. In a versioned lab, use **Labels** to save new editions and activate one for the lab.

Read the specific object, then send back its `record_revision` as `expected_revision`. A conflict (409) requires reading the new revision and deciding how to apply the intended edit.

| Operation | Request |
| --- | --- |
| Read or update one printer | `GET` or `PATCH /api/v1/labs/{lab}/printers/{printer_euid}`. For a rename, send `printer_name` and `expected_revision` in the JSON body. The printer EUID belongs in the URL. |
| Read a template | `GET /api/v1/templates/{template_name}` returns its ZPL and revision. |
| Save a template | `POST /api/v1/templates` with `filename` and `zpl_content`. Add `expected_revision` for an edit. |
| Delete a template | `DELETE /api/v1/templates/{template_name}?expected_revision=…` with the observed integer revision. |
| Look up profile bindings | `GET /api/v1/label-profiles` or `GET /api/v1/label-profiles/{profile_name}`. |

For example, a fleet curator can name and activate a discovered printer using its current record. The caller supplies an authorized fleet-management credential and the exact EUID selected from the lab inventory.

```python
import os
from zebra_day import ZebraDayApiClient

lab = os.environ["ZEBRA_LAB"]
with ZebraDayApiClient(os.environ["ZEBRA_URL"], api_key=os.environ["ZEBRA_TOKEN"]) as api:
    printer = api.get_printer(os.environ["ZEBRA_PRINTER_EUID"], lab=lab)
    api.update_printer_metadata(
        lab,
        printer.euid,
        expected_revision=printer.record_revision,
        printer_name=os.environ["ZEBRA_PRINTER_NAME"],
        status="active",
    )
```

## Chassis, media and saved configurations

Use an operator session or fleet-management credential at the authenticated service. Scope the following routes to `/api/v1/labs/{lab}/printers/{printer_euid}`. All issued object IDs come from the service.

| Action | HTTP | CLI under `zday printer` |
| --- | --- | --- |
| Read and retain the live media observation | `POST /media` | `media PRINTER --lab LAB` |
| Save a versioned baseline with device identity and observed fields | `POST /configurations` | `capture PRINTER --lab LAB` |
| List versions for this chassis | `GET /configurations` | `configurations PRINTER --lab LAB` |
| Compare one baseline with the live device | `POST /configurations/{configuration_euid}/compare` | `compare PRINTER CONFIGURATION --lab LAB` |
| Restore a baseline or calibrate the loaded labels | `POST /operations` | `restore PRINTER CONFIGURATION --lab LAB --request-id UUID` or `calibrate PRINTER --lab LAB --request-id UUID` |

The operation body takes `action`, `request_id`, and, for restore, `configuration_euid`. On a transport interruption, repeat the identical request with the same UUID for its retained receipt. The service sends the command only for its original claim. The statuses are `dispatch_pending`, `sent`, `not_sent` and `dispatch_unknown`. Use the CLI's normal runtime configuration and write attribution. Filter the lab printer collection by exact `serial` or partial `model`, also available as `printer list --serial` and `--model`. Use the reported serial when identifying one chassis.

## Download recovery cards

Use the same authenticated, read-only HTTP downloads as the fleet GUI. Both return an `application/pdf` attachment. The first exports every registered printer in the selected lab. The second exports one printer identified by its Zebra Day ID within that lab.

- `GET /printers/{lab}/recovery-cards.pdf`
- `GET /printers/{lab}/{printer_euid}/recovery-card.pdf`

A lab without printers or a printer ID outside the requested lab returns HTTP 404. The service reads saved TapDB records, so generating the PDF does not depend on the printers being reachable.

## Discovery, rendering and application integrations

- `POST /api/v1/labs` creates a lab with a `lab` code and optional `display_name` and `description`. `POST /api/v1/labs/{lab}/discover` accepts `ip_stub`, optional `scan_wait` in seconds, and an optional `scan_http_port`. This scan runs on the server and writes discovered records and observations.
- `POST /api/v1/labs/{lab}/printers/{printer_euid}/sync` queries the stored device's identity and serial. It requests a rate-limited observation for the registered identity. Discovery owns changes of address.
- `POST /api/v1/print/resolve` resolves the destination and ZPL. `POST /api/v1/render` returns ZPL and a generated PNG URL, and `POST /api/v1/render/png` returns PNG bytes. Use a template or raw ZPL for rendering. These endpoints do not dispatch a job.
- The structured private-label API accepts label lines, an optional barcode and a supported size (`2x1` or `2x2` inches). `POST /api/v1/private-labels/render/png` and `POST /api/v1/private-labels/render/pdf` return downloads. `POST /api/v1/private-labels/print` requires a request UUID, lab, active socket printer EUID, DPI (203, 300 or 600) and label. It uses the tracked dispatch path and omits rendered ZPL from the response.
- Dayhoff configures distinct caller scopes. Bloom's print credential and Atlas's private-label credential grant different route sets. Use a credential issued for the integration. The running service exposes its request and response schema at `/openapi.json` under its access policy.

## Hosted problem reporting

The hosted web application can enable Asterism for authenticated staff. A signed-out visitor can contact [support](mailto:support@lsmc.bio). Signed-in staff use **Report a problem** in the footer. The authenticated API offers the same actions without opening the GUI.

Use an existing Zebra workforce identity. Send the paired workforce tokens as `Authorization: Bearer <access-token>` and `X-LSMC-ID-Token`, plus `X-LSMC-Provider` set to `Google` or `COGNITO`. Do not send cookies with the pair. The web service uses its registered broker exchange to verify the caller's active Zebra entitlement on each request. Fleet, printer and service tokens do not qualify. Session clients use the existing signed browser session and supply their same-origin `Origin` and session-bound `X-CSRF-Token` on writes.

| Action | Method and path |
| --- | --- |
| Find available page names and controls | `GET /api/v1/support/pages` |
| Preview the selected source and repository | `GET /api/v1/support/reports/preview?page=printers&control=Fleet` |
| File reviewed text | `POST /api/v1/support/reports` |
| Read my report history | `GET /api/v1/support/reports/history` |
| Retrieve one receipt | `GET /api/v1/support/reports/{request_key}` |
| Reconcile a pending receipt by its original reference | `POST /api/v1/support/reports/{request_key}/reconcile` |

For submission, provide a fresh UUIDv4 `request_key`, a single-line `title` of up to 160 characters, a `description` of up to 5,000 characters and the registered `page`. An optional `control` names a registered control. The service supplies a canonical page URL and GUI source repository. Lab names, printer identities and label data are never selected automatically. Keep text free of names, specimen identifiers, labels, credentials and customer details.

A delivered receipt contains the issue link. A rejected receipt records a definitive refusal. HTTP 202 means the result is pending. Reconcile the same reference to look up the original issue. HTTP 409 indicates a key reused with changed report content. HTTP 503 with `X-Asterism-Status: not-submitted` indicates that filing could not start.
