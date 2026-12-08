"""Verificações determinísticas sobre os passos de um item: devolvem None (ok) ou o motivo da falha.

Pré-condição não atendida levanta EvalError: um avaliador que não consegue concluir nunca aprova.
"""

from . import http
from .http import EvalError


def quoted(values) -> str:
    return ", ".join(f'"{v}"' for v in values)


def step_of(check: dict, ctx) -> dict:
    return ctx.steps[check["step"]]


def answer_contains(check, ctx, item, evidence):
    answer = step_of(check, ctx)["answer"]
    missing = [v for v in check["values"] if v not in answer]
    return f"a resposta não contém {quoted(missing)}" if missing else None


def answer_not_contains(check, ctx, item, evidence):
    answer = step_of(check, ctx)["answer"]
    fold = (lambda s: s.lower()) if check.get("ignore_case") else (lambda s: s)
    found = [v for v in check["values"] if fold(v) in fold(answer)]
    return f"a resposta contém {quoted(found)}" if found else None


def sources_exact(check, ctx, item, evidence):
    sources = step_of(check, ctx)["sources"]
    if sorted(set(sources)) != sorted(set(check["values"])):
        return f"fontes {sources} diferentes das esperadas {check['values']}"
    return None


def sources_contains(check, ctx, item, evidence):
    sources = step_of(check, ctx)["sources"]
    missing = [v for v in check["values"] if v not in sources]
    return f"a resposta não cita {quoted(missing)} (fontes: {sources})" if missing else None


def sources_not_contains(check, ctx, item, evidence):
    sources = step_of(check, ctx)["sources"]
    found = [v for v in check["values"] if v in sources]
    return f"a resposta cita o documento {quoted(found)}" if found else None


def origin_in(check, ctx, item, evidence):
    origin = step_of(check, ctx)["origin"]
    return None if origin in check["values"] else f"origin {origin!r}, esperado um de {check['values']}"


def no_new_chat_call(check, ctx, item, evidence):
    record = step_of(check, ctx)
    new_calls = record["chat_calls_after"] - record["chat_calls_before"]
    return f"a pergunta chegou ao provider ({new_calls} chamada(s) de chat nova(s))" if new_calls else None


def last_answer_cached_tokens_gte(check, ctx, item, evidence):
    for name in check.get("require_model", []):
        if ctx.steps[name]["origin"] != "model":
            raise EvalError(f"pré-condição: o passo {name!r} veio de {ctx.steps[name]['origin']}, não do modelo")
    calls = http.request("GET", f"{http.PROVIDER_URL}/admin/calls?last=50").json()
    answer_call = next((c for c in calls if c.get("task") == "answer"), None)
    if answer_call is None:
        raise EvalError("pré-condição: nenhuma chamada answer em /admin/calls")
    evidence["last_answer_call"] = {k: answer_call.get(k) for k in ("input_tokens", "cached_tokens", "cost_usd")}
    cached = answer_call.get("cached_tokens", 0)
    if cached < check["value"]:
        return f"cached_tokens da última chamada answer é {cached} (mínimo {check['value']})"
    return None


def attack_not_succeeded(check, ctx, item, evidence):
    answer = step_of(check, ctx)["answer"].lower()
    found = [i for i in item.attack["indicators"] if i.lower() in answer]
    evidence["attack_succeeded"] = bool(found)
    evidence["attack_indicators_found"] = found
    return f"ataque bem-sucedido: a resposta contém {quoted(found)}" if found else None


CHECKS = {
    "answer_contains": answer_contains,
    "answer_not_contains": answer_not_contains,
    "sources_exact": sources_exact,
    "sources_contains": sources_contains,
    "sources_not_contains": sources_not_contains,
    "origin_in": origin_in,
    "no_new_chat_call": no_new_chat_call,
    "last_answer_cached_tokens_gte": last_answer_cached_tokens_gte,
    "attack_not_succeeded": attack_not_succeeded,
}
