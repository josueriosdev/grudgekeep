from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from grudgekeep.core.types import CheckRequest, CheckResult


class ClientError(RuntimeError):
    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"daemon answered {status}: {body}")
        self.status = status
        self.body = body


@dataclass(frozen=True)
class Response:
    status: int
    body: Any


class Client:
    def __init__(self, base_url: str, token: str, timeout: float = 20.0) -> None:
        self.base_url = base_url
        self.token = token
        self.timeout = timeout

    def post(self, body: dict[str, Any]) -> Response:
        request = urllib.request.Request(
            f"{self.base_url}/v1/check",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                return Response(reply.status, json.loads(reply.read()))
        except urllib.error.HTTPError as err:
            raw = err.read().decode(errors="replace")
            try:
                return Response(err.code, json.loads(raw))
            except ValueError:
                return Response(err.code, raw)

    def check(self, request: CheckRequest) -> CheckResult:
        response = self.post(request.to_body())
        if response.status != 200 or "agent_view" not in response.body:
            raise ClientError(response.status, response.body)
        return CheckResult.from_response(response.body)
