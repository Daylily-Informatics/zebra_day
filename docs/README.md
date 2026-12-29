# Zebra Day documentation

Start with the fleet and access guide when configuring a deployment. For an existing job, use the request guide to interpret the dispatch receipt. The operator guide also covers printer readings, saved configurations and recovery cards.

| Guide | Use it for |
| --- | --- |
| [Fleet setup](../zebra_day/docs/fleet_setup.md) | Lab grants, registry templates, monitoring and isolated simulation |
| [Follow a hosted print request](dayhoff-guide.md) | Preview, job identity, receipt states and lost responses |
| [Running Zebra Day](../zebra_day/docs/hosted_operations.md) | Service topology, deployment configuration, private printer routing, redeployment and the CLI |
| [Operator’s guide](../zebra_day/docs/zebra_day_ui_guide.md) | Lab setup, discovery, printer selection, templates and one-copy printing |
| [Python and HTTP API](../zebra_day/docs/programatic_guide.md) | Issued identifiers, live endpoints, revisions, request replay and the difference between hosted and direct printing |
| [Printer and media setup](../zebra_day/docs/hardware_config_guide.md) | Network and media setup, status interpretation and bundled model manuals |
| [Local Cognito browser suite](../tests/e2e/README.md) | Scope and setup of the repository’s separate Cognito browser fixtures |

The product guides under `zebra_day/docs` ship in the Python package. For the interactive schema of a configured service, open its Swagger UI at `/docs` or ReDoc at `/redoc` with the required access.

Earlier migration proposals and implementation reports retain their original context in the [historical archive](for_historic_reference_only/README.md).
