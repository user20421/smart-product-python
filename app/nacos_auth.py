import threading
import time

import httpx

from app.config import Settings


class NacosAuth:

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._access_token = ""
        self._expires_at = 0.0

    def params(self) -> dict:
        if not self.settings.nacos_username:
            return {}
        with self._lock:
            if self._access_token and time.monotonic() < self._expires_at:
                return {"accessToken": self._access_token}
            server = self.settings.nacos_server_addr.rstrip("/")
            if not server.startswith(("http://", "https://")):
                server = "http://" + server
            response = httpx.post(
                server + "/nacos/v3/auth/user/login",
                data={
                    "username": self.settings.nacos_username,
                    "password": self.settings.nacos_password,
                },
                timeout=4.0,
            )
            response.raise_for_status()
            body = response.json()
            token = body.get("accessToken", "")
            if not token:
                raise RuntimeError("Nacos authentication did not return an access token")
            ttl = int(body.get("tokenTtl", 3600))
            self._access_token = token
            self._expires_at = time.monotonic() + max(60, ttl - 60)
            return {"accessToken": token}
