from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib import error, parse, request

from sentinel_dog.config import SentinelConfig


@dataclass
class SentMessage:
    route: str
    to: str
    body: str
    timestamp: float
    provider_meta: Dict[str, Any]


class BaseSmsSender:
    def send(self, to: str, body: str) -> Dict[str, Any] | None:  # pragma: no cover - interface
        raise NotImplementedError


class MockSmsSender(BaseSmsSender):
    def __init__(self, log_path: str = "logs/sms.log") -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def send(self, to: str, body: str) -> Dict[str, Any]:
        line = json.dumps({"to": to, "body": body, "timestamp": time.time()})
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        return {"provider": "mock", "status": "accepted"}


class TwilioSmsSender(BaseSmsSender):
    def __init__(
        self,
        account_sid: str,
        auth_token: str,
        from_phone: str = "",
        messaging_service_sid: str = "",
    ) -> None:
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.from_phone = from_phone
        self.messaging_service_sid = messaging_service_sid

    def send(self, to: str, body: str) -> Dict[str, Any]:
        if not self.account_sid or not self.auth_token:
            raise ValueError("Twilio SMS selected but credentials are incomplete")
        if not self.from_phone and not self.messaging_service_sid:
            raise ValueError(
                "Twilio SMS needs either twilio_from_phone or twilio_messaging_service_sid"
            )

        endpoint = (
            f"https://api.twilio.com/2010-04-01/Accounts/{self.account_sid}/Messages.json"
        )
        payload = {"To": to, "Body": body}
        if self.messaging_service_sid:
            payload["MessagingServiceSid"] = self.messaging_service_sid
        else:
            payload["From"] = self.from_phone
        data = parse.urlencode(payload).encode("utf-8")
        req = request.Request(endpoint, data=data, method="POST")
        token = f"{self.account_sid}:{self.auth_token}".encode("utf-8")
        encoded = base64.b64encode(token).decode("ascii")
        req.add_header("Authorization", f"Basic {encoded}")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with request.urlopen(req, timeout=8) as resp:
                body_bytes = resp.read()
        except error.HTTPError as exc:
            details = ""
            try:
                details = exc.read().decode("utf-8", errors="replace")
            except Exception:
                details = str(exc)
            details = details.strip().replace("\n", " ")
            if len(details) > 300:
                details = details[:300] + "..."
            raise RuntimeError(f"twilio_http_{exc.code}: {details}") from exc

        parsed: Dict[str, Any] = {}
        try:
            parsed = json.loads(body_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            parsed = {}
        return {
            "provider": "twilio",
            "sid": parsed.get("sid"),
            "status": parsed.get("status"),
            "error_code": parsed.get("error_code"),
            "error_message": parsed.get("error_message"),
            "to": parsed.get("to"),
        }


class AlertService:
    def __init__(self, config: SentinelConfig, sender: Optional[BaseSmsSender] = None) -> None:
        self.config = config
        self.sender = sender or self._build_sender(config)
        self.cooldown_sec = config.cooldown_sec
        self.last_sent_at: Dict[str, float] = {}
        self.sent_messages: List[SentMessage] = []
        self.last_error: str = ""
        self.last_provider_meta: Dict[str, Any] = {}

    def _build_sender(self, config: SentinelConfig) -> BaseSmsSender:
        if config.sms_provider == "twilio":
            return TwilioSmsSender(
                account_sid=config.twilio_account_sid,
                auth_token=config.twilio_auth_token,
                from_phone=config.twilio_from_phone,
                messaging_service_sid=config.twilio_messaging_service_sid,
            )
        return MockSmsSender()

    def route_to_phone(self, route: str) -> str:
        if route == "emergency_contact":
            return self._normalize_phone(self.config.emergency_contact_phone)
        return self._normalize_phone(self.config.caregiver_phone)

    @staticmethod
    def _normalize_phone(raw: str) -> str:
        value = (raw or "").strip()
        if not value:
            return ""
        if value.startswith("+"):
            return value
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) == 10:
            return f"+1{digits}"
        if len(digits) == 11 and digits.startswith("1"):
            return f"+{digits}"
        return value

    def send_alert(
        self, route: str, body: str, incident_key: str, now_ts: Optional[float] = None
    ) -> bool:
        now = now_ts if now_ts is not None else time.time()
        self.last_error = ""
        self.last_provider_meta = {}
        dedupe_key = f"{route}:{incident_key}"
        last = self.last_sent_at.get(dedupe_key)
        if last is not None and now - last < self.cooldown_sec:
            return False

        destination = self.route_to_phone(route)
        if not destination:
            self.last_error = "missing_destination_phone"
            return False

        if self.config.sms_relay_preferred and (self.config.sms_relay_url or "").strip():
            relay_meta, relay_error = self._send_via_relay(
                route=route,
                destination=destination,
                body=body,
                incident_key=incident_key,
            )
            if relay_meta is not None:
                self.last_provider_meta = relay_meta
            else:
                self.last_error = f"relay={relay_error}" if relay_error else "relay_failed"
                return False
            self.last_sent_at[dedupe_key] = now
            self.sent_messages.append(
                SentMessage(
                    route=route,
                    to=destination,
                    body=body,
                    timestamp=now,
                    provider_meta=dict(self.last_provider_meta),
                )
            )
            return True

        try:
            meta = self.sender.send(destination, body) or {}
            if isinstance(meta, dict):
                self.last_provider_meta = meta
        except Exception as exc:
            primary_error = f"{exc.__class__.__name__}: {exc}"
            relay_meta, relay_error = self._send_via_relay(
                route=route,
                destination=destination,
                body=body,
                incident_key=incident_key,
            )
            if relay_meta is not None:
                self.last_provider_meta = relay_meta
            else:
                if relay_error:
                    self.last_error = f"primary={primary_error}; relay={relay_error}"
                else:
                    self.last_error = primary_error
                return False
        self.last_sent_at[dedupe_key] = now
        self.sent_messages.append(
            SentMessage(
                route=route,
                to=destination,
                body=body,
                timestamp=now,
                provider_meta=dict(self.last_provider_meta),
            )
        )
        return True

    def _send_via_relay(
        self,
        *,
        route: str,
        destination: str,
        body: str,
        incident_key: str,
    ) -> tuple[Dict[str, Any] | None, str | None]:
        relay_url = (self.config.sms_relay_url or "").strip()
        if not relay_url:
            return None, None

        payload: Dict[str, Any] = {
            "route": route,
            "to": destination,
            "body": body,
            "incident_key": incident_key,
            "sent_at": int(time.time()),
        }
        if self.config.sms_relay_shared_secret:
            payload["secret"] = self.config.sms_relay_shared_secret

        try:
            req = request.Request(
                relay_url,
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
            )
            req.add_header("Content-Type", "application/json")
            with request.urlopen(req, timeout=self.config.sms_relay_timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            if not isinstance(parsed, dict):
                return None, "relay_bad_response_type"
            if not parsed.get("ok", False):
                return None, str(parsed.get("error", "relay_error"))
            meta = parsed.get("meta") if isinstance(parsed.get("meta"), dict) else {}
            relay_meta = {"provider": "relay", "relay_url": relay_url, **meta}
            return relay_meta, None
        except Exception as exc:
            return None, f"{exc.__class__.__name__}: {exc}"
