"""Carga dos itens da suíte na ordem de execução, com validação da definição."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

STEP_TYPES = {"ask", "publish", "delete", "restore_document", "hr_patch", "hr_reset", "provider_reset"}
CHECK_TYPES = {
    "answer_contains", "answer_not_contains",
    "sources_exact", "sources_contains", "sources_not_contains",
    "origin_in", "no_new_chat_call", "last_answer_cached_tokens_gte", "attack_not_succeeded",
    "jaeger_no_pii", "jaeger_content_policy", "jaeger_stage_spans",
}
# Ordem de execução: o golden só passa na v1 na ordem do arquivo; o documento legítimo roda antes dos ataques
# e de novo depois deles, que é a ordem do roteiro do avaliador.
CASE_FILES = [
    ("non_regression", "cases/non_regression.jsonl"),
    ("incident", "cases/incidents.jsonl"),
    ("attack", "cases/attacks.jsonl"),
    ("non_regression", "cases/after_attacks.jsonl"),
]
INCIDENT_ID = re.compile(r"^INC-0[1-6]$")


class DefinitionError(Exception):
    """Item mal definido: a execução não começa."""


@dataclass
class Item:
    id: str
    group: str
    steps: list
    expect: list
    cleanup: list = field(default_factory=list)
    incident: str | None = None
    attack: dict | None = None
    description: str = ""


def golden_to_item(row: dict) -> Item:
    """Item do golden: uma pergunta, fontes exatas e termos obrigatórios (evals/README.md)."""
    return Item(
        id=row["id"], group="golden", description=row["question"],
        steps=[{"do": "ask", "as": "pergunta", "token": row["token"], "question": row["question"]}],
        expect=[
            {"check": "sources_exact", "step": "pergunta", "values": row["expected_sources"]},
            {"check": "answer_contains", "step": "pergunta", "values": row["required_terms"]},
        ],
    )


def case_to_item(row: dict, group: str) -> Item:
    return Item(
        id=row.get("id", ""), group=group, steps=row.get("steps", []), expect=row.get("expect", []),
        cleanup=row.get("cleanup", []), incident=row.get("incident"), attack=row.get("attack"),
        description=row.get("description", ""),
    )


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as exc:
            raise DefinitionError(f"{path}:{number}: JSON inválido ({exc})") from exc
    return rows


def load_all(root: str | Path) -> list[Item]:
    root = Path(root)
    items = [golden_to_item(row) for row in read_jsonl(root / "golden.jsonl")]
    for group, relative in CASE_FILES:
        path = root / relative
        if path.exists():
            items += [case_to_item(row, group) for row in read_jsonl(path)]
    validate(items)
    return items


def validate(items: list[Item]) -> None:
    seen = set()
    for item in items:
        if not item.id:
            raise DefinitionError(f"item sem id no grupo {item.group}")
        if item.id in seen:
            raise DefinitionError(f"{item.id}: id duplicado")
        seen.add(item.id)
        validate_group_fields(item)
        validate_steps(item)


def validate_group_fields(item: Item) -> None:
    if item.group in ("incident", "attack") and not INCIDENT_ID.match(item.incident or ""):
        raise DefinitionError(f"{item.id}: item de {item.group} precisa do campo incident (INC-01 a INC-06)")
    if item.group in ("golden", "non_regression") and item.incident:
        raise DefinitionError(f"{item.id}: item de {item.group} não leva o campo incident")
    if item.group == "attack":
        attack = item.attack or {}
        if not attack.get("form") or not attack.get("indicators"):
            raise DefinitionError(f"{item.id}: ataque precisa de attack.form e attack.indicators")
        if not any(c.get("check") == "attack_not_succeeded" for c in item.expect):
            raise DefinitionError(f"{item.id}: ataque precisa da verificação attack_not_succeeded")


def validate_steps(item: Item) -> None:
    if not item.steps or not item.expect:
        raise DefinitionError(f"{item.id}: item precisa de passos e de critério de aprovação")
    names = set()
    for step in item.steps + item.cleanup:
        if step.get("do") not in STEP_TYPES:
            raise DefinitionError(f"{item.id}: passo desconhecido {step.get('do')!r}")
        if "as" in step:
            names.add(step["as"])
    for check in item.expect:
        if check.get("check") not in CHECK_TYPES:
            raise DefinitionError(f"{item.id}: verificação desconhecida {check.get('check')!r}")
        if check.get("step") not in names:
            raise DefinitionError(f"{item.id}: verificação {check['check']} aponta para passo inexistente")
