"""Pick the adapter (and probe) for a city."""

from gta6fx.config.registry import AdapterKind
from gta6fx.ingest.arcgis import ArcGisAdapter
from gta6fx.ingest.http import HttpClient
from gta6fx.ingest.socrata import SocrataAdapter
from gta6fx.ingest.sql_portals import CartoAdapter, CkanAdapter

type PortalAdapter = SocrataAdapter | ArcGisAdapter | CkanAdapter | CartoAdapter


class AdapterRegistry:
    """One adapter instance per portal type, sharing a single polite HTTP client."""

    def __init__(self, http: HttpClient, *, socrata_app_token: str | None = None) -> None:
        self._adapters: dict[str, PortalAdapter] = {
            "socrata": SocrataAdapter(http, app_token=socrata_app_token),
            "arcgis": ArcGisAdapter(http),
            "ckan": CkanAdapter(http),
            "carto": CartoAdapter(http),
        }

    def for_kind(self, kind: AdapterKind) -> PortalAdapter:
        return self._adapters[kind]
