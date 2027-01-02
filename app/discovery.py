import logging
import threading
import time

import httpx

from app.config import Settings

logger = logging.getLogger("smart_product_python.discovery")


class NacosDiscovery:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._registered = False
        self._last_warning = 0.0
        self._discovery_ip = settings.nacos_discovery_ip or settings.app_host

    def start(self) -> None:
        if not self.settings.nacos_discovery_enabled:
            logger.info("Nacos discovery is disabled")
            return
        try:
            self._register()
        except Exception as error:
            self._warn("register", error)
        self._thread = threading.Thread(target=self._heartbeat_loop, name="nacos-heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3)
        if self._registered:
            try:
                self._request("DELETE", "/instance", self._instance_params())
                self._registered = False
                logger.info("Deregistered %s from Nacos", self.settings.app_name)
            except Exception as error:
                self._warn("deregister", error)

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.wait(self.settings.nacos_heartbeat_seconds):
            try:
                self._heartbeat()
            except Exception as error:
                self._warn("heartbeat", error)
                try:
                    self._register()
                except Exception as register_error:
                    self._warn("register", register_error)

    def _register(self) -> None:
        self._request("POST", "/instance", self._instance_params())
        if not self._registered:
            logger.info(
                "Registered %s at %s:%s",
                self.settings.app_name,
                self._discovery_ip,
                self.settings.app_port,
            )
        self._registered = True

    def _heartbeat(self) -> None:
        params = {
            "serviceName": self.settings.app_name,
            "ip": self._discovery_ip,
            "port": self.settings.app_port,
            "beat": self._beat_payload(),
            **self._namespace_params(),
            **self._auth_params(),
        }
        self._request("PUT", "/instance/beat", params)

    def _instance_params(self) -> dict:
        return {
            "serviceName": self.settings.app_name,
            "ip": self._discovery_ip,
            "port": self.settings.app_port,
            "weight": 1.0,
            "healthy": True,
            "enabled": True,
            "ephemeral": True,
            **self._namespace_params(),
            **self._auth_params(),
        }

    def _namespace_params(self) -> dict:
        params = {"groupName": self.settings.nacos_group}
        if self.settings.nacos_namespace:
            params["namespaceId"] = self.settings.nacos_namespace
        return params

    def _auth_params(self) -> dict:
        params = {}
        if self.settings.nacos_username:
            params["username"] = self.settings.nacos_username
            params["password"] = self.settings.nacos_password
        return params

    def _beat_payload(self) -> str:
        import json

        return json.dumps(
            {
                "serviceName": self.settings.app_name,
                "ip": self._discovery_ip,
                "port": self.settings.app_port,
                "weight": 1.0,
            },
            separators=(",", ":"),
        )

    def _request(self, method: str, path: str, params: dict) -> None:
        server = self.settings.nacos_server_addr.rstrip("/")
        if not server.startswith(("http://", "https://")):
            server = "http://" + server
        response = httpx.request(
            method,
            server + "/nacos/v1/ns" + path,
            params=params,
            timeout=4.0,
        )
        response.raise_for_status()

    def _warn(self, action: str, error: Exception) -> None:
        now = time.monotonic()
        if now - self._last_warning >= 60:
            logger.warning("Nacos %s failed: %s", action, type(error).__name__)
            self._last_warning = now
