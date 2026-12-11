# Zebra Day documentation

Version 10.1.9 updates the operating guides for the printer behavior shipped in 10.1.8. It documents hosted delivery, fleet persistence, live device queries and job recovery, and includes the model references linked by the hardware guide.

| Guide | Use it for |
| --- | --- |
| [Running Zebra Day](../zebra_day/docs/hosted_operations.md) | Service topology, deployment configuration, private printer routing, redeployment and the CLI |
| [Operator’s guide](../zebra_day/docs/zebra_day_ui_guide.md) | Lab setup, discovery, printer selection, templates and one-copy printing |
| [Python and HTTP API](../zebra_day/docs/programatic_guide.md) | Issued identifiers, live endpoints, revisions, request replay and the difference between hosted and direct printing |
| [Printer and media setup](../zebra_day/docs/hardware_config_guide.md) | Network and media setup, status interpretation and bundled model manuals |
| [Local Cognito browser suite](../tests/e2e/README.md) | Scope and setup of the repository’s separate Cognito browser fixtures |

The four product guides ship in the Python package. For the interactive schema of a configured service, open its Swagger UI at `/docs` or ReDoc at `/redoc` with the required access.

Earlier migration proposals and implementation reports retain their original context in the [historical archive](for_historic_reference_only/README.md).
