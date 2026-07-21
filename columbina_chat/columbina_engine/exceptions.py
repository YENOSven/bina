from __future__ import annotations


class ColumbinaEngineError(Exception):
    """Base error for the local Columbina engine."""


class ModelFileNotFoundError(ColumbinaEngineError):
    """Raised when the configured GGUF model path does not exist."""


class LocalModelLoadError(ColumbinaEngineError):
    """Raised when llama.cpp cannot load the local GGUF model."""


class LocalModelGenerationError(ColumbinaEngineError):
    """Raised when local generation fails or returns malformed output."""


class HistoryValidationError(ColumbinaEngineError):
    """Raised when caller-provided conversation history is invalid."""
