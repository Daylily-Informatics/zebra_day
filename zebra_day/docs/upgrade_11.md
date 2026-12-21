# Upgrade to Zebra Day 11

Existing services can keep their deployment while administrators prepare the new settings. Installing the Python client changes the calling environment only. A deployment owner selects the service release, grants, registry and network access separately.

## Python dependencies

Zebra Day 11 requires Python 3.12 or later. Install the release as a unit. Admin and `zday info` show the installed versions alongside the declared pins.

| Package requirement | Role in Zebra Day |
| --- | --- |
| `cli-core-yo==3.0.3` | Command registration, configuration selection and child argument forwarding |
| `meridian-euid==2.1.0` | Identifier library shared with TapDB. The Meridian 2 wire specification remains 2.0.0. |
| `daylily-auth-cognito[web,cli]==4.1.0` | Browser sign-in, daycog configuration and CLI administration. The CLI extra requires CLI Core 3.0.3. |
| [Semantic TapDB](https://github.com/Daylily-Informatics/daylily-tapdb/tree/db6daaeb3245e4e20983ddfd623f9b5ec7dc69dd) | Fleet records, issuance profiles, lineage and receipts |

Upgrading the Meridian package leaves saved identifiers and printer P2 values unchanged. TapDB continues to own issuance. The [Cognito 4 migration guide](https://github.com/Daylily-Informatics/daylily-auth-cognito/blob/4.1.0/MIGRATING_TO_4_0_0.md) requires a fresh sign-in when leaving the 2.x browser session format.

## Select the semantic TapDB target

Move the existing fleet database with its owner and tenant policy before selecting
the new target. Keep the same registered printers, print receipts, issuance profile
and observation grants. Give the web service and simulation worker **separate
databases and separate logins**. The worker rejects a shared database or
login. Keep its nonproduction configuration isolated from the live fleet
and connect the two roles through their private Unix socket. Switching the
viewer alone requires no printer operations.

### Meridian 2 issuance

Select the approved version 2 canonical profile in `meta.issuance_profile` for
new allocations. Both profiles use specification `2.0.0` and issuer `zebra-day`.

| Role | Site | Generic / template / lineage | Registry revision |
| --- | --- | --- | --- |
| DAY web | M | ZG / ZX / ZE | `31a796b44bbd9b767eea81edb41dc71e521e5556` |
| Isolated simulator | M | ZGX / ZTX / ZEX | Separate owner-assigned test revision |

Database scope and issuance site are independent. Keep the web database
in domain M and the simulator database in domain Z. Both issue new IDs
at site M. Preserve every existing identifier and the next sequence position
for each role. Use PostgreSQL 18.6 client tools for the transition.

Keep the web production grant and its existing registry. Mount the approved
simulator policy and prefix registry read-only at
`/app/zebra_day/etc/domain_code_registry.json` and
`/app/zebra_day/etc/prefix_ownership_registry.json` in the worker.
Its explicit configuration must carry the separate M assignment, LSMC
test authorization and the owner's approved tokens for ZGX, ZTX and ZEX.
Keep the worker stopped until these are assigned. The packaged Z fixtures
describe historical state only. They cannot authorize new issuance.

After the database owner completes the TapDB issuance transition,
`zday tapdb prepare-templates` requests `--skip-existing`. New DAY template
definitions declare ZG and new simulator definitions declare ZGX. Stored
template roots, issued identifiers, printer P2 values and receipts retain
their original bindings.

Set these fields in the service's explicit TapDB v4 configuration while preserving
the other fields in each section.

```yaml
target:
  execution:
    processes: 1
    workers: 4
    total_pool_size: 4
admin:
  db_pool_size: 4
  db_max_overflow: 0
```

The fleet repository passes the selected execution settings to TapDB and allows
no overflow. The embedded GUI and DAG reader use the admin pool. In Graph Explorer,
load a permitted graph and choose **Explore loaded lineage**. The viewer works
on that snapshot. Use the original explorer for a new query or a full record.
The existing authenticated [Kahlo publisher](fleet_setup.md#documentation-in-kahlo)
serves packaged text without reading printer state or submitting a job.

## Configure browser sign-in

Set `ZEBRA_DAY_PUBLIC_BASE_URL` to the registered HTTPS origin with no path or query. Set `ZEBRA_DAY_SESSION_SECRET` to a dedicated secret with at least 32 random bytes. Keep it stable across workers of that deployment. Use separate keys for separate deployments. Restart in-flight sign-ins and sign in again after this upgrade.

| Authentication mode | Configuration and state |
| --- | --- |
| Hosted `external_broker` | Target LSMC Login **4.12.2** and Login GUI **4.12.1**. Dayhoff pins each independently. Configure service ID `zebra-day`, login URL, callback URL, handoff exchange URL and service credential. Remove the obsolete broker logout URL. The registered callback must equal the public origin followed by `/auth/lsmc/callback`. Login consumes the one-use handoff. Zebra checks state, destination, user, roles and a bound staff child before issuing its cookie. |
| Direct `cognito` | Supply region, pool, client ID and the bare Cognito host. Register the origin with `/auth/callback` for sign-in and `/login` for sign-out. All workers must share the same local, writable Zebra state directory on one host. SQLite holds the five-minute PKCE verifier, nonce and return path there. A callback consumes the transaction once. Hosted broker sign-in does not open this file. |

The browser receives a secure, HTTP-only, host-scoped cookie with a signed identity, expiry, email, display name, groups and roles. Signed values are readable. Provider tokens and service credentials stay out of the cookie. Zebra applies the current lab grants on each request. A session lasts at most 12 hours. A [hosted operator session](hosted_operations.md#operator-sessions) expires no later than its Login child. Logout revokes that child, including any cookie copies. Direct Cognito sessions expire with the earlier verified token. Direct logout clears the browser cookie. A copied direct cookie can remain valid until expiry or signing-key rotation.

**Admin** and `zday info` display the Login integration targets. They do not query either remote service for its running version.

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

## TapDB ownership and upgrade

A package upgrade leaves the database, assignment registry and printer identifiers alone. Migrate each existing database separately through its approved TapDB operator. Keep the original tenant policy, historical identifiers and issuance profile. An issuance transition needs its own TapDB review and receipt. Pass the exact printer EUID as issued, including when a device reports it in P2. Neither a site prefix nor a printer address grants access.

For an existing target, point the Zebra YAML at the operator-provided TapDB configuration. The runtime uses the selected credential policy, CA file and database signing port for Aurora. The web process releases its fleet and embedded TapDB connections on shutdown.

### New local database only

Use `zday tapdb init-local` once to create a new local TapDB configuration. The local operator supplies the approved profile, runtime and operator accounts, tenant and global claim policy. The example assumes a tenant-scoped runtime without global claims and local PostgreSQL authentication. Supply `--governance-authorization-json` when required by the registry. For other credential models, use the native TapDB configuration command. Local bootstrap consumes that file without rewriting it.

```bash
zday --attribution "$ACTOR_FILE" tapdb init-local \
  --issuance-profile-json "$ISSUANCE_PROFILE" \
  --governance-authorization-json "$GOVERNANCE_AUTHORIZATION" \
  --runtime-user "$RUNTIME_USER" --operator-user "$OPERATOR_USER" \
  --tenant-id "$TENANT_ID" --no-allow-global-claims
zday --attribution "$ACTOR_FILE" tapdb bootstrap local --no-gui
zday --attribution "$ACTOR_FILE" tapdb prepare-templates
```

Use the operator's real values for the variables above. `ACTOR_FILE` names an absolute path to the attribution file. `ISSUANCE_PROFILE` and `GOVERNANCE_AUTHORIZATION` contain the approved JSON objects. Provision a simulator independently. Keep its database and credentials separate from the live fleet.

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

The TapDB wrapper carries the configured database, client and any supplied attribution into its child process. For a single daycog command, pass its own `--config` first after the separator. For Cognito administration across commands, set `ZEBRA_DAY_DAYCOG_CONFIG_PATH` to one absolute daycog YAML file. Its pool, client, region and domain must describe the intended deployment. User administration also needs an explicit named AWS profile in that file. Keep the Zebra and daycog configuration files separate. For `zday cognito bind`, set `ZEBRA_DAY_PUBLIC_BASE_URL` to the registered HTTPS origin. The command prints your callback and logout URLs without changing Cognito.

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
