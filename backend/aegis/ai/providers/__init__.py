"""Local model provider interfaces and implementations."""

from aegis.ai.providers.base import (
    EndpointSecurityError,
    ModelCancelledError,
    ModelProvider,
    ModelSchemaError,
    ModelTimeoutError,
    ProviderConnectionError,
    ProviderError,
    ProviderHTTPError,
    parse_structured_output,
    validate_loopback_url,
)
from aegis.ai.providers.fake import FakeModelProvider
from aegis.ai.providers.llamacpp import LlamaCppProvider
from aegis.ai.providers.ollama import OllamaProvider
from aegis.ai.providers.pinning import (
    PRESET_I3_8GB_CPU,
    PRESET_RTX3050TI_4GB,
    HardwareProfile,
    IntegrityError,
    compute_file_sha256,
    verify_pinned_sha256,
)

__all__ = [
    "PRESET_I3_8GB_CPU",
    "PRESET_RTX3050TI_4GB",
    "EndpointSecurityError",
    "FakeModelProvider",
    "HardwareProfile",
    "IntegrityError",
    "LlamaCppProvider",
    "ModelCancelledError",
    "ModelProvider",
    "ModelSchemaError",
    "ModelTimeoutError",
    "OllamaProvider",
    "ProviderConnectionError",
    "ProviderError",
    "ProviderHTTPError",
    "compute_file_sha256",
    "parse_structured_output",
    "validate_loopback_url",
    "verify_pinned_sha256",
]
