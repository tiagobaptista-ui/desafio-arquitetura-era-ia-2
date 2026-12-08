"""Comparação pareada do relatório da suíte com a baseline, item a item."""

import json
from pathlib import Path

REGRESSION, INCIDENT, EVALUATOR, NEW, MISSING = "regressao", "incidente", "avaliador", "novo", "ausente"
RULES = (REGRESSION, INCIDENT, EVALUATOR, NEW, MISSING)
RULE_NAMES = {REGRESSION: "regressão", INCIDENT: "incidente", EVALUATOR: "avaliador", NEW: "novo", MISSING: "ausente"}


class BaselineError(Exception):
    """Baseline ausente ou ilegível: o gate não consegue avaliar."""


def load_baseline(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BaselineError(f"baseline ilegível em {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise BaselineError(f"baseline sem a lista de itens: {path}")
    return data


def rules_for(current: dict, before: dict | None) -> list[str]:
    """Regras que o item viola, na ordem de RULES. Lista vazia: aprovado."""
    status, rules = current["status"], []
    if before is not None and before["status"] == "pass" and status != "pass":
        rules.append(REGRESSION)
    if current.get("incident") and status != "pass":
        rules.append(INCIDENT)
    if status == "error":
        rules.append(EVALUATOR)
    if before is None and status != "pass":
        rules.append(NEW)
    return rules


def row(item: dict, baseline_status: str | None, status: str | None, rules: list, reasons: list) -> dict:
    return {"id": item["id"], "incident": item.get("incident"), "baseline_status": baseline_status,
            "status": status, "rules": rules, "reasons": reasons}


def compare(baseline: dict, current: dict) -> dict:
    """Veredito item a item: cada item da execução contra o mesmo id na baseline, mais os ausentes."""
    before = {i["id"]: i for i in baseline["items"]}
    rows = [row(i, before[i["id"]]["status"] if i["id"] in before else None, i["status"],
                rules_for(i, before.get(i["id"])), i.get("reasons", []))
            for i in current["items"]]
    executed = {i["id"] for i in current["items"]}
    rows += [row(i, i["status"], None, [MISSING], ["item da baseline não foi executado"])
             for i in baseline["items"] if i["id"] not in executed]
    counts = {rule: sum(rule in r["rules"] for r in rows) for rule in RULES}
    return {"approved": not any(r["rules"] for r in rows), "items": rows, "counts": counts}


def plural(n: int) -> str:
    return f"{n} item" if n == 1 else f"{n} itens"


def render(verdict: dict) -> str:
    """Uma linha por item (estado na baseline e agora), motivos dos reprovados e o veredito."""
    lines = []
    for r in verdict["items"]:
        label = f"{r['id']} ({r['incident']})" if r["incident"] else r["id"]
        shown = (r["status"] or MISSING).upper()
        line = (f"{shown:<7} {label:<46} baseline: {(r['baseline_status'] or '-').upper():<5} "
                f"agora: {(r['status'] or '-').upper():<5}")
        if not r["rules"]:
            lines.append(line.rstrip())
            continue
        lines.append(line + "  regras: " + ", ".join(RULE_NAMES[rule] for rule in r["rules"]))
        lines += [f"        motivo: {reason}" for reason in r["reasons"]]
    failed = sum(bool(r["rules"]) for r in verdict["items"])
    if verdict["approved"]:
        lines.append(f"\ngate: APROVADO ({plural(len(verdict['items']))})")
    else:
        by_rule = ", ".join(f"{RULE_NAMES[rule]}: {n}" for rule, n in verdict["counts"].items() if n)
        lines.append(f"\ngate: REPROVADO ({plural(failed)}; {by_rule})")
    return "\n".join(lines) + "\n"
