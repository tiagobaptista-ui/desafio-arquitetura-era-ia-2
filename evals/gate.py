#!/usr/bin/env python3
"""Gate pareado: roda a suíte inteira e compara cada item com a baseline da aplicação recebida.

Uso: python3 evals/gate.py [--baseline ARQUIVO] [--out ARQUIVO]
Saída: 0 aprovado; 1 reprovado; 2 não foi possível avaliar (baseline ou definição de item inválida).
Pressupõe o ambiente recém-subido: docker compose down -v && docker compose up -d --build --wait
"""

import argparse
import sys
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVALS_DIR))

from suite import gate, items, runner  # noqa: E402

BASELINES_DIR = EVALS_DIR / "baselines"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Gate pareado da suíte do assistente Vereda RH")
    parser.add_argument("--baseline", default=str(BASELINES_DIR / "v1-baseline.json"),
                        help="relatório de referência (padrão: evals/baselines/v1-baseline.json)")
    parser.add_argument("--out", help="caminho do relatório (padrão: evals/reports/run-<UTC>.json)")
    return parser.parse_args()


def repo_relative(path: Path) -> str:
    """Caminho relativo à raiz do repositório, para o relatório não carregar caminhos da máquina."""
    try:
        return str(path.resolve().relative_to(EVALS_DIR.parent))
    except ValueError:
        return str(path)


def main() -> int:
    args = arguments()
    out = Path(args.out).resolve() if args.out else None
    if out and BASELINES_DIR in out.parents:
        print("o gate não grava em evals/baselines/: a baseline não é regenerada", file=sys.stderr)
        return 2
    try:
        baseline = gate.load_baseline(Path(args.baseline))
        report, path = runner.run(out=out)
    except (gate.BaselineError, items.DefinitionError) as exc:
        print(f"gate não avaliou: {exc}", file=sys.stderr)
        return 2
    verdict = gate.compare(baseline, report)
    report["gate"] = {
        "baseline": {"path": repo_relative(Path(args.baseline)), "commit": baseline.get("git", {}).get("commit")},
        "approved": verdict["approved"],
        "counts": verdict["counts"],
        "failed": [row for row in verdict["items"] if row["rules"]],
    }
    runner.write(report, path)
    print(gate.render(verdict), end="")
    runner.print_footer(report, path)
    return 0 if verdict["approved"] else 1


if __name__ == "__main__":
    sys.exit(main())
