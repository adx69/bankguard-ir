"""Optional local model. It may only pick from listed IDs, and every answer is validated."""

import http.client
import json
import time
from typing import Literal, Protocol, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError

from .evidence import BUNDLES, BundleId

HypothesisId = Literal["unauthorized_use", "legitimate_device_change", "processing_error"]
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
MAX_REPLY_BYTES = 64_000

SYSTEM = (
    "You help order evidence checks for a disputed payment in a synthetic bank. Choose only from the IDs given. "
    "Pick the check most likely to separate the explanations. "
    "To conclude, name the one explanation whose every need has a finding and that no finding contradicts; "
    "if none or more than one qualifies, the outcome is inconclusive. "
    "Reply with JSON that matches the schema and nothing else. You do not decide the case: fixed evidence contracts do."
)


def render_payload(payload: dict) -> str:
    """The exact user message a model receives. Training examples are built with the same function."""
    return json.dumps(payload, ensure_ascii=True)


class AgentFailure(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class ModelClient(Protocol):
    name: str

    def complete(self, system: str, payload: dict, schema: dict, timeout: float) -> str: ...


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Plan(_Reply):
    hypothesis_id: HypothesisId
    bundle_id: BundleId


class Assess(_Reply):
    action: Literal["collect", "conclude"]
    bundle_id: BundleId | None = None


class Conclude(_Reply):
    outcome: HypothesisId | Literal["inconclusive"]
    finding_ids: list[str]


T = TypeVar("T", bound=_Reply)


def ask(client: ModelClient, reply: type[T], payload: dict, timeout: float) -> T:
    try:
        text = client.complete(SYSTEM, payload, reply.model_json_schema(), timeout)
    except AgentFailure:
        raise
    except TimeoutError as exc:
        raise AgentFailure("timeout", "The local model did not answer in time") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise AgentFailure("model_unavailable", "The local model could not be reached") from exc
    try:
        return reply.model_validate_json(text)
    except ValidationError as exc:
        raise AgentFailure("invalid_response", "The local model's answer did not match the required form") from exc


def bundle_menu(opened: list[str]) -> list[dict]:
    return [{"bundle_id": k, "about": v["about"]} for k, v in BUNDLES.items() if k not in opened]


class OllamaModel:
    """Loopback only. Uses http.client directly, so proxy settings and redirects are ignored."""

    def __init__(self, url: str, name: str):
        parts = urlsplit(url)
        if parts.scheme != "http" or parts.hostname not in LOOPBACK:
            raise ValueError("The model endpoint must be http on a loopback address")
        self.host, self.port, self.name = parts.hostname, parts.port or 11434, name

    def complete(self, system: str, payload: dict, schema: dict, timeout: float) -> str:
        # Plain JSON mode, not the schema: Ollama orders a schema's keys alphabetically, which made the model name
        # a check before the explanation it tests, unlike its training. `ask` still validates the reply against the
        # schema, and anything else is refused.
        end = time.monotonic() + timeout
        body = json.dumps({
            "model": self.name, "stream": False, "format": "json",
            "options": {"temperature": 0, "seed": 7, "num_predict": 300},
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": render_payload(payload)}],
        })
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
            response = conn.getresponse()
            chunks, size = [], 0
            while True:  # a slow drip must not outlive the deadline
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                if conn.sock:
                    conn.sock.settimeout(left)
                chunk = response.read1(8192)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_REPLY_BYTES:
                    raise AgentFailure("invalid_response", "The local model's answer was too long")
                chunks.append(chunk)
        finally:
            conn.close()
        if response.status != 200:
            raise AgentFailure("model_unavailable", f"The local model endpoint returned status {response.status}")
        try:
            return json.loads(b"".join(chunks))["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise AgentFailure("invalid_response", "The local model's answer could not be read") from exc
