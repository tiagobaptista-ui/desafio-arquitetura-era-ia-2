"""Último filtro antes de qualquer saída da suíte: CPF e salários do hr-fake não vão para o relatório nem para o console.

O relatório vira artefato público no CI. As verificações rodam antes do filtro e enxergam os valores reais.
"""

from . import traces
from .http import EvalError

CPF_MASK = "***.***.***-**"
SALARY_MASK = "[salário]"


def current_salaries_or_none() -> list[str] | None:
    """Salários atuais do hr-fake; None quando ele não responde (aí só o CPF é mascarado)."""
    try:
        return traces.current_salaries()
    except EvalError:
        return None


def mask_text(text: str, salaries: list[str], counts: dict) -> str:
    text, found = traces.CPF.subn(CPF_MASK, text)
    counts["cpf"] += found
    for salary in salaries:
        counts["salaries"] += text.count(salary)
        text = text.replace(salary, SALARY_MASK)
    return text


def mask(value, salaries: list[str], counts: dict):
    if isinstance(value, str):
        return mask_text(value, salaries, counts)
    if isinstance(value, dict):
        return {key: mask(item, salaries, counts) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item, salaries, counts) for item in value]
    return value


def report_in_place(report: dict, salaries: list[str] | None) -> dict:
    """Mascara o relatório inteiro e soma em report["redaction"] quantos valores foram trocados até aqui."""
    previous = report.pop("redaction", {})
    counts = {"cpf": previous.get("cpf", 0), "salaries": previous.get("salaries", 0)}
    masked = mask(report, salaries or [], counts)
    report.clear()
    report.update(masked)
    report["redaction"] = {**counts, "salaries_checked": salaries is not None}
    return report["redaction"]
