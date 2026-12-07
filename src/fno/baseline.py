"""Small offline baseline model for the go/no-go question (stdlib only).

This is a logistic regression fitted on labelled forward returns, used only to
answer whether any predictable structure exists. It never enters the decision
path: no model picks strikes and no model changes the paper book.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

FEATURES = (
    "trend", "rsi", "macd", "macd_signal", "atr_pct", "volume_ratio",
    "dte", "breadth", "put_call_ratio", "oi_change",
)
OPTIONAL = ("breadth", "put_call_ratio", "oi_change")


@dataclass
class LogisticBaseline:
    """Standardised logistic regression with batch gradient descent."""

    weights: list[float]
    means: list[float]
    scales: list[float]

    @classmethod
    def fit(cls, vectors: list[list[float]], outcomes: list[int],
            *, epochs: int = 400, learning_rate: float = 0.1) -> "LogisticBaseline":
        if not vectors or len(vectors) != len(outcomes):
            raise ValueError("unconfigured: training data")
        n_features = len(vectors[0])
        if any(len(v) != n_features for v in vectors):
            raise ValueError("training vectors have different widths")
        means = [sum(row[i] for row in vectors) / len(vectors) for i in range(n_features)]
        scales = []
        for i in range(n_features):
            variance = sum((row[i] - means[i]) ** 2 for row in vectors) / len(vectors)
            scales.append(math.sqrt(variance) or 1.0)
        scaled = [[(row[i] - means[i]) / scales[i] for i in range(n_features)]
                  for row in vectors]
        weights = [0.0] * n_features
        for _ in range(epochs):
            gradients = [0.0] * n_features
            for row, target in zip(scaled, outcomes):
                score = sum(w * x for w, x in zip(weights, row))
                probability = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, score))))
                error = probability - target
                for i, value in enumerate(row):
                    gradients[i] += error * value
            weights = [w - learning_rate * g / len(vectors)
                       for w, g in zip(weights, gradients)]
        return cls(weights=weights, means=means, scales=scales)

    def predict(self, vector: list[float]) -> float:
        if len(vector) != len(self.weights):
            raise ValueError("feature width mismatch")
        score = sum(
            w * (value - mean) / scale
            for w, value, mean, scale in zip(self.weights, vector, self.means, self.scales)
        )
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, score))))


def vectorize(features: dict[str, Any]) -> list[float] | None:
    """Fixed-width vector; None means a required feature was unreadable."""
    values: list[float] = []
    for name in FEATURES:
        value = features.get(name)
        if name == "trend":
            if value not in ("up", "down", "sideways"):
                return None
            values.append(1.0 if value == "up" else -1.0 if value == "down" else 0.0)
            continue
        if value is None:
            if name in OPTIONAL:
                values.append(0.0)
                continue
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        values.append(number)
    return values
