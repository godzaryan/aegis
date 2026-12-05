"""FastAPI backend server package (`feat/tanisha-backend`)."""

from aegis.api.app import app, create_app, get_default_bind_config
from aegis.api.dependencies import AegisContainer

__all__ = ["AegisContainer", "app", "create_app", "get_default_bind_config"]
