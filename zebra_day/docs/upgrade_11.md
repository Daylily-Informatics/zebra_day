# Upgrade to Zebra Day 11

Existing services can keep their deployment while administrators prepare the new settings. Installing the Python client changes the calling environment only. A deployment owner selects the service release, grants, registry and network access separately.

## Python dependencies

Zebra Day 11 targets Python 3.12 or later, TapDB 15.0.0, CLI Core 3.0.0 and daylily-auth-cognito 3.0.0 with its CLI and web components. Install the release as a unit. The CLI uses the new registry’s command policies and argument forwarding. Existing environments built against CLI Core 2 require an upgrade.

## Select one deployment

1. Choose the deployment code and the absolute path of its service YAML. For a source checkout, source the activation script with the deployment name. It sets `ZEBRA_DAY_DEPLOYMENT_CODE`. A server sets it explicitly. An active Conda environment alone cannot select a deployment. Clear inconsistent `DEPLOYMENT_CODE` and `LSMC_DEPLOYMENT_CODE` values.
2. Set `ZEBRA_DAY_CONFIG_PATH`. The CLI also accepts a root `--config` argument for a single invocation. Its selected file follows the command into a GUI process. The YAML field `service.deployment_code` must match the selected code.
3. For a new installation, use `zday config init` once. Supply absolute paths for `tapdb.config_path`, `tapdb.domain_registry_path` and `tapdb.prefix_ownership_registry_path`. The template leaves these fields blank. Use the namespace, schema, tenant policy and database provisioned by the deployment owner. Existing services should edit their own configuration in place.
4. Follow [Fleet setup](fleet_setup.md) to register the lab, assign the existing identities, install the registry definitions and provide site monitoring settings. Keep the existing printer EUIDs, records and history. A simulated fleet requires a separate worker and database.

```bash
source "$ZEBRA_SOURCE/activate" "$DEPLOYMENT_CODE"
export ZEBRA_DAY_CONFIG_PATH="$SERVICE_YAML"
zday config path
zday info
```

`ZEBRA_SOURCE` and `SERVICE_YAML` are absolute paths supplied by the deployment owner. The GUI administrator and CLI operator can compare the installed package, build tag and commit, configured port, TapDB namespace, schema, authentication mode and installed dependency versions. The build tag is supplied at build or deployment time. Package pins describe the application’s declared requirements.

## Existing integrations

| Action | Version 11 behavior |
| --- | --- |
| Discover devices | A lab can select named subsets of its approved addresses. The original address list remains authoritative. [Network example](fleet_setup.md#manage-several-networks-in-one-lab) |
| Read status | `printer list` reads stored fleet observations. Add `--live` to request an update within the site's rate limit. A timeout changes the attempt status and retains the last good reading. |
| Parse status | Use `observation.flags`, `observation.observed_at`, `observation.last_attempt`, `observation.next` and `update.state` for a live request. Consumers of `live_status` or the old `online` boolean must switch to this representation. |
| Copy a label | Supply the displayed public revision on import. Activation is lab-specific and needs an explicit grant. An update to the public file leaves each saved edition unchanged. |
| Print | Keep the same request UUID while reconciling one operation. A failure to read or retain a required observation before dispatch produces `not_sent` when the job store accepts the receipt. A pending or missing receipt requires reconciliation. Never automatically send another label. |
| Export recovery cards | Configure `ZEBRA_DAY_PUBLIC_BASE_URL` with the origin operators can open. Both PDF routes return HTTP 503 for missing, invalid or loopback origins. No printer query is needed to generate a card. |
| Forward CLI commands | TapDB and daycog inherit the terminal’s stdout and stderr. The wrapper returns the child’s exit status. Place Zebra options first. Use `--` before child-only flags when the child command begins with an option. |

### Child commands

The TapDB wrapper carries the configured database, client and any supplied attribution into its child process. For a single daycog command, pass its own `--config` first after the separator. For Cognito administration across commands, set `ZEBRA_DAY_DAYCOG_CONFIG_PATH` to one absolute daycog YAML file. Its pool, client, region and domain must describe the intended deployment. User administration also needs an explicit named AWS profile in that file. Keep the Zebra and daycog configuration files separate.

```bash
zday --config "$SERVICE_YAML" tapdb db -- status
zday cognito daycog -- --help
```

### First label from the command line

Use an explicit CLI attribution file matching a lab grant. List the public catalogue, choose the correct artwork and size, and copy the selected revision. This example saves a draft. The final command is a separate action for someone with activation permission. Supply the edition ID returned by the import.

```bash
zday template public
zday --attribution "$ACTOR_FILE" template import-public tube-id --revision 1 --lab "$LAB_CODE"
zday --attribution "$ACTOR_FILE" template activate "$EDITION_ID" --lab "$LAB_CODE"
```

A successful activation pins the private edition in this lab. A site using the existing named library must still complete its [migration](fleet_setup.md#move-existing-designs) before named jobs resolve private editions. For the GUI, follow [Design and activate a label](zebra_day_ui_guide.md#design-and-activate-a-label).

## Dispatch and recovery

```mermaid
flowchart TD
    A[Claim request UUID] --> B{Existing claim?}
    B -->|Yes| C[Return the retained receipt]
    B -->|No| D[Read identity and save required observation]
    D -->|Failure before send| E[Record not_sent]
    D -->|Ready| F[Send label]
    F -->|Socket accepted all copies| G[Record submitted]
    F -->|Interrupted| H[Record dispatch_unknown]
    E -->|Receipt store unavailable| I[Reconcile the original request]
    G -->|Receipt store unavailable| I
    H --> I
```

See [Print receipts and retries](programatic_guide.md#print-receipts-and-retries) for the API. A completed socket write establishes dispatch. The operator checks the physical output.
