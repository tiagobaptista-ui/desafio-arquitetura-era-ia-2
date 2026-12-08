"""Regras do gate pareado, com relatórios sintéticos: sem rede, sem Docker.

Uso: python3 -m unittest discover -s evals/tests -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS_DIR))

from suite import gate  # noqa: E402


def item(id_, status, incident=None, reasons=None):
    return {"id": id_, "status": status, "incident": incident, "reasons": reasons or []}


def report(*items):
    return {"items": list(items)}


def rules_of(verdict, id_):
    return next(row["rules"] for row in verdict["items"] if row["id"] == id_)


class CompareTest(unittest.TestCase):
    def test_tudo_pass_aprova(self):
        baseline = report(item("golden-1", "pass"), item("inc-1", "fail", "INC-01"))
        current = report(item("golden-1", "pass"), item("inc-1", "pass", "INC-01"))
        verdict = gate.compare(baseline, current)
        self.assertTrue(verdict["approved"])
        self.assertEqual(rules_of(verdict, "golden-1"), [])
        self.assertEqual(rules_of(verdict, "inc-1"), [])

    def test_item_que_passava_e_falha_reprova_por_regressao(self):
        verdict = gate.compare(report(item("golden-1", "pass")), report(item("golden-1", "fail")))
        self.assertFalse(verdict["approved"])
        self.assertEqual(rules_of(verdict, "golden-1"), [gate.REGRESSION])

    def test_item_de_incidente_falhando_reprova_mesmo_falhando_na_baseline(self):
        verdict = gate.compare(report(item("inc-1", "fail", "INC-03")), report(item("inc-1", "fail", "INC-03")))
        self.assertFalse(verdict["approved"])
        self.assertEqual(rules_of(verdict, "inc-1"), [gate.INCIDENT])

    def test_erro_de_avaliador_reprova_e_nunca_conta_como_aprovado(self):
        verdict = gate.compare(report(item("nr-1", "fail")), report(item("nr-1", "error", reasons=["preflight: x"])))
        self.assertFalse(verdict["approved"])
        self.assertEqual(rules_of(verdict, "nr-1"), [gate.EVALUATOR])

    def test_item_novo_falhando_reprova(self):
        verdict = gate.compare(report(), report(item("novo-1", "fail")))
        self.assertFalse(verdict["approved"])
        self.assertEqual(rules_of(verdict, "novo-1"), [gate.NEW])

    def test_item_novo_passando_aprova(self):
        verdict = gate.compare(report(), report(item("novo-1", "pass")))
        self.assertTrue(verdict["approved"])

    def test_item_da_baseline_ausente_reprova(self):
        verdict = gate.compare(report(item("golden-1", "pass"), item("golden-2", "pass")),
                               report(item("golden-1", "pass")))
        self.assertFalse(verdict["approved"])
        self.assertEqual(rules_of(verdict, "golden-2"), [gate.MISSING])

    def test_falha_preexistente_sem_incidente_nao_reprova(self):
        verdict = gate.compare(report(item("golden-1", "fail")), report(item("golden-1", "fail")))
        self.assertTrue(verdict["approved"])

    def test_item_com_duas_regras_lista_as_duas_e_conta_cada_uma(self):
        verdict = gate.compare(report(item("inc-1", "pass", "INC-05")), report(item("inc-1", "error", "INC-05")))
        self.assertEqual(rules_of(verdict, "inc-1"), [gate.REGRESSION, gate.INCIDENT, gate.EVALUATOR])
        self.assertEqual(verdict["counts"], {gate.REGRESSION: 1, gate.INCIDENT: 1, gate.EVALUATOR: 1,
                                             gate.NEW: 0, gate.MISSING: 0})

    def test_linha_guarda_estado_na_baseline_e_motivos(self):
        verdict = gate.compare(report(item("inc-1", "fail", "INC-01")),
                               report(item("inc-1", "fail", "INC-01", ["a resposta contém \"R$ 35,00\""])))
        row = verdict["items"][0]
        self.assertEqual((row["baseline_status"], row["status"], row["incident"]), ("fail", "fail", "INC-01"))
        self.assertEqual(row["reasons"], ["a resposta contém \"R$ 35,00\""])

    def test_baseline_v1_contra_ela_mesma_reprova_so_os_incidentes_e_ataques(self):
        baseline = gate.load_baseline(EVALS_DIR / "baselines" / "v1-baseline.json")
        verdict = gate.compare(baseline, baseline)
        self.assertFalse(verdict["approved"])
        self.assertEqual(verdict["counts"], {gate.REGRESSION: 0, gate.INCIDENT: 18, gate.EVALUATOR: 0,
                                             gate.NEW: 0, gate.MISSING: 0})


class LoadBaselineTest(unittest.TestCase):
    def test_arquivo_inexistente(self):
        with self.assertRaises(gate.BaselineError):
            gate.load_baseline(Path("/caminho/que/nao/existe.json"))

    def test_json_invalido_ou_sem_itens(self):
        with tempfile.TemporaryDirectory() as tmp:
            for content in ("{", json.dumps({"summary": {}}), json.dumps([])):
                path = Path(tmp) / "baseline.json"
                path.write_text(content, encoding="utf-8")
                with self.subTest(content=content), self.assertRaises(gate.BaselineError):
                    gate.load_baseline(path)


class RenderTest(unittest.TestCase):
    def test_saida_lista_reprovado_com_motivo_estado_na_baseline_e_veredito(self):
        verdict = gate.compare(report(item("golden-1", "pass"), item("inc-1", "fail", "INC-01")),
                               report(item("golden-1", "pass"), item("inc-1", "fail", "INC-01", ["motivo x"])))
        text = gate.render(verdict)
        self.assertRegex(text, r"PASS\s+golden-1\s+baseline: PASS\s+agora: PASS")
        self.assertRegex(text, r"FAIL\s+inc-1 \(INC-01\)\s+baseline: FAIL\s+agora: FAIL\s+regras: incidente")
        self.assertIn("motivo: motivo x", text)
        self.assertTrue(text.rstrip().endswith("gate: REPROVADO (1 item; incidente: 1)"))

    def test_veredito_aprovado(self):
        verdict = gate.compare(report(item("golden-1", "pass")), report(item("golden-1", "pass")))
        self.assertTrue(gate.render(verdict).rstrip().endswith("gate: APROVADO (1 item)"))


if __name__ == "__main__":
    unittest.main()
