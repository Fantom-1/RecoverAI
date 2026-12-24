"""Framework-neutral explicit observation, backed by the adapter lifecycle."""
from .adapters import adapter_session

# Preserve the original context-manager function as the public manual entry point.
observe = adapter_session
