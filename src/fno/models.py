"""Phase 4 model interface.

A DecisionModel interface that logs every input, output and latency.
Ships with a NullModel provider (always NO_TRADE).
Other models (LogisticBaseline, free-tier AI) can be added later.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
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


class OllamaShadowModel(DecisionModel):
    """Advisory-only challenger against the local Ollama `/v1/systemone` endpoint.

    It never enters the decision path: the caller records its opinion beside the
    signal and ignores it when choosing or sizing a contract. No OLLAMA_BASE_URL
    means the adapter is skipped; a broken endpoint records an unavailable note
    rather than an opinion. Every call, successful or not, is logged.
    """

    def __init__(self, base_url: str | None = None, model: str | None = None):
        self.base_url = (base_url or os.environ.get("OLLAMA_BASE_URL", "")).rstrip("/")
        self.model = model or os.environ.get("OLLAMA_MODEL", "tev1")

    @property
    def model_name(self) -> str:
        return "ollama-shadow"

    @property
    def model_version(self) -> str:
        return self.model

    def predict(self, request: DecisionRequest) -> DecisionResponse:
        call_id = str(uuid.uuid4())
        start = time.perf_counter()
        metadata: dict[str, Any] = {"model": self.model, "advisory_only": True, "ok": False}
        decision, confidence = "NO_TRADE", 0.0
        try:
            if not self.base_url:
                raise RuntimeError("OLLAMA_BASE_URL is not configured")
            body = json.dumps({
                "model": self.model,
                "session_date": request.session_date,
                "features": request.features,
                "contract": request.contract,
                "config_version": request.config_version,
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base_url}/v1/systemone", data=body,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("advisory response is not an object")
            answer = str(payload.get("decision", "")).upper()
            if answer not in ("TAKE", "NO_TRADE"):
                raise ValueError("advisory response has no valid decision")
            score = payload.get("confidence")
            if isinstance(score, bool) or not isinstance(score, (int, float)):
                raise ValueError("advisory response has no valid confidence")
            if not 0.0 <= float(score) <= 1.0:
                raise ValueError("advisory confidence is outside [0, 1]")
            decision, confidence = answer, float(score)
            metadata["ok"] = True
        except Exception as exc:  # an opinion we could not get is not an opinion
            metadata["reason"] = f"{type(exc).__name__}: {exc}"
        response = DecisionResponse(
            call_id=call_id,
            probabilities={"TAKE": confidence if decision == "TAKE" else 1.0 - confidence,
                           "NO_TRADE": 1.0 - confidence if decision == "TAKE" else confidence},
            decision=decision,
            confidence=confidence,
            metadata=metadata,
        )
        self._log_call(self._make_call_record(request, response,
                                              (time.perf_counter() - start) * 1000))
        return response


def shadow_advisory(request: DecisionRequest) -> dict[str, Any] | None:
    """The advisory record for signals.json, or None when no endpoint is set.

    Deliberately not a number in `model_confidence`: that field is for calibrated
    probabilities from a model in the decision path, and a shadow opinion is
    neither. The note on the record says so where a reader will see it.
    """
    if not os.environ.get("OLLAMA_BASE_URL"):
        return None
    result = OllamaShadowModel().predict(request)
    ok = result.metadata.get("ok", False)
    return {
        "model": result.metadata.get("model"),
        "state": "advisory" if ok else "unavailable",
        "decision": result.decision if ok else None,
        "confidence": result.confidence if ok else None,
        "reason": result.metadata.get("reason"),
        "note": "Advisory only — not calibrated, never used to place or size a trade.",
    }


# Placeholder for future models:
# - LogisticBaseline: trained offline, sklearn artifact loaded on CPU
#
# All future models must:
# 1. Implement DecisionModel interface
# 2. Log calls via _log_call
# 3. Fail closed on any error (return NO_TRADE with reason)


def get_model(model_name: str, **kwargs) -> DecisionModel:
    """Factory function to get a model by name."""
    models = {
        "null": NullModel,
        "ollama-shadow": OllamaShadowModel,
    }
    if model_name not in models:
        raise ValueError(f"Unknown model: {model_name}. Available: {list(models.keys())}")
    return models[model_name](**kwargs)