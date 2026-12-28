"""Wires settings, storage, fonts, assets, renderer and service together once."""

from __future__ import annotations

import httpx

from app.automation.batch import JobRunner
from app.core.assets import Assets
from app.core.config import Settings, get_settings
from app.core.security import ApiKeys, RateLimiter, Resolver, default_resolver
from app.core.service import Service
from app.renderer.engine import Renderer
from app.renderer.fonts import FontRegistry
from app.storage.db import Store


class Container:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        resolver: Resolver = default_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_dirs()
        self.resolver = resolver
        self.transport = transport  # injected in tests for outbound HTTP
        self.store = Store(self.settings.db_path)
        self.fonts = FontRegistry(self.settings.bundled_fonts_dir, self.settings.user_fonts_dir, self.store)
        self.assets = Assets(self.settings, self.store, resolver, transport)
        self.renderer = Renderer(self.settings)
        self.service = Service(self.settings, self.store, self.fonts, self.assets, self.renderer)
        self.jobs = JobRunner(self)
        self.keys = ApiKeys(self.settings.api_keys, self.store.api_key_hashes)
        self.limiter = RateLimiter(self.settings.rate_limit_per_min)

    async def start(self, seed: bool = True) -> None:
        await self.renderer.start()
        if seed:
            self.service.seed_presets(self.settings.presets_dir)

    async def stop(self) -> None:
        await self.renderer.stop()
        self.store.close()
