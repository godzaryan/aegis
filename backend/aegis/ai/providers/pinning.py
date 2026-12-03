"""Pinned hardware presets and SHA-256 verification for local binaries and models."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


class IntegrityError(RuntimeError):
    """Raised when a pinned inference binary or GGUF checksum mismatches."""


@dataclass(frozen=True)
class HardwareProfile:
    """Validated context and KV-cache budget tuned to real team PCs."""

    name: str
    model_id: str
    quantization: str
    num_ctx: int
    kv_cache_type: str
    gpu_layers: int
    max_output_tokens: int


PRESET_RTX3050TI_4GB = HardwareProfile(
    name="rtx3050ti_4gb",
    model_id="qwen3-4b-instruct-2507",
    quantization="Q4_K_M",
    num_ctx=4096,
    kv_cache_type="q8_0",
    gpu_layers=99,
    max_output_tokens=1024,
)

PRESET_I3_8GB_CPU = HardwareProfile(
    name="i3_8gb_cpu",
    model_id="qwen3-1.7b",
    quantization="Q4_K_M",
    num_ctx=2048,
    kv_cache_type="q8_0",
    gpu_layers=0,
    max_output_tokens=768,
)


def compute_file_sha256(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Compute lowercase SHA-256 hex digest without loading multi-GB GGUFs into RAM."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def verify_pinned_sha256(path: Path, expected_sha256: str) -> str:
    """Verify local inference binary or GGUF matches pinned SHA-256 digest."""
    if not path.is_file():
        raise IntegrityError(f"Pinned artifact missing: {path}")
    actual = compute_file_sha256(path)
    expected = expected_sha256.strip().lower()
    if actual != expected:
        raise IntegrityError(f"Checksum mismatch for {path}: expected {expected}, got {actual}")
    return actual
