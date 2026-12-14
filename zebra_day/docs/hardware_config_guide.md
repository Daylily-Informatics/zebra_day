# Printer and media setup

Zebra Day sends Zebra Programming Language (ZPL) to a network printer on TCP port 9100. Ethernet and Wi-Fi both work when the sending process has a route to the device. A USB-only connection does not provide a Zebra Day network destination.

## Put a printer on the service network

1. Configure the printer's network interface using the procedure for its model. Give it a stable address through an administrator-managed DHCP reservation or static address. The printer must regain an address that the service can route to. In the same lab a native serial match can move the registered device to a free address and retain its printer ID.
2. Identify the process doing the sending. Hosted jobs need connectivity from Zebra Day. The SDK's direct `print_label` method needs connectivity from the calling computer. The [operations guide](hosted_operations.md) describes the private route used by a hosted deployment.
3. Open **Discovery → Live network** for the configured lab and scan its authorized addresses. A new ZPL response with a verified serial can create a draft. An HTTP response alone stays in review. A conflicting P2 or reused address also needs review.
4. Match the resulting device address, model and serial (when reported) to the physical printer before assigning a display name, location and default label profile. Open the printer and select **Save current configuration** after it is working. Print its network recovery card and keep it beside the chassis.

## What the printer knows when labels are loaded

Load the blank labels, position the guides and sensor, and close the printhead. A repeat supply needs no barcode, SKU entry or software action. Opening a printer shows its saved observation. Choose **Refresh status** to request a new reading, or configure periodic readings for that printer. A new Zebra Day print request also reads an identified printer before dispatch. TapDB keeps the last completed observation with its UTC timestamp. An idle printer does not push a lid-close event to the service.

| What Zebra Day shows | What the value means |
| --- | --- |
| Reported length along the feed path | The printer's current label length in dots, converted using the actual head density. On indexed stock, calibration can measure label length and register the next gap or mark. A FEED head-close action advances to the next registration point. A prior format can influence the reported value. |
| Media tracking and sensor selection | The printer reports its active tracking mode and, where available, which sensor it is using. GAP/NOTCH describes how it finds the next label. It does not supply a measured gap width. |
| Media out and ribbon out | Flags from the point-in-time host-status reply. An absent or incomplete reply leaves the corresponding flags unknown. |
| Configured print method and width | The device reports thermal-transfer or direct-thermal configuration and its print width in dots. Physical label width, adhesive, material and supplier SKU require other information. |
| Labels left | These models provide no exact count of the blank labels remaining. A lifetime odometer counts printed labels. A batch counter counts items in a print job. A partially used spool can be fitted at any time. |

Use **Calibrate loaded labels** when a changed size fails to index or labels skip. The printer may feed several blank labels. With continuous stock calibration adjusts sensors and the print format supplies the length. Once the printer is ready, **Read printer** updates its recorded observation. [Zebra calibration commands](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-zpl-adv-techn-advanced-techniques/r-zpl-adv-techn-calibration-media-feed-commands.html) · [Head-close actions](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-zpl-zpl-commands/r-zpl-mf.html) · [Printer odometer](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-sgd-commands-from-a-to-d/r-sgd-odometer-total-label-count.html)

## Artwork and printhead resolution

Zebra's host identification reports **dots per millimeter**. At 8 dots/mm the conversion is 203.2 dpi. At 12 dots/mm it is 304.8 dpi. A two-inch artwork width rounds to 406 and 610 dots on those respective heads. A marketed 300-class head can report 12 dots/mm. The printer's model string is retained verbatim. [Zebra host identification](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-zpl-zpl-commands/r-zpl-hi.html)

Keep artwork dimensions, orientation and application offsets in the template. A physical printer may have a separate mechanical top or left offset. The private-label renderer uses the observed density for a serial-identified printer and leaves its calibrated geometry alone when tracking gaps or marks. A raw or shared ZPL template controls its own commands. A template containing `^PW` or `^LL` can change reported geometry. On a narrow label compare the feed direction with the drawing before interpreting its short side as feed length.

## Recover a reset printer

1. Match the chassis sticker serial to the record or its printed recovery card. A model number identifies a family. Use a serial to identify an individual physical printer in the lab. The manufacturer also accepts serial numbers for service and warranty lookups. [Zebra Support](https://support.zebra.com/)
2. Restore physical network connectivity using Ethernet, the model's panel or a USB-connected Zebra setup station. Use the site's approved IP and reservation for the active interface. The network owner can use the wired or wireless MAC captured on the card. A factory reset can erase Wi-Fi credentials. Obtain them from the site owner.
3. If the address changed, open the lab and run discovery from its routed network. Zebra Day matches a reported serial in that lab and keeps its issued ID and history. A conflicting serial at an occupied address requires reconciliation. An HTTP-only observation cannot replace a verified chassis.
4. Open the printer, choose a saved configuration and **Compare with printer**. **Restore saved settings** applies the supported captured settings after the live model, serial and head density match. The API records a request UUID. A completed socket write produces a `sent` receipt. If delivery is uncertain, retain the UUID and inspect the printer before issuing a new instruction.
5. Load the physical labels and ribbon as appropriate. Align the sensor, then feed one label. If it skips labels, request calibration and read the printer once it is ready.

The snapshot records available tracking, sensor selection, print method, mode, darkness, speed, feed actions and mechanical offsets. The ZT230, ZD421 and ZD621 can restore a reported transmissive or reflective selection. A GK420t AUTO selection is displayed as observed. Restore encodes the supported values as device commands and saves the current printer configuration using `^JUS`. This save also persists other active settings covered by the printer's save operation. Sensed length, configured width, unsupported settings, networking, passwords and downloaded files are outside the replayed fields. A supported printer can separately delete named downloaded objects such as graphics, fonts and stored formats with `^ID`. Zebra Day recovery does not delete these objects. [Zebra object deletion](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-zpl-zpl-commands/r-zpl-id.html)

## What a status reply means

The live CLI uses `~HI` for device identification, then queries available status and device information. A response to `~HS` is a point-in-time host status report. It has no request UUID and does not acknowledge completion of a particular label.

The first status string reports paper out, paused and receive buffer full. The second reports printhead up and ribbon out. The CLI shows the fleet state, faults, last successful observation and last attempt. In JSON, `observation.flags` holds individual flags and an unavailable value is `null`. A failed refresh can leave the previous report visible. Read `update.state` and the observation timestamps before treating a flag as current. Some faults suppress a status reply entirely. Check the printer panel in that case. [Zebra ZPL host-status reference](https://docs.zebra.com/us/en/printers/software/zpl-pg/c-zpl-zpl-commands/r-zpl-hs.html)

## Bundled Zebra references

| Printer family | Reference |
| --- | --- |
| GX420d and GX430d desktop printers | [GX420d / GX430d user guide (PDF)](gx420d-gx430d-ug-en.pdf) |
| ZD620 and ZD420 four-inch desktop printers | [ZD620 / ZD420 Link-OS user guide (PDF)](zd620-zd420-ug-en.pdf) |
| QLn420 mobile printer | [QLn420 product overview (PDF)](qln420_zebra_manual.pdf) |

Use the manual for the exact hardware variant when selecting its print method, fitted interfaces or calibration procedure.
