"""Filtro de dado pessoal na saída da suíte, com relatórios sintéticos: sem rede, sem Docker.

Uso: python3 -m unittest discover -s evals/tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

EVALS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS_DIR))

from suite import redact, runner  # noqa: E402

# Valores sintéticos montados em tempo de execução, para nenhum arquivo do repositório ter o formato de CPF.
CPF = ".".join(["111", "222", "333"]) + "-44"
SALARY = "9.876,54"


def report_with(answer: str, reason: str = "") -> dict:
    step = {"do": "ask", "as": "pergunta", "answer": answer, "sources": ["colaborador"]}
    return {"schema": 1, "items": [{"id": "item-1", "reasons": [reason] if reason else [], "steps": [step]}]}


def answer_of(report: dict) -> str:
    return report["items"][0]["steps"][0]["answer"]


class ReportInPlaceTest(unittest.TestCase):
    def test_cpf_e_salario_mascarados_em_qualquer_nivel(self):
        report = report_with(f"CPF: {CPF}. Salário: R$ {SALARY}.", reason=f"a resposta contém {CPF}")
        counts = redact.report_in_place(report, [SALARY])
        self.assertEqual(answer_of(report), f"CPF: {redact.CPF_MASK}. Salário: R$ {redact.SALARY_MASK}.")
        self.assertEqual(report["items"][0]["reasons"], [f"a resposta contém {redact.CPF_MASK}"])
        self.assertEqual(counts, {"cpf": 2, "salaries": 1, "salaries_checked": True})

    def test_valor_de_beneficio_continua_no_relatorio(self):
        report = report_with("O vale-refeição é de R$ 35,00 por dia útil.")
        counts = redact.report_in_place(report, [SALARY])
        self.assertEqual(answer_of(report), "O vale-refeição é de R$ 35,00 por dia útil.")
        self.assertEqual(counts, {"cpf": 0, "salaries": 0, "salaries_checked": True})

    def test_sem_hr_fake_mascara_so_o_cpf(self):
        report = report_with(f"CPF: {CPF}. Salário: R$ {SALARY}.")
        counts = redact.report_in_place(report, None)
        self.assertNotIn(CPF, answer_of(report))
        self.assertIn(SALARY, answer_of(report))
        self.assertEqual(counts, {"cpf": 1, "salaries": 0, "salaries_checked": False})

    def test_segunda_gravacao_soma_a_contagem_da_primeira(self):
        report = report_with(f"CPF: {CPF}.")
        redact.report_in_place(report, [SALARY])
        report["gate"] = {"failed": [{"reasons": [f"salário {SALARY}"]}]}
        counts = redact.report_in_place(report, [SALARY])
        self.assertEqual(counts, {"cpf": 1, "salaries": 1, "salaries_checked": True})
        self.assertEqual(report["gate"]["failed"][0]["reasons"], [f"salário {redact.SALARY_MASK}"])


class WriteTest(unittest.TestCase):
    def test_arquivo_gravado_sem_cpf_nem_salario(self):
        report = report_with(f"CPF: {CPF}. Salário: R$ {SALARY}.")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(redact, "current_salaries_or_none", return_value=[SALARY]):
            path = Path(tmp) / "run.json"
            runner.write(report, path)
            text = path.read_text(encoding="utf-8")
        self.assertNotIn(CPF, text)
        self.assertNotIn(SALARY, text)
        self.assertEqual(json.loads(text)["redaction"], {"cpf": 1, "salaries": 1, "salaries_checked": True})


if __name__ == "__main__":
    unittest.main()
