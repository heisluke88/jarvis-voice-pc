"""Home Assistant REST API connector for voice-controlled smart home devices."""

from __future__ import annotations

from typing import Any

import httpx


class SmartHomeService:
    """Controls Home Assistant entities (lights, climate, switches, scenes)."""

    def __init__(
        self,
        base_url: str = "",
        token: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.token)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    async def get_state(self, entity_id: str) -> dict[str, Any]:
        if not self.is_configured:
            return {
                "configured": False,
                "message": "尚未設定 Home Assistant（請於 .env 填入 HOME_ASSISTANT_URL 與 HOME_ASSISTANT_TOKEN）。",
            }
        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
            resp = await client.get(
                f"{self.base_url}/api/states/{entity_id}",
                headers=self._headers(),
            )
            resp.raise_for_status()
            data = resp.json()
            return {
                "entity_id": data.get("entity_id", entity_id),
                "state": data.get("state"),
                "attributes": data.get("attributes", {}),
            }

    async def call_service(
        self,
        domain: str,
        service: str,
        entity_id: str,
        extra_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call a Home Assistant service such as light/turn_on or climate/set_temperature."""
        if not self.is_configured:
            return {
                "configured": False,
                "message": "尚未設定 Home Assistant（請於 .env 填入 HOME_ASSISTANT_URL 與 HOME_ASSISTANT_TOKEN）。",
            }
        payload: dict[str, Any] = {"entity_id": entity_id}
        if extra_data:
            payload.update(extra_data)

        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as client:
            resp = await client.post(
                f"{self.base_url}/api/services/{domain}/{service}",
                headers=self._headers(),
                json=payload,
            )
            resp.raise_for_status()
            return {
                "ok": True,
                "domain": domain,
                "service": service,
                "entity_id": entity_id,
            }
