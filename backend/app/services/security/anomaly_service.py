"""
Anomaly Detection Service - Identify suspicious attendance patterns
"""

import logging
import math
from typing import Any

logger = logging.getLogger(__name__)


class AnomalyService:
    @staticmethod
    def calculate_z_score(value: float, mean: float, std_dev: float) -> float:
        """Calculate Z-Score for a value"""
        if std_dev == 0:
            return 0.0
        return (value - mean) / std_dev

    @staticmethod
    async def detect_attendance_drop(
        current_rate: float, historical_rates: list[float]
    ) -> dict[str, Any]:
        """
        Detect sudden drop in attendance using Z-Score
        """
        if not historical_rates:
            return {"is_anomaly": False, "score": 0.0}

        mean = sum(historical_rates) / len(historical_rates)
        std_dev = math.sqrt(sum((x - mean) ** 2 for x in historical_rates) / len(historical_rates))

        z_score = AnomalyService.calculate_z_score(current_rate, mean, std_dev)

        # Threshold: -2.0 (2 standard deviations below mean)
        is_anomaly = float(z_score) < -2.0

        return {
            "current_rate": float(current_rate),
            "mean": round(float(mean), 2),
            "z_score": round(float(z_score), 2),
            "is_anomaly": bool(is_anomaly),
            "severity": "high" if z_score < -3.0 else "medium" if is_anomaly else "low",
        }

    @staticmethod
    async def analyze_fraud_patterns(
        student_id: str, events: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """
        Multi-dimensional fraud detection
        - Submit from different locations in short time
        - Trust score sudden drop
        - Device loyalty breach
        """
        alerts = []

        if not events or len(events) < 2:
            return alerts

        # 1. Impossible Travel / Spatial Anomaly
        # Sort by timestamp
        sorted_events = sorted(events, key=lambda x: x["timestamp"])
        for i in range(1, len(sorted_events)):
            e1 = sorted_events[i - 1]
            e2 = sorted_events[i]

            t1 = e1.get("timestamp")
            t2 = e2.get("timestamp")

            if t1 and t2:
                time_diff = (t2 - t1).total_seconds() / 60.0  # minutes
                if time_diff < 5 and e1.get("location_metadata") != e2.get("location_metadata"):
                    alerts.append(
                        {
                            "type": "impossible_travel",
                            "severity": "high",
                            "details": f"Submit from 2 locations within {round(float(time_diff), 1)} minutes",
                        }
                    )

        # 2. Trust Score Degradation
        trust_scores: list[float] = [float(e.get("trust_score", 0)) for e in events]
        if len(trust_scores) >= 3:
            recent_scores = trust_scores[-3:]
            historical_scores = trust_scores[:-3]

            recent_avg = sum(recent_scores) / len(recent_scores)
            historical_avg = (
                sum(historical_scores) / len(historical_scores) if historical_scores else 1.0
            )

            if recent_avg < historical_avg - 0.3:
                alerts.append(
                    {
                        "type": "trust_degradation",
                        "severity": "medium",
                        "details": f"Trust score dropped from {round(float(historical_avg), 2)} to {round(float(recent_avg), 2)}",
                    }
                )

        return alerts
