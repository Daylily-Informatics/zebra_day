# Zebra Day operator guide

Choose your organization, site and lab. The selected lab determines which designs you can activate, which printers you can use and whose jobs appear in history. Change labs before entering label data. The account menu contains configuration, administration and sign-out.

For a short walkthrough, see [Choose a label and review the preview](label_preview.md)
and [Read a print receipt](print_receipts.md). Kahlo also offers these two
guides in its documentation hub when Zebra Day is connected.

## Find a usable printer

**Overview** and **Fleet** show the selected lab, the site or the organization. A shared printer counts once in each total. Filter by status or search by name, serial, ID, bench or model. Open **Details** for the last attempt, last good reading, home lab, printer identity and reported media.

| Display | Meaning and next step |
| --- | --- |
| Ready | The last complete report has no active fault and is within the site's freshness window. |
| Blocked | Review the listed device flags and correct the cause at the bench. |
| Unreachable | The latest attempt failed. A previous reading can still be visible. |
| Last read, Stale or Never read | Current readiness is unknown. Request a refresh. |
| Waiting | The site has used its current allowance. The collector can serve the queued request when eligible. |
| Draft | A manager reviews its identity before activation. |
| Identity conflict | Check the chassis sticker, saved serial and P2 before sending jobs or restoring settings. |

**Refresh status** reads registered printers. **Discovery** looks for new and moved devices. Neither action estimates remaining labels. Replacing a roll needs no scan. The [media and recovery guide](hardware_config_guide.md) explains feed length, sensing, calibration and saved configuration.

## Discover and register

1. Open **Discovery** and check the lab. Choose named networks and select **Scan selected networks**, or leave the selection empty and choose **Scan all approved targets**. Each address is contacted once. A reply can appear under multiple network names. Use the total for the unique count.
2. Review replies and registration outcomes separately. An unverified web response stays in review. A known serial at a new free address keeps its printer ID. Conflicting identities, address collisions and failures to save appear separately.
3. Edit the names and bench locations of verified drafts. Select one or several and choose **Activate selected**. Review each result. Activation makes a printer eligible for printing.
4. Use **Fleet → Details → Share with a lab** to grant or revoke another lab's access. Physical configuration stays with the home lab. To print from another lab, select that lab and use its own active label.
5. Home managers can open **Identity & recovery** to read the device, compare settings, capture a baseline, or download one recovery card. **Download lab cards** produces the entire selected lab's PDF from saved records.

**Transfer home lab** moves a printer permanently within one organization. You need management rights in both labs. Select **Fleet → Details → Transfer home lab**, review the serial and printer ID, then choose the new home. The printer keeps its ID, history and saved configurations. The transfer clears former sharing grants, bench and label choices. Rediscover in the destination if its configured targets do not include the old address. Set the new bench and label defaults before use.

## Recover a missing receipt

The print desk keeps the request ID for an uncertain send across reloads in that tab. Choose **Open receipt** or **View lab jobs** and inspect the printer. **Reviewed · Start a separate job** clears the local notice. It never sends a label. Start another job only when you intend another dispatch.

Metadata edits, calibration and restore also keep the operation ID. Check the actual printer before clearing a pending notice. Reloading the page never retries an operation.

## Explore without office printers

In a registered lab with view and simulation access, open **Discovery → Simulated printers**. This uses a [separate worker](fleet_setup.md#isolated-simulation). The worker creates no TapDB records, issues no EUIDs and sends no physical print jobs. A failed live scan never switches to simulation.

1. Choose **Mixed fleet**, then **Start printers** and **Scan**. Two printers should reply, one reporting media out. The third stays silent. The scan creates temporary drafts. Each identified device gets a **Session handle**.
2. Activate one or both drafts. Edit the silent device to make it ready. Select **Move IP** for a known printer and scan again. The moved device keeps its handle within this session. The newly reachable one gets a draft.
3. Open **Actions** to read a device, set its virtual P2 marker to its own handle, clear its metadata or copy another device’s handle to try a conflict. Compare the **Session handle** and **P2 marker** columns. The **Reused address** scenario changes the first chassis between scans.
4. On a responding active device, choose **Actions → Preview public example**. Choose **Capture in simulation** to keep its ZPL, public revision and device handle in the running session. To preview an active private design, use a lab where you have view and print access. Enter synthetic values only. Preview again if the active version changes.
5. Choose **Actions → Capture settings for this session**. Change the sensor or thermal settings, then choose **Compare and restore**. Select the earlier capture and review the differences. **Restore virtual settings** applies supported changes to this device. Width and feed length are readings.
6. Reload the page and reopen **Simulated printers** with the same account and lab to continue a running session. Closing a tab does not stop the worker. **Stop session** closes that session’s listeners and discards its devices, drafts, handles, settings snapshots and captures. A worker restart clears every session. Start a new session to begin again.

The [simulation API](programatic_guide.md#simulate-printers) supports the same actions. Virtual handles cannot be used with the live print or recovery APIs.

## Design and activate a label

1. Open **Labels**. An empty private library opens the public examples for designers and activators. Choose the correct physical size. Use a separate design for each size.
2. Choose **Preview & import**. Check the sample rendering, printhead density in dots/mm, embedded images, revision and license. Review any renderer omissions. **Packaged ZPL** identifies additional source files whose dimensions, density or external resources need owner review.
3. Choose **Save private copy**. A designer can leave a draft. Only someone with activation permission for this lab can check **Activate** or select **Versions → Activate here**. A lab still using named templates must complete its own library migration before versioned printing.
4. Later public changes leave this private edition intact. To take an update, compare the private and public versions, import a new edition and activate it in the intended lab. If the source revision changed while the dialog was open, reopen Labels and review the new preview.

**New design** opens the visual editor. Set a name, dimensions in millimeters and target head density. Place text, Code 128, QR, lines, boxes and embedded PNG images. Drag an object or enter its position, width and height. Select a layer to align, copy or remove it. Use braces for named fields, for example `{uid_barcode}`. Sample values are for the designer and must be safe to share.

The canvas shows a layout guide. Barcode stripes and QR markers there are placeholders. **Preview** renders ZPL, lists omitted commands and offers a PNG download. Check physical sizing and barcode readability on the intended hardware before relying on a new design.

* **ZPL source** converts the current draft into editable fixed-dot commands. You can start directly in ZPL with a blank canvas. In a converted draft, **Visual layout** brings edits to generated field origins and text back to the canvas. Other commands stay in the source editor. Saving in ZPL mode preserves the complete source as a fixed-dot design.
* **Copy to size** creates an independent design. Position objects for the new dimensions. Zebra Day never auto-shrinks a template to another stock size.
* **Save version** adds an immutable private revision. **Versions → Activate here** switches this lab only, including rollback to a previous revision. **Lab access** grants or revokes use of the shared design.
* **Contribute** opens the export for review. Remove any identifiers and private text, including embedded images, before submitting an example. Sample field values are replaced. Downloading the JSON sends nothing to a public repository.

## Print and recover a request

Choose **Print**, an active printer, a label, field values and copy count. Select **Preview job** and inspect the source, size and version. Any edit requires a fresh preview. Use **Send to printer** once. A switched version or changed destination requires another preview.

**Jobs** shows the original request ID and outcome. A sent job means the socket write succeeded. A pending or uncertain job may already have reached the printer. Inspect the output and receipt before deciding to print again. Never replay a batch just because one job is uncertain.

See the [HTTP and Python guide](programatic_guide.md) and [fleet deployment guide](fleet_setup.md).
