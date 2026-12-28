# Zebra Day

Zebra Day manages networked Zebra label printers. Operators choose a lab, printer and label in a browser. Applications can submit the same job over HTTPS. The service resolves the printer from its TapDB record, sends ZPL over TCP port 9100 and returns a job receipt.

Before upgrading, [provision lab grants and the live fleet’s registry templates](zebra_day/docs/fleet_setup.md).

**Simulated printers** run in a separate, optional [in-memory worker](zebra_day/docs/fleet_setup.md#isolated-simulation). In **Discovery → Simulated printers**, a scan gives each identified virtual device a session handle. The worker uses no TapDB, issues no EUIDs and has no route to physical printers. Stopping the session or restarting the worker discards its drafts, settings snapshots and label captures. The web service still needs its live fleet configuration and TapDB access. See the [simulator walkthrough](zebra_day/docs/zebra_day_ui_guide.md#explore-without-office-printers) and [simulation API](zebra_day/docs/programatic_guide.md#simulate-printers).

The DAY compatibility targets are LSMC Login **4.14.0** and Login GUI **4.14.0**. See [operator sessions](zebra_day/docs/hosted_operations.md#operator-sessions) and [browser setup](zebra_day/docs/upgrade_11.md#configure-browser-sign-in) before upgrading.

## What changes in 11.0.0

* **Sign-in** uses Cognito 4 signed cookies. Users sign in again after upgrading. Hosted deployments target LSMC Login and Login GUI 4.5.18. See [browser setup](https://github.com/Daylily-Informatics/zebra_day/blob/11.0.0/zebra_day/docs/upgrade_11.md#configure-browser-sign-in).
* **Discovery** can group approved addresses by network within a lab. A matching physical serial keeps its Zebra Day identity.
* **Fleet** and **zday** use the same last reading, refresh allowance and stale window. A failed attempt can coexist with a previous good reading.
* **Labels** shows the size, density, sample rendering and revision before copying a public design into the private library. Each lab activates its own version.
* **Print** retains the original request ID if the response is lost. **Admin** shows installed versions beside package pins.

Read the [upgrade guide](zebra_day/docs/upgrade_11.md) before starting an existing deployment with this release.

## Print through an existing service

1. Open your organization's Zebra Day URL and sign in. Choose an organization, site and lab. Use **Fleet** to check the printer’s identity, media, last reading and status.
2. On **Print**, select a printer, active design and copy count. Enter the label fields. **Preview job** shows the resolved version and ZPL. **Send to printer** submits the job.
3. For a programmatic print, use `POST /api/v1/print` with the lab code, `printer_euid` and a request UUID. A receipt with `success: true` and `status: "submitted"` means the service completed the socket write. Physical print completion is a separate observation.

Dayhoff runs Zebra Day as an internal service with broker sign-in. Its GUI and API use the same saved fleet. Printer connections originate from the service for hosted jobs, so the operator's browser only needs HTTPS access to Zebra Day.

## Install the Python client

Use Python 3.12 or later and install the published release.

```bash
python -m pip install "zebra_day==11.0.0"
```

Use `ZebraDayApiClient` for a remote deployment. The service administrator supplies its URL and a credential scoped to your integration. The package also installs the `zday` CLI for work in a configured deployment environment. Starting your own server requires a Zebra Day configuration and a provisioned TapDB namespace.

## Guides for 11.0.0

| I want to… | Guide |
| --- | --- |
| Configure lab access, simulation, monitoring and Kahlo | [Fleet setup](zebra_day/docs/fleet_setup.md) |
| Find or simulate printers, design and activate labels, submit a job | [Operator’s guide](zebra_day/docs/zebra_day_ui_guide.md) |
| Submit one job, handle a timeout, or edit a record using its revision | [Python and HTTP API guide](zebra_day/docs/programatic_guide.md) |
| Understand the hosted architecture, persistence, network routing and local CLI | [Running Zebra Day](zebra_day/docs/hosted_operations.md) |
| Read loaded media, capture working settings and recover a printer by serial | [Printer and media guide](https://github.com/Daylily-Informatics/zebra_day/blob/11.0.0/zebra_day/docs/hardware_config_guide.md) |

The installed guides are available through `importlib.resources.files("zebra_day").joinpath("docs")`. Historical design notes are indexed separately in the [repository documentation](https://github.com/Daylily-Informatics/zebra_day/blob/11.0.0/docs/README.md).
