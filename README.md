# Zebra Day

Zebra Day manages networked Zebra label printers. Operators choose a lab, printer and label in a browser. Applications can submit the same job over HTTPS. The service resolves the printer from its TapDB record, sends ZPL over TCP port 9100 and returns a job receipt.

## Print through an existing service

1. Open your organization's Zebra Day URL and sign in. Under **Printers**, open the lab and identify the printer by its display name and issued EUID.
2. On **Print**, select that lab, printer, template and number of copies. **Resolve** shows which printer and template the service selected. **Download PNG** previews an explicitly selected template. **Print** sends the label.
3. For a programmatic print, use `POST /api/v1/print` with the lab code, `printer_euid` and a request UUID. A receipt with `success: true` and `status: "submitted"` means the service completed the socket write. Physical print completion is a separate observation.

Dayhoff runs Zebra Day as an internal service with broker sign-in. Its GUI and API use the same saved fleet. Printer connections originate from the service for hosted jobs, so the operator's browser only needs HTTPS access to Zebra Day.

## Install the Python client

Use Python 3.12 or later. To install the version described by these guides:

```bash
python -m pip install zebra_day==10.2.1
```

Use `ZebraDayApiClient` for a remote deployment. The service administrator supplies its URL and a credential scoped to your integration. The package also installs the `zday` CLI for work in a configured deployment environment. Starting your own server requires a Zebra Day configuration and a provisioned TapDB namespace.

## Guides for 10.2.1

| I want to… | Guide |
| --- | --- |
| Find a printer, register a lab, preview a label or interpret the print form | [Operator’s guide](https://github.com/Daylily-Informatics/zebra_day/blob/10.2.1/zebra_day/docs/zebra_day_ui_guide.md) |
| Submit one job, handle a timeout, or edit a record using its revision | [Python and HTTP API guide](https://github.com/Daylily-Informatics/zebra_day/blob/10.2.1/zebra_day/docs/programatic_guide.md) |
| Understand the hosted architecture, persistence, network routing and local CLI | [Running Zebra Day](https://github.com/Daylily-Informatics/zebra_day/blob/10.2.1/zebra_day/docs/hosted_operations.md) |
| Read loaded media, capture working settings and recover a printer by serial | [Printer and media guide](https://github.com/Daylily-Informatics/zebra_day/blob/10.2.1/zebra_day/docs/hardware_config_guide.md) |

The installed guides are available through `importlib.resources.files("zebra_day").joinpath("docs")`. Historical design notes are indexed separately in the [repository documentation](https://github.com/Daylily-Informatics/zebra_day/blob/10.2.1/docs/README.md).
