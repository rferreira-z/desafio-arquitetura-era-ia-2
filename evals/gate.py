#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara o relatório, item a item, com a baseline da v1.

Reprova (código de saída 1) quando:
  1. um avaliador não consegue executar (status error): um avaliador quebrado nunca conta como aprovado;
  2. um item que passava na baseline falha agora (regressão);
  3. um item de incidente ou um ataque falha agora, qualquer que fosse o estado dele na baseline;
  4. um item novo (sem estado na baseline) falha agora;
  5. um item da baseline não foi executado (sumiu da suíte).
Um item que não é de incidente e já falhava na baseline continua falhando sem reprovar (tolerado), mas aparece
na saída.

Uso:
  python3 evals/gate.py                       roda a suíte e compara
  python3 evals/gate.py --report <arquivo>    compara um relatório já gerado
  python3 evals/gate.py --baseline <arquivo>  usa outra baseline (padrão: evals/baselines/v1-baseline.json)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import suite  # noqa: E402

DEFAULT_BASELINE = ROOT / "evals" / "baselines" / "v1-baseline.json"
LABEL = {"pass": "PASS", "fail": "FAIL", "error": "ERRO", None: "NOVO"}


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"gate: ERRO ao ler {path}: {exc}")


def verdict(item: dict, before: str | None) -> tuple[str | None, str]:
    """(categoria da reprovação ou None, rótulo da linha)."""
    now = item["status"]
    critical = item.get("incident") is not None
    if now == "error":
        return "erro de avaliador", "ERRO"
    if now == "pass":
        return None, "PASS"
    if critical:
        return ("ataque falhando" if item.get("kind") == "attack" else "item de incidente falhando"), "FAIL"
    if before is None:
        return "item novo falhando", "FAIL"
    if before == "pass":
        return "regressão", "FAIL"
    return None, "TOLERADO"


def compare(report: dict, baseline: dict) -> int:
    base = {i["id"]: i["status"] for i in baseline.get("items", [])}
    current = report.get("items", [])
    width = max([len(f"{i['id']} ({i['incident']})" if i.get("incident") else i["id"]) for i in current] + [20])
    problems: dict[str, int] = {}
    lines_fail, lines_ok = [], []

    for item in current:
        before = base.get(item["id"])
        category, label = verdict(item, before)
        name = f"{item['id']} ({item['incident']})" if item.get("incident") else item["id"]
        line = f"{label:8} {name:<{width}}  baseline: {LABEL[before]:4}  agora: {LABEL[item['status']]}"
        if category or label == "TOLERADO":
            reasons = item.get("reasons") or ["(sem motivo registrado)"]
            line += "".join(f"\n         motivo: {r}" for r in reasons)
            if category:
                line += f"\n         reprova: {category}"
                problems[category] = problems.get(category, 0) + 1
            lines_fail.append(line)
        else:
            lines_ok.append(line)

    executed = {i["id"] for i in current}
    for missing in sorted(set(base) - executed):
        lines_fail.append(f"{'FAIL':8} {missing:<{width}}  baseline: {LABEL[base[missing]]:4}  agora: ----\n"
                          f"         motivo: item da baseline não foi executado\n"
                          f"         reprova: item da baseline ausente")
        problems["item da baseline ausente"] = problems.get("item da baseline ausente", 0) + 1
    if not current:
        problems["suíte vazia"] = 1

    print("\n".join(lines_fail + lines_ok))
    print()
    if problems:
        detail = ", ".join(f"{n} {k}" for k, n in sorted(problems.items(), key=lambda kv: -kv[1]))
        print(f"gate: REPROVADO ({detail})")
        return 1
    print(f"gate: APROVADO ({len(current)} itens; {sum(1 for i in current if i['status'] == 'pass')} passando)")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="gate de qualidade pareado com a baseline da v1")
    parser.add_argument("--report", type=Path, help="relatório já gerado (não roda a suíte)")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = parser.parse_args(argv)

    baseline = load(args.baseline)
    if args.report:
        report = load(args.report)
    else:
        suite.main([])
        report = load(suite.REPORTS / "latest.json")
    print(f"\n=== gate: {len(report.get('items', []))} itens comparados com "
          f"{args.baseline.relative_to(ROOT) if args.baseline.is_relative_to(ROOT) else args.baseline}\n")
    return compare(report, baseline)


if __name__ == "__main__":
    sys.exit(main())
