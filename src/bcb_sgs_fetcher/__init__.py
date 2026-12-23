"""Public API for ``bcb_sgs_fetcher``."""

from importlib.metadata import PackageNotFoundError, version

from quantilica.core.logging import get_logger

logger = get_logger(__name__)

try:
    __version__ = version("bcb-sgs-fetcher")
except PackageNotFoundError:
    __version__ = "0.0.0"

from . import bulk, storage  # noqa: E402  re-exported for convenience
from .bulk import (  # noqa: E402
    extract_ids_from_data_dir,
    extract_series_freq_map_from_data_dir,
    fetch_arvore_grupos,
    fetch_data_bulk,
    fetch_metadata_bulk,
    fetch_series_desativadas,
)
from .data import (  # noqa: E402
    API_BASE_URL,
    SeriesPoints,
    SgsDataClient,
    fetch_series_data,
    get_daily_series,
    get_url,
)
from .models import (  # noqa: E402
    ArvoreGrupoLink,
    DescriptionField,
    DisseminationField,
    GrupoLink,
    GrupoSeriesRow,
    MethodologyField,
    ProviderField,
    SeriesMetadataBasic,
    SeriesMetadataFull,
    SeriesPoint,
    ThemeNode,
)
from .reader.arvore_grupos import (  # noqa: E402
    extract_arvore_grupos,
    extract_grupo_links,
    extract_theme_nodes,
)
from .reader.metadata import (  # noqa: E402
    parse_metadata_basic,
    parse_metadata_full,
)
from .reader.table_utils import (  # noqa: E402
    extract_table_data,
    get_n_pages,
)
from .scraper import (  # noqa: E402
    BASE_URL,
    LOCALIZAR_SERIES_URL,
    METADADOS_BASICOS_URL,
    METADADOS_FULL_URL,
    SESSION_EXPIRED_MARKERS,
    ScraperClient,
    SessionExpiredError,
    looks_like_session_expired,
    validate_metadata_iframe,
)

__all__ = [
    "__version__",
    "API_BASE_URL",
    "ArvoreGrupoLink",
    "bulk",
    "extract_ids_from_data_dir",
    "extract_series_freq_map_from_data_dir",
    "fetch_arvore_grupos",
    "fetch_data_bulk",
    "fetch_metadata_bulk",
    "fetch_series_desativadas",
    "BASE_URL",
    "DescriptionField",
    "DisseminationField",
    "GrupoLink",
    "GrupoSeriesRow",
    "LOCALIZAR_SERIES_URL",
    "METADADOS_BASICOS_URL",
    "METADADOS_FULL_URL",
    "MethodologyField",
    "ProviderField",
    "ScraperClient",
    "SESSION_EXPIRED_MARKERS",
    "SeriesMetadataBasic",
    "SeriesMetadataFull",
    "SeriesPoint",
    "SeriesPoints",
    "SessionExpiredError",
    "SgsDataClient",
    "ThemeNode",
    "extract_arvore_grupos",
    "extract_grupo_links",
    "extract_table_data",
    "extract_theme_nodes",
    "fetch_series_data",
    "get_daily_series",
    "get_n_pages",
    "get_url",
    "logger",
    "looks_like_session_expired",
    "parse_metadata_basic",
    "parse_metadata_full",
    "storage",
    "validate_metadata_iframe",
]
