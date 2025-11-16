"""Utility functions for time and severity computation."""
import time
from typing import Tuple

import config


def now() -> float:
    """Get current time in seconds."""
    return time.time()


def compute_severity(level: str, count_1m: int, count_5m: int) -> Tuple[str, float]:
    """
    Compute severity based on error level and counts.
    
    Very simple scoring:
      - base on counts over 1m and 5m
      - boost if level is ERROR
    """
    base = count_5m

    if level.upper() == "ERROR":
        base *= 1.5
    elif level.upper() == "WARN":
        base *= 1.2

    if count_5m >= config.THRESH_CRITICAL or base >= config.THRESH_CRITICAL:
        return "critical", base
    if count_5m >= config.THRESH_HIGH or base >= config.THRESH_HIGH:
        return "high", base
    if count_5m >= config.THRESH_MEDIUM or base >= config.THRESH_MEDIUM:
        return "medium", base
    if count_5m >= config.THRESH_LOW:
        return "low", base
    return "none", base

