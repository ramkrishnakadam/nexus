from __future__ import annotations

from ..connections import ConnectorType
from . import (alation, azure_devops, azure_eventhubs, azure_resources, azure_storage, databricks, dynatrace,
               github, grafana, lakebase, mongodb, neo4j_aura, powerbi, teradata)


def default_connectors() -> dict[str, ConnectorType]:
    """Add a connector: create a module with a CONNECTOR (fields + tools), then list it here."""
    mods = [azure_devops, databricks, github, dynatrace, azure_resources, azure_storage, azure_eventhubs,
            lakebase, alation, grafana, mongodb, neo4j_aura, powerbi, teradata]
    return {m.CONNECTOR.type: m.CONNECTOR for m in mods}
