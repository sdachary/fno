"""Phase 4 model interface.

A DecisionModel interface that logs every input, output and latency.
Ships with a NullModel provider (always NO_TRADE).
Other models (LogisticBaseline, free-tier AI) can be added later.
"""

from __future__ import annotations

import json
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ModelCall:
    """Record of a single model call for auditability."""
    call_id: str
    model_name: str
    input_hash: str
    input_shape: tuple
    output: dict[str, Any]
    latency_ms: float
    timestamp: float
    model_version: str


@dataclass
class DecisionRequest:
    """Input to a decision model."""
    features: dict[str, float]
    session_date: str
    contract: dict[str, Any]
    config_version: str


@dataclass
class DecisionResponse:
    """Output from a decision model."""
    call_id: str
    probabilities: dict[str, float]  # e.g., {"TAKE": 0.72, "NO_TRADE": 0.28}
    decision: str  # "TAKE" or "NO_TRADE"
    confidence: float
    metadata: dict[str, Any] = field(default_factory=dict)


class DecisionModel(ABC):
    """Abstract interface for decision models."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Unique name for this model."""
        pass

    @property
    @abstractmethod
    def model_version(self) -> str:
        """Version of this model."""
        pass

    @abstractmethod
    def predict(self, request: DecisionRequest) -> DecisionResponse:
        """Make a prediction. Logs the call."""
        pass

    def _log_call(self, call: ModelCall) -> None:
        """Log a model call to the JSONL file."""
        log_path = Path("logs/model_calls.jsonl")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps({
                "call_id": call.call_id,
                "model_name": call.model_name,
                "input_hash": call.input_hash,
                "input_shape": call.input_shape,
                "output": call.output,
                "latency_ms": call.latency_ms,
                "timestamp": call.timestamp,
                "model_version": call.model_version,
            }) + "\n")

    def _make_call_record(
        self,
        request: DecisionRequest,
        response: DecisionResponse,
        latency_ms: float,
    ) -> ModelCall:
        import hashlib
        input_json = json.dumps(request.features, sort_keys=True)
        input_hash = hashlib.sha256(input_json.encode()).hexdigest()[:16]
        return ModelCall(
            call_id=response.call_id,
            model_name=self.model_name,
            input_hash=input_hash,
            input_shape=(len(request.features),),
            output={"decision": response.decision, "confidence": response.confidence},
            latency_ms=latency_ms,
            timestamp=time.time(),
            model_version=self.model_version,
        )


class NullModel(DecisionModel):
    """Null provider — always returns NO_TRADE with zero confidence.

    Used when no model is configured or as a fallback.
    """

    @property
    def model_name(self) -> str:
        return "null"

    @property
    def model_version(self) -> str:
        return "1.0"

    def predict(self, request: DecisionRequest) -> DecisionResponse:
        call_id = str(uuid.uuid4())
        start = time.perf_counter()
        response = DecisionResponse(
            call_id=call_id,
            probabilities={"TAKE": 0.0, "NO_TRADE": 1.0},
            decision="NO_TRADE",
            confidence=0.0,
            metadata={"reason": "null_model"},
        )
        latency = (time.perf_counter() - start) * 1000
        self._log_call(self._make_call_record(request, response, latency))
        return response


# Placeholder for future models:
# - LogisticBaseline: trained offline, sklearn artifact loaded on CPU
# - FreeTierAIModel: calls free-tier AI API (OpenRouter, etc.) with fail-closed
# - JevModel: hosted API via gateway (when available)
#
# All future models must:
# 1. Implement DecisionModel interface
# 2. Log calls via _log_call
# 3. Fail closed on any error (return NO_TRADE with reason)


def get_model(model_name: str, **kwargs) -> DecisionModel:
    """Factory function to get a model by name."""
    models = {
        "null": NullModel,
    }
    if model_name not in models:
        raise ValueError(f"Unknown model: {model_name}. Available: {list(models.keys())}")
    return models[model_name](**kwargs)