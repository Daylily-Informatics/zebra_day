# Printer and media setup

Zebra Day sends Zebra Programming Language (ZPL) to a network printer on TCP port 9100. Ethernet and Wi-Fi both work when the sending process has a route to the device. A USB-only connection does not provide a Zebra Day network destination.

## Put a printer on the service network

1. Configure the printer's network interface using the procedure for its model. Give it a stable address through an administrator-managed DHCP reservation or static address. Discovery associates an address with a lab, so an address change can create a new candidate on the next scan.
2. Identify the process doing the sending. Hosted jobs need connectivity from Zebra Day. The SDK's direct `print_label` method needs connectivity from the calling computer. The [operations guide](hosted_operations.md) describes the private route used by a hosted deployment.
3. Create or open the lab and use its **Discovery** form. ZPL identification on port 9100 is sufficient for the hosted workflow. An optional HTTP probe can add a responding web endpoint as a draft even when its printer identity is unverified. Leave the HTTP port empty for ZPL-only discovery.
4. Match the resulting device address, model and serial (when reported) to the physical printer before assigning a display name, location and default label profile. Use the printer's own controls or its authorized administration interface for device settings.

## Match stock to the device and template

Direct-thermal stock uses a heat-sensitive surface. Thermal-transfer stock uses a compatible ribbon. Select the mode and media sensing supported by the printer and fitted stock. Follow the model guide for loading the roll, setting print width and calibrating the gap or black-mark sensor after a stock change.

Template coordinates are in dots. A two-inch label is 406 dots wide at 203 dpi and 600 dots wide at 300 dpi. Match template geometry, printable width, orientation and stock dimensions. Desktop labels, tube labels with a round end, and narrow plate strips can require different layouts on the same printer. A PNG preview shows the rendered content. Physical alignment and barcode readability also depend on the stock and hardware.

## What a status reply means

The live CLI uses `~HI` for device identification, then queries available status and device information. A response to `~HS` is a point-in-time host status report. It has no request UUID and does not acknowledge completion of a particular label.

In the 10.1.8 printer implementation carried by this documentation release, the decoded `paper_out`, `head_up`, `ribbon_out` and `buffer_full` values are unreliable. The decoder reads the wrong positions for the first three and leaves the last at its initial value. For those conditions, use the device panel or the raw `live_status.host_status.raw` response and Zebra's field definitions. Some device fault conditions can also suppress the response. [Zebra ZPL host-status reference](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-zpl-zpl-commands/r-zpl-hs.html)

## Bundled Zebra references

| Printer family | Reference |
| --- | --- |
| GX420d and GX430d desktop printers | [GX420d / GX430d user guide (PDF)](gx420d-gx430d-ug-en.pdf) |
| ZD620 and ZD420 four-inch desktop printers | [ZD620 / ZD420 Link-OS user guide (PDF)](zd620-zd420-ug-en.pdf) |
| QLn420 mobile printer | [QLn420 product overview (PDF)](qln420_zebra_manual.pdf) |

Use the manual for the exact hardware variant when selecting its print method, fitted interfaces or calibration procedure.
