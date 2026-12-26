"""DSH MCP development package."""
from importlib.metadata import PackageNotFoundError, version as _distribution_version

# Single source of truth for the package and bundled plugin versions.
FALLBACK_VERSION = "2.1.0rc10"

try:
    __version__ = _distribution_version("dsh-mcp")
except PackageNotFoundError:  # source checkout without installed metadata
    __version__ = FALLBACK_VERSION

PLUGIN_VERSION = "0.9.0"
