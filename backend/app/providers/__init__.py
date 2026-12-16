"""Pluggable A-share DataProvider adapters and priority failover router."""

from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.router import DataRouter, ProviderUnavailableError

__all__ = ["BaseDataProvider", "DataRouter", "ProviderProbeResult", "ProviderUnavailableError"]
