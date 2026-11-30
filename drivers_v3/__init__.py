#!/usr/bin/env python3
"""
ASPB v3.0 — Black-Box Shipping-App Driver Registry.

Register additional macOS community drivers (e.g., mpv, Infuse, Elmedia, Movist Pro)
by subclassing `PlayerDriver` in a new module and adding it to `DRIVER_REGISTRY`.
"""

from __future__ import annotations

from typing import Dict, List, Type

from .assimilate import AssimilateDriver
from .base import PlayerDriver
from .catalyst import CatalystBrowseDriver, CatalystPrepareDriver
from .framecraft import FramecraftDriver
from .iina import IinaDriver
from .quicktime import QuickTimeDriver
from .resolve import ResolveDriver
from .screen import ScreenDriver
from .vlc import VlcDriver


DRIVER_REGISTRY: Dict[str, Type[PlayerDriver]] = {
    "framecraft": FramecraftDriver,
    "resolve": ResolveDriver,
    "screen": ScreenDriver,
    "iina": IinaDriver,
    "assimilate": AssimilateDriver,
    "vlc": VlcDriver,
    "quicktime": QuickTimeDriver,
    "catalyst_browse": CatalystBrowseDriver,
    "catalyst_prepare": CatalystPrepareDriver,
}


def get_driver(player_id: str, profile: str = "default") -> PlayerDriver:
    key = player_id.strip().lower()
    if key not in DRIVER_REGISTRY:
        raise ValueError(f"Unknown player '{player_id}'. Available: {', '.join(sorted(DRIVER_REGISTRY))}")
    return DRIVER_REGISTRY[key](profile=profile)


def list_installed_players() -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for pid, cls in DRIVER_REGISTRY.items():
        drv = cls()
        out[pid] = {
            "player_name": drv.player_name,
            "installed": str(drv.is_installed()),
            "version": drv.get_version() if drv.is_installed() else "not_installed",
            "app_bundle": str(drv.app_bundle),
        }
    return out


def all_player_ids() -> List[str]:
    return list(DRIVER_REGISTRY.keys())
