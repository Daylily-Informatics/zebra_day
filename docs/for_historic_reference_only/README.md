# Historical design and implementation notes

These documents preserve earlier proposals, release reports and design discussions. For the operating contract shipped with this release, use the [current documentation index](../README.md).

| Historical document | Context |
| --- | --- |
| [DynamoDB configuration proposal](AWS_DYNAMO_CONFIG_PLAN.md) | Proposed shared storage backend. The supported service stores fleet state in TapDB. |
| [HTTPS implementation report](HTTPS_BY_DEFAULT_CHANGES.md) | Earlier local certificate behavior. The current [operations guide](../../zebra_day/docs/hosted_operations.md) covers local certificates and hosted TLS termination. |
| [Modernization report](MODERNIZE.md) | Early packaging, CLI, rendering and simulator changes. |
| [Major refactor design](major_refactor.md) | Earlier service architecture and proposed interfaces. |
| [TapDB startup validation plan](refac_plan.md) | Historical local and staging validation scenarios. |
| [TapDB migration plan](tapdb_hard_migration_plan.md) | Storage transition and earlier API examples. |
| [Access logging and agent-access gap](20260604T110700Z_access_logging_ai_agent_gap.md) | June 2026 source status and a separate nonproduction acceptance exercise. |
| [Identifier design notes](uid_screed_light.md) | Early design essay. Current integrations use identifiers exactly as returned by their owning service. |
