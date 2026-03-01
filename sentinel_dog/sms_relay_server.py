from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict

from sentinel_dog.config import load_config
from sentinel_dog.sms import TwilioSmsSender


class _RelayHandler(BaseHTTPRequestHandler):
    sender: TwilioSmsSender | None = None
    shared_secret: str = ""

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/alert":
            self._write_json(404, {"ok": False, "error": "not_found"})
            return

        try:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            self._write_json(400, {"ok": False, "error": "invalid_json"})
            return

        if not isinstance(payload, dict):
            self._write_json(400, {"ok": False, "error": "invalid_payload"})
            return

        if self.shared_secret:
            if payload.get("secret") != self.shared_secret:
                self._write_json(403, {"ok": False, "error": "forbidden"})
                return

        to = str(payload.get("to", "")).strip()
        body = str(payload.get("body", "")).strip()
        if not to or not body:
            self._write_json(400, {"ok": False, "error": "missing_to_or_body"})
            return

        if self.sender is None:
            self._write_json(500, {"ok": False, "error": "sender_not_ready"})
            return

        try:
            meta = self.sender.send(to, body)
            self._write_json(200, {"ok": True, "meta": meta})
        except Exception as exc:
            self._write_json(
                502,
                {"ok": False, "error": f"{exc.__class__.__name__}: {exc}"},
            )

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[sms-relay] {self.address_string()} - {fmt % args}")

    def _write_json(self, status: int, payload: Dict[str, Any]) -> None:
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Sentinel Dog Twilio SMS relay server")
    p.add_argument("--config", default="config.yaml", help="Path to config file")
    p.add_argument("--host", default="0.0.0.0", help="Bind host")
    p.add_argument("--port", type=int, default=8787, help="Bind port")
    return p


def main() -> None:
    args = build_arg_parser().parse_args()
    cfg = load_config(args.config)
    sender = TwilioSmsSender(
        account_sid=cfg.twilio_account_sid,
        auth_token=cfg.twilio_auth_token,
        from_phone=cfg.twilio_from_phone,
        messaging_service_sid=cfg.twilio_messaging_service_sid,
    )

    _RelayHandler.sender = sender
    _RelayHandler.shared_secret = cfg.sms_relay_shared_secret or ""
    server = ThreadingHTTPServer((args.host, args.port), _RelayHandler)
    print(f"[sms-relay] listening on http://{args.host}:{args.port}/alert")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[sms-relay] interrupted")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
