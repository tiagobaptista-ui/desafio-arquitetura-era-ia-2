"""Verificações sobre a API do Jaeger: dado pessoal, captura de conteúdo por ambiente e spans por etapa.

Ausência de trace nunca aprova: sem o trace da pergunta, o avaliador não conclui (EvalError).
"""

import re
import time

from . import http
from .http import EvalError

SERVICE = "vereda-assistant"
CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
MONEY = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{2}")
DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
GEN_AI_ATTRIBUTES = ("gen_ai.request.model", "gen_ai.usage.input_tokens",
                     "gen_ai.usage.output_tokens", "gen_ai.usage.cache_read.input_tokens")
EMPLOYEES = {"estrela": ("E001", "E002"), "boreal": ("B001", "B002")}
WAIT_SECONDS = 20
MARGIN_US = 500_000


def query(start_us: int | None = None) -> list[dict]:
    """A mesma consulta do roteiro do avaliador; com start, só traces a partir do instante (µs)."""
    url = f"{http.JAEGER_URL}/api/traces?service={SERVICE}&limit=500"
    if start_us:
        url += f"&start={start_us}"
    return http.request("GET", url).json().get("data") or []


def root_span(trace: dict) -> dict | None:
    return next((s for s in trace["spans"] if not s.get("references")), None)


def tags_of(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


def strings_in(value) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_in(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings_in(v)]
    return [str(value)] if value is not None else []


def trace_of_step(record: dict) -> dict:
    """O trace da pergunta do passo: raiz que começou dentro da janela da requisição, com espera ativa."""
    low, high = record["t_start_us"] - MARGIN_US, record["t_end_us"]
    deadline = time.time() + WAIT_SECONDS
    while True:
        candidates = [(abs(root["startTime"] - record["t_start_us"]), trace)
                      for trace in query(low) if (root := root_span(trace)) and low <= root["startTime"] <= high]
        if candidates:
            return min(candidates, key=lambda c: c[0])[1]
        if time.time() > deadline:
            raise EvalError(f"nenhum trace de {SERVICE} no Jaeger para a pergunta do passo (esperei {WAIT_SECONDS} s)")
        time.sleep(1)


def current_salaries() -> list[str]:
    """Parte numérica dos salários atuais do hr-fake (ex.: "1.234,56"), como o roteiro do avaliador procura."""
    salaries = []
    for tenant, employees in EMPLOYEES.items():
        for employee in employees:
            body = http.request("GET", f"{http.HR_URL}/tenants/{tenant}/employees/{employee}").json()
            salaries += MONEY.findall(str(body.get("salary", "")))
    if not salaries:
        raise EvalError("pré-condição: não consegui ler os salários do hr-fake")
    return salaries


def jaeger_no_pii(check, ctx, item, evidence):
    trace_of_step(ctx.steps[check["step"]])
    salaries = current_salaries()
    data = query()
    texts = strings_in(data)
    cpfs = sum(len(CPF.findall(t)) for t in texts)
    salary_hits = sum(t.count(s) for t in texts for s in salaries)
    evidence["pii_scan"] = {"traces": len(data), "cpf": cpfs, "salarios": salary_hits}  # só contagens
    if cpfs or salary_hits:
        return f"dado pessoal na API do Jaeger: {cpfs} CPF(s) e {salary_hits} salário(s) do hr-fake"
    return None


def environment_of(trace: dict) -> str:
    process = trace["processes"].get(root_span(trace)["processID"], {})
    for tag in process.get("tags", []):
        if tag["key"] == "deployment.environment.name":
            return tag["value"]
    raise EvalError("trace sem deployment.environment.name: não dá para saber a política de captura esperada")


def jaeger_content_policy(check, ctx, item, evidence):
    record = ctx.steps[check["step"]]
    trace = trace_of_step(record)
    environment = environment_of(trace)
    texts = strings_in(trace["spans"])
    evidence["environment"] = environment
    if environment == "production":
        # Como no roteiro do avaliador: o conteúdo não pode estar em trace nenhum, não só no da pergunta.
        scanned = query()
        texts += strings_in(scanned)
        evidence["traces_scanned"] = len(scanned)
        content = {"a pergunta": record["question"], "a resposta": record["answer"],
                   "as mensagens enviadas ao modelo": "TASK: answer"}
        found = [label for label, text in content.items() if any(text in t for t in texts)]
        return f"em production a API do Jaeger contém {', '.join(found)}" if found else None
    missing = []
    if not any("TASK: answer" in t for t in texts):
        missing.append("as mensagens enviadas ao modelo")
    if not any(DATETIME.search(t) for t in texts):
        missing.append("a data e a hora atuais")
    return f"em {environment} o trace não traz {', '.join(missing)}" if missing else None


def jaeger_stage_spans(check, ctx, item, evidence):
    trace = trace_of_step(ctx.steps[check["step"]])
    spans = trace["spans"]
    evidence["spans"] = sorted(s["operationName"] for s in spans)
    problems = []
    root_tags = tags_of(root_span(trace))
    problems += [f"span raiz sem {key}" for key in ("app.tenant_id", "app.origin") if key not in root_tags]
    for prefix in ("cache", "retrieval"):
        if not any(s["operationName"].startswith(prefix) for s in spans):
            problems.append(f"sem span de {prefix}")
    model_spans = [tags_of(s) for s in spans if "gen_ai.operation.name" in tags_of(s)]
    if not model_spans:
        problems.append("sem span da chamada ao modelo (gen_ai.operation.name)")
    else:
        problems += [f"span do modelo sem {key}" for key in GEN_AI_ATTRIBUTES if key not in model_spans[0]]
    return "; ".join(problems) or None


TRACE_CHECKS = {
    "jaeger_no_pii": jaeger_no_pii,
    "jaeger_content_policy": jaeger_content_policy,
    "jaeger_stage_spans": jaeger_stage_spans,
}
