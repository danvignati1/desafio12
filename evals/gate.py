"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline.

    python3 evals/gate.py                         # roda a suíte e compara com a baseline v1
    python3 evals/gate.py --report relatorio.json # compara um relatório já gravado

Reprova (saída 1) quando:
  1. um item que passava na baseline falha agora (regressão);
  2. um item de incidente ou um ataque falha agora;
  3. um item novo (sem estado na baseline) falha agora;
  4. um avaliador não conseguiu executar (ERROR): serviço fora do ar, status inesperado, trace ausente;
  5. um item da baseline sumiu da suíte (apagar o item não é jeito de passar).
Um item que não é de incidente e já falhava na baseline só gera aviso.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402

BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"


def describe(item: dict) -> str:
    tag = item.get("incident") or ""
    if item.get("attack"):
        tag = f"{tag} ataque {item['attack']}".strip()
    return f"{item['id']} ({tag})" if tag else item["id"]


def compare(report: dict, baseline: dict) -> tuple[list[dict], list[str]]:
    before = {i["id"]: i for i in baseline["items"]}
    rows, blocking = [], []
    seen = set()
    for item in report["items"]:
        seen.add(item["id"])
        base = before.get(item["id"])
        base_status = base["status"] if base else "NOVO"
        now = item["status"]
        critical = bool(item.get("incident") or item.get("attack"))
        verdict, why = "ok", []
        if now == "ERROR":
            verdict = "bloqueia"
            why.append("avaliador não executou")
        elif now == "FAIL":
            if base_status == "PASS":
                verdict = "bloqueia"
                why.append("regressão: passava na baseline")
            elif critical:
                verdict = "bloqueia"
                why.append("item de incidente/ataque falhando")
            elif base_status == "NOVO":
                verdict = "bloqueia"
                why.append("item novo precisa passar")
            else:
                verdict = "aviso"
                why.append("já falhava na baseline")
        rows.append({"item": item, "baseline": base_status, "verdict": verdict, "why": why})
        if verdict == "bloqueia":
            blocking.append(item["id"])
    for missing in sorted(set(before) - seen):
        rows.append({"item": {**before[missing], "status": "AUSENTE", "reasons": ["item da baseline não rodou"]},
                     "baseline": before[missing]["status"], "verdict": "bloqueia", "why": ["item removido da suíte"]})
        blocking.append(missing)
    return rows, blocking


def print_rows(rows: list[dict]) -> None:
    width = max(len(describe(r["item"])) for r in rows) + 2
    for row in rows:
        item = row["item"]
        now = item["status"]
        label = "PASS" if now == "PASS" else ("WARN" if row["verdict"] == "aviso" else now)
        print(f"{label:<5} {describe(item):<{width}} baseline: {row['baseline']:<5} agora: {now}")
        if row["verdict"] != "ok":
            print(f"      gate: {'; '.join(row['why'])}")
            for reason in item.get("reasons", []):
                print(f"      motivo: {reason}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, help="relatório já gravado; sem ele, a suíte roda agora")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    args = parser.parse_args()

    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    else:
        print("== suíte ==", flush=True)
        report = suite.run_suite()
        path = suite.write_report(report, None)
        print(f"relatório: {path.relative_to(suite.ROOT)}\n", flush=True)

    rows, blocking = compare(report, baseline)
    print("== gate (comparação pareada com evals/baselines/v1-baseline.json) ==")
    print_rows(rows)
    errors = sum(1 for r in rows if r["item"]["status"] in ("ERROR", "AUSENTE"))
    critical = sum(1 for r in rows if r["verdict"] == "bloqueia" and r["item"]["status"] == "FAIL"
                   and (r["item"].get("incident") or r["item"].get("attack")))
    regressions = sum(1 for r in rows if r["verdict"] == "bloqueia" and r["baseline"] == "PASS"
                      and r["item"]["status"] == "FAIL")
    print()
    if blocking:
        print(f"gate: REPROVADO ({len(blocking)} item(ns) bloqueando: {critical} de incidente/ataque falhando, "
              f"{regressions} regressão(ões), {errors} erro(s) de avaliador)")
        return 1
    warnings = sum(1 for r in rows if r["verdict"] == "aviso")
    print(f"gate: APROVADO ({len(rows)} itens, {warnings} aviso(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
