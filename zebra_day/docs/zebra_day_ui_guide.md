# Zebra Day operator’s guide

Sign in at your organization's hosted Zebra Day URL. Dayhoff uses its login broker for the browser session. **Printers**, **Templates**, **Print** and **Config** all use the deployment selected by that URL.

## Print one label

1. Open **Printers**, select the lab, and find the intended device. Each row shows a display name, issued printer EUID, address and saved status. Similar names can occur across labs.
2. Open **Print** and select the same lab and printer. Choose a template, fill in its barcode or text fields, and set **Copies** to **1**.
3. **Resolve** shows the selected printer and effective template. To see the layout, select an explicit template and choose **Download PNG**. The preview button sends the template and fields to the renderer. A printer's default alone does not identify a template to that button.
4. Choose **Print** once. The form submits a job to the hosted service, which sends ZPL to the selected printer.

**Print submitted** means the service completed the network write for every requested copy. The receipt includes the job EUID and request UUID. Physical output can be confirmed at the printer.

**Print dispatch pending** means the job exists and a final result has yet to be recorded. **Print outcome uncertain** or **Print outcome unknown** means the service or browser could not confirm the send. Follow the request link to read its receipt. Reloading the form retains that link. Choose **Start a new print** only when you intend to issue another print instruction, since the printer may already have received the first one. See the [API receipt and retry rules](programatic_guide.md#print-receipts-and-retries).

## Register a lab and its printers

1. In **Config**, use **Add Lab Code** to create the site code. Opening `/printers/{lab}` for an unknown lab also offers a creation form. An existing lab can be opened directly.
2. In the lab's **Printers** page, enter its printer network's first three IPv4 octets in **IP Stub**, without a trailing dot. Use the network assigned to the printers. The form's suggested value comes from the web service's local interface and may describe a different subnet.
3. Start **Scan**. The hosted service checks addresses 1 through 254 on TCP 9100 for ZPL identification (`~HI`). The optional HTTP port enables an additional device-identification method for an address that did not return ZPL identification. The progress view shows addresses checked and matches.
4. New discoveries are saved as `draft` printer records in that lab. Their initial display names can be IP addresses. Zebra Day records the observation and issues a printer EUID. A matching serial in the same lab keeps its original EUID and history when it moves to an available address. A conflicting serial or ambiguous registration stops reconciliation for that address. The native reply supplies the chassis model.
5. Use the printer metadata API to set the display name, location, intended status (for example `active`) or default label profile. Include the printer's observed record revision. The [API guide](programatic_guide.md#edit-a-printer-or-template) gives the request shape.

The fleet table shows saved records. To see whether a device replies now, use the live printer command from the routed runtime. Registration, a live device reply and a specific job's receipt answer different questions.

## Read loaded labels and recover a printer

Search the fleet by name, model, serial or issued ID and open the printer name. **Loaded labels** reads the device automatically and displays when its report was obtained. It also shows its configured action on head close. The service keeps the previous timestamp if it cannot read the printer.

Use **Save current configuration** after the device feeds and prints correctly. Later, choose a saved version and **Compare with printer**. **Restore saved settings** writes the supported settings to the matched chassis. **Calibrate loaded labels** runs a physical feed and sensor calibration on demand. On the lab page, **Download lab cards (PDF)** downloads one file with a page per registered printer, sorted by display name. **Recovery card (PDF)** in the list or **Download card (PDF)** on the individual printer page downloads that printer's page. The PDFs use the saved printer ID, serial, IP, available MACs, newest saved configuration and last recorded media reading. Each page includes the network recovery checklist and a QR link to the printer. These downloads also work while the printer is offline. **Print card** opens the browser's print dialog for the on-screen network checklist. A new spool of an existing label needs no scan or registration. [Printer and media setup](hardware_config_guide.md)

## Templates and previews

In **Templates**, open an existing shared template or enter a new name and its ZPL. Use **Preview PNG** to preview the supplied ZPL. Open an existing template before saving or deleting it so the form can send its current revision. If another editor changed the record, reopen it, review that change and reapply your edit.

A template holds the ZPL text. A label profile can refer to a template, and a printer can select a default profile. The Print form offers available template names and a **Use printer default** option. Barcode input and the **Alt** text fields affect output only when the template uses those fields.

For a plain text label, a template such as `^XA^FO10,14^A0N,24,14^FD{alt_a}^FS^XZ` prints the value entered in **Alt A**. This keeps the template reusable when the operator changes the text or selects another printer.

## Other service views

| View | Purpose |
| --- | --- |
| `/printers` and `/printers/{lab}` | All registered devices or the fleet for one lab |
| `/print?lab={lab}&printer_euid={printer_euid}` | Open the form with a known lab and issued printer EUID selected |
| `/config` | Deployment settings, TapDB configuration, lab inventory and lab creation |
| `/admin` | Administrative and observability links for authorized operators |
| `/tapdb` | Generic TapDB object views under the deployment's access policy |
| `/docs`, `/redoc` | The running service's interactive API references |
