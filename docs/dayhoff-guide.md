# Follow a hosted print request

A hosted job has two identifiers. The caller’s request UUID correlates the submission and any later lookup. Zebra Day assigns a separate job EUID in its shared store. Keep both in the calling application’s activity record when available.

## What happens when an operator sends a label?

| Stage | Service interface | Evidence |
| --- | --- | --- |
| Choose a destination | `GET /api/v1/fleet/scope` and `GET /api/v1/fleet/{lab}` | The caller’s lab permissions and available printers. Select an active printer by its issued EUID. |
| Review the label | `POST /api/v1/print/resolve` | The resolved printer, address, artwork version, rendered ZPL and copy count. Preview creates no dispatch. |
| Submit the job | `POST /api/v1/print` | Zebra Day records the claim before sending to the printer. The service opens the printer connection. |
| Recover a missing response | `GET /api/v1/print/jobs/{request_id}` | The recorded outcome for the original request, without the rendered ZPL. This read requires view access to the job’s lab. |

Save a UUID before sending. Include the resolve response as `preview` to bind the job to what the operator reviewed. If the printer, address, version, content or copy count changes, review a new preview. A changed intent under a previously claimed UUID conflicts with the existing job.

## What does the receipt mean?

Read the JSON status in the response. HTTP 200 can carry any recorded job state.

| Status | What the service knows | What the caller should do |
| --- | --- | --- |
| `dispatch_pending` | The service claimed the job. No final outcome has been recorded. | Retain the request UUID for the outstanding job. |
| `submitted` | The socket writes completed for all requested copies. | Record successful submission. Any observation about the physical labels belongs to the operator. |
| `not_sent` | A pre-dispatch observation failed before the first write. | Resolve the reported cause. Use a new UUID only for a deliberate new instruction. |
| `dispatch_unknown` | A send failed after dispatch began. Some copies may have reached the device. | Reconcile the output with the operator before deciding on another job. |

For example, a connection error on the third copy can leave the first two labels at the printer. The receipt covers the whole request. An identical replay returns the retained job without sending the copies again. Changing the UUID requests another physical job.

## Which records are shared?

The hosted GUI and HTTP clients use the same fleet and job records. Direct ZPL transport from a standalone client bypasses the hosted job ledger. The optional simulator has a separate worker. This source revision uses an isolated database and login for that worker. See [isolated simulation](../zebra_day/docs/fleet_setup.md#isolated-simulation) for its lifecycle.

[Operator guide](../zebra_day/docs/zebra_day_ui_guide.md) · [HTTP and Python contracts](../zebra_day/docs/programatic_guide.md) · [HTTP routes](../zebra_day/web/routers/api.py) · [Tracked dispatch](../zebra_day/client.py)
