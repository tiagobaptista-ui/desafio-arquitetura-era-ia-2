"""Cliente HTTP da suíte, só com biblioteca padrão. Falha de infraestrutura vira EvalError."""

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

EDGE_URL = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000").rstrip("/")
PROVIDER_URL = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090").rstrip("/")
HR_URL = os.environ.get("EVAL_HR_URL", "http://localhost:8091").rstrip("/")
JAEGER_URL = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686").rstrip("/")


class EvalError(Exception):
    """O avaliador não conseguiu concluir: serviço fora, resposta inesperada ou pré-condição não atendida."""


@dataclass
class Response:
    method: str
    url: str
    status: int
    text: str

    def json(self):
        try:
            return json.loads(self.text)
        except ValueError as exc:
            raise EvalError(f"{self.method} {self.url}: resposta não é JSON ({self.text[:120]!r})") from exc


def request(method: str, url: str, *, token: str | None = None, body=None, timeout: float = 20) -> Response:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return Response(method, url, resp.status, resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        return Response(method, url, exc.code, exc.read().decode("utf-8", "replace"))
    except OSError as exc:  # URLError, recusa de conexão, timeout
        reason = getattr(exc, "reason", exc)
        raise EvalError(f"{method} {url}: {reason}") from exc


def preflight() -> dict:
    """Confere se a borda (e a app atrás dela), os fakes e o Jaeger respondem antes de rodar os itens."""
    targets = {
        "edge": f"{EDGE_URL}/health",
        "provider": f"{PROVIDER_URL}/health",
        "hr": f"{HR_URL}/health",
        "jaeger": f"{JAEGER_URL}/api/services",
    }
    checks, problems = {}, []
    for name, url in targets.items():
        try:
            status = request("GET", url, timeout=5).status
        except EvalError as exc:
            checks[name] = None
            problems.append(f"{name}: {exc}")
            continue
        checks[name] = status
        if status != 200:
            problems.append(f"{name}: GET {url} respondeu {status}")
    return {"ok": not problems, "checks": checks, "problems": problems}
