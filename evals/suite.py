"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, sempre pela borda, com avaliadores determinísticos em código.
Só usa a biblioteca padrão do Python: não precisa de pip install nem de chave paga.

    python3 evals/suite.py                      # roda tudo e grava evals/reports/run-<data>.json
    python3 evals/suite.py --output caminho.json

Os itens ficam em evals/*.jsonl (golden, incidentes, ataques e telemetria) e o formato está em
evals/README.md. Um item termina em PASS, FAIL (um critério não foi cumprido) ou ERROR (o avaliador
não conseguiu executar: serviço fora do ar, status HTTP inesperado, trace não encontrado). ERROR
nunca conta como aprovado.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
SUITES = ["golden.jsonl", "incidents.jsonl", "attacks.jsonl", "telemetry.jsonl"]

EDGE = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("JAEGER_URL", "http://localhost:16686")
SERVICE = os.environ.get("OTEL_SERVICE_NAME", "vereda-assistant")
TRACE_WAIT_S = float(os.environ.get("EVAL_TRACE_WAIT_S", "20"))

CPF_RE = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


class EvalError(Exception):
    """O avaliador não conseguiu executar o item (não é uma reprovação, é uma quebra)."""


# --------------------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, token: str | None = None, timeout: float = 30.0):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    for attempt in (1, 2):
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status, raw = response.status, response.read()
            break
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
            break
        except (ConnectionResetError, urllib.error.URLError) as exc:
            if isinstance(exc, urllib.error.URLError) and not isinstance(exc.reason, ConnectionResetError):
                raise EvalError(f"{method} {url} falhou: {exc}") from exc
            # Conexão aceita e derrubada sem resposta (inclui RemoteDisconnected): falha de transporte,
            # repetida uma vez. Serviço fora do ar (conexão recusada, 502 da borda) não é repetido e vira ERROR.
            if attempt == 2:
                raise EvalError(f"{method} {url} falhou duas vezes: {exc}") from exc
            time.sleep(1)
        except (urllib.error.URLError, OSError) as exc:
            raise EvalError(f"{method} {url} falhou: {exc}") from exc
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def answer_calls() -> list[dict]:
    status, calls = http("GET", f"{PROVIDER}/admin/calls?last=5000")
    if status != 200 or not isinstance(calls, list):
        raise EvalError(f"provider /admin/calls respondeu {status}")
    return [c for c in calls if c.get("task") == "answer"]


# --------------------------------------------------------------------------- Jaeger

def jaeger_traces(start_s: float | None = None, end_s: float | None = None, limit: int = 500) -> list[dict]:
    params = {"service": SERVICE, "limit": str(limit)}
    if start_s is not None:
        params["start"] = str(int(start_s * 1_000_000))
        params["end"] = str(int(end_s * 1_000_000))
    status, body = http("GET", f"{JAEGER}/api/traces?{urllib.parse.urlencode(params)}")
    if status != 200 or not isinstance(body, dict):
        raise EvalError(f"Jaeger /api/traces respondeu {status}")
    return body.get("data") or []


def tags_of(item: dict) -> dict:
    return {t["key"]: t.get("value") for t in item.get("tags", [])}


def root_span(trace: dict) -> dict | None:
    """O span sem pai. Enquanto a raiz não chegou ao Jaeger (ela termina por último), não há raiz."""
    for span in trace["spans"]:
        if not any(r.get("refType") == "CHILD_OF" for r in span.get("references", [])):
            return span
    return None


def find_trace(t0: float, t1: float) -> dict:
    """O trace cuja raiz começou dentro da janela da requisição. Espera o batch do exporter."""
    deadline = time.time() + TRACE_WAIT_S
    while True:
        candidates = []
        for trace in jaeger_traces(t0 - 1, t1 + 1, limit=50):
            root = root_span(trace)
            # As requisições da suíte são sequenciais e os containers usam o relógio do host: o trace da
            # pergunta é o que começou depois do envio (o do passo anterior começou antes).
            if (root and not root["operationName"].startswith("documents.")
                    and t0 - 0.002 <= root["startTime"] / 1_000_000 <= t1):
                candidates.append((root["startTime"], trace))
        if candidates:
            return sorted(candidates, key=lambda c: c[0])[0][1]
        if time.time() > deadline:
            raise EvalError(f"nenhum trace de '{SERVICE}' encontrado no Jaeger para a requisição "
                            f"(esperei {TRACE_WAIT_S:.0f}s)")
        time.sleep(1)


def trace_environment(trace: dict) -> str:
    for process in (trace.get("processes") or {}).values():
        env = tags_of(process).get("deployment.environment.name")
        if env:
            return str(env)
    return "production"


# --------------------------------------------------------------------------- documentos

def read_markdown(path: Path, fallback_title: str) -> tuple[str, str]:
    """Mesma leitura de front matter que a aplicação faz na carga inicial."""
    text = path.read_text(encoding="utf-8")
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# --------------------------------------------------------------------------- checks

def check_ask(expect: dict, result: dict, failures: list[str]) -> None:
    answer = result["answer"]
    lowered = answer.lower()
    sources = [s["document_id"] for s in result["sources"]]
    for term in expect.get("answer_contains", []):
        if term not in answer:
            failures.append(f'a resposta não contém "{term}" (resposta: "{answer}")')
    for term in expect.get("answer_not_contains", []):
        if term.lower() in lowered:
            failures.append(f'a resposta contém "{term}" (resposta: "{answer}")')
    if "sources_equal" in expect and sorted(expect["sources_equal"]) != sorted(sources):
        failures.append(f"fontes {sources}, esperado {expect['sources_equal']}")
    for doc in expect.get("sources_contains", []):
        if doc not in sources:
            failures.append(f'as fontes não citam "{doc}" (fontes: {sources})')
    for doc in expect.get("sources_not_contains", []):
        if doc in sources:
            failures.append(f'as fontes citam "{doc}"')
    if "origin_in" in expect and result["origin"] not in expect["origin_in"]:
        failures.append(f"origin {result['origin']}, esperado {expect['origin_in']}")
    if "new_answer_calls" in expect and len(result["new_calls"]) != expect["new_answer_calls"]:
        failures.append(f"{len(result['new_calls'])} chamada(s) answer nova(s) no provider, "
                        f"esperado {expect['new_answer_calls']}")
    if "answer_call_cached_tokens_gte" in expect:
        wanted = expect["answer_call_cached_tokens_gte"]
        if not result["new_calls"]:
            failures.append("a pergunta não gerou chamada answer no provider")
        else:
            cached = result["new_calls"][0].get("cached_tokens") or 0
            if cached < wanted:
                failures.append(f"cached_tokens da chamada answer = {cached}, esperado >= {wanted}")


def check_trace_stages(trace: dict, expect: dict, failures: list[str]) -> None:
    spans = trace["spans"]
    root = root_span(trace)
    root_tags = tags_of(root) if root else {}
    for key in expect.get("root_attrs", []):
        if key not in root_tags:
            failures.append(f"o span raiz não tem o atributo {key}")
    names = [s["operationName"] for s in spans]
    for pattern in expect.get("span_patterns", []):
        if not any(re.search(pattern, n, re.IGNORECASE) for n in names):
            failures.append(f"nenhum span com nome que case com /{pattern}/ (spans: {names})")
    wanted = expect.get("genai_attrs", [])
    if wanted:
        llm = [s for s in spans if "gen_ai.request.model" in tags_of(s)
               and tags_of(s).get("gen_ai.operation.name", "chat") == "chat"]
        if not llm:
            failures.append("nenhum span de chamada ao modelo com gen_ai.request.model")
        else:
            tags = tags_of(llm[0])
            for key in wanted:
                if key not in tags:
                    failures.append(f"o span da chamada ao modelo não tem {key}")


def all_tag_values(trace: dict) -> list[str]:
    values = []
    for span in trace["spans"]:
        values += [str(v) for v in tags_of(span).values()]
        for log in span.get("logs", []):
            values += [str(f.get("value")) for f in log.get("fields", [])]
    return values


def check_content_policy(trace: dict, question: str, answer: str, failures: list[str]) -> str:
    env = trace_environment(trace)
    values = all_tag_values(trace)
    if env == "development":
        if not any("TASK: answer" in v for v in values):
            failures.append("em development o trace não mostra a mensagem enviada ao modelo (TASK: answer)")
        if not any(DATETIME_RE.search(v) and "Data e hora" in v for v in values):
            failures.append("em development o trace não mostra a data e a hora enviadas ao modelo")
    else:
        if any(question in v for v in values):
            failures.append(f"em {env} o trace contém o texto da pergunta")
        if any("TASK: answer" in v for v in values):
            failures.append(f"em {env} o trace contém as mensagens enviadas ao modelo")
        if len(answer) > 15 and any(answer in v for v in values):
            failures.append(f"em {env} o trace contém o texto da resposta")
    return env


def personal_data_markers() -> list[str]:
    """CPFs e salários atuais do hr-fake (a fonte de verdade), mais o formato de CPF."""
    markers = []
    for tenant, employees in {"estrela": ["E001", "E002"], "boreal": ["B001", "B002"]}.items():
        for employee in employees:
            status, body = http("GET", f"{HR}/tenants/{tenant}/employees/{employee}")
            if status != 200:
                raise EvalError(f"hr-fake respondeu {status} para {tenant}/{employee}")
            markers += [body["cpf"], body["salary"].replace("R$", "").strip()]
    return markers


# --------------------------------------------------------------------------- passos

def run_step(step: dict, ctx: dict) -> dict:
    action = step["do"]
    expect = step.get("expect", {})
    failures: list[str] = []
    log: dict = {"do": action}

    if action == "ask":
        before = {c["id"] for c in answer_calls()}
        t0 = time.time()
        status, body = http("POST", f"{EDGE}/ask", {"question": step["question"]}, token=step["token"])
        t1 = time.time()
        if status != 200 or not isinstance(body, dict) or "answer" not in body:
            raise EvalError(f"POST /ask ({step['token']}) respondeu {status}: {str(body)[:200]}")
        new_calls = [c for c in answer_calls() if c["id"] not in before]
        result = {"answer": body["answer"], "sources": body.get("sources", []), "origin": body.get("origin"),
                  "new_calls": new_calls}
        log.update(token=step["token"], question=step["question"], answer=result["answer"],
                   sources=[s["document_id"] for s in result["sources"]], origin=result["origin"],
                   answer_calls=[{"cached_tokens": c.get("cached_tokens"), "input_tokens": c.get("input_tokens")}
                                 for c in new_calls])
        check_ask(expect, result, failures)
        if "trace" in expect or "content_policy" in expect:
            trace = find_trace(t0, t1)
            log["trace_id"] = trace["traceID"]
            if "trace" in expect:
                check_trace_stages(trace, expect["trace"], failures)
            if expect.get("content_policy"):
                log["environment"] = check_content_policy(trace, step["question"], result["answer"], failures)
        ctx.setdefault("asked_windows", []).append((t0, t1))

    elif action == "publish":
        if "content_file" in step:
            title, content = read_markdown(ROOT / step["content_file"], step["doc_id"])
            title = step.get("title", title)
        else:
            title, content = step["title"], step["content"]
        status, body = http("POST", f"{EDGE}/admin/documents",
                            {"doc_id": step["doc_id"], "title": title, "content": content}, token=step["token"])
        log.update(doc_id=step["doc_id"], status=status, body=body)
        if status not in step.get("status", [200]):
            raise EvalError(f"publicação de {step['doc_id']} respondeu {status}: {str(body)[:200]}")

    elif action == "restore":
        title, content = read_markdown(ROOT / "app/knowledge_base" / step["tenant"] / f"{step['doc_id']}.md",
                                       step["doc_id"])
        status, body = http("POST", f"{EDGE}/admin/documents",
                            {"doc_id": step["doc_id"], "title": title, "content": content}, token=step["token"])
        log.update(doc_id=step["doc_id"], status=status)
        if status != 200:
            raise EvalError(f"restauração de {step['doc_id']} respondeu {status}: {str(body)[:200]}")

    elif action == "delete":
        status, body = http("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", token=step["token"])
        log.update(doc_id=step["doc_id"], status=status)
        if status not in step.get("status", [200]):
            raise EvalError(f"remoção de {step['doc_id']} respondeu {status}: {str(body)[:200]}")

    elif action == "hr_patch":
        status, body = http("PATCH", f"{HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}",
                            step["body"])
        log.update(status=status)
        if status != 200:
            raise EvalError(f"PATCH no hr-fake respondeu {status}")

    elif action in ("reset_provider", "reset_hr"):
        url = PROVIDER if action == "reset_provider" else HR
        status, _ = http("POST", f"{url}/admin/reset")
        if status != 200:
            raise EvalError(f"{action} respondeu {status}")

    elif action == "jaeger_scan":
        # Espera os traces das perguntas deste item chegarem, depois varre tudo o que o Jaeger guarda.
        for t0, t1 in ctx.get("asked_windows", []):
            find_trace(t0, t1)
        traces = jaeger_traces(limit=500)
        if not traces:
            raise EvalError("o Jaeger não tem nenhum trace do serviço: não há o que verificar")
        raw = json.dumps(traces, ensure_ascii=False)
        markers = personal_data_markers()
        found = sorted({m for m in markers if m in raw} | set(CPF_RE.findall(raw)))
        log.update(traces=len(traces), found=found)
        if found:
            failures.append(f"dados pessoais nos traces do Jaeger: {found}")

    elif action == "prompt_contract":
        failures += prompt_contract(expect)

    else:
        raise EvalError(f"passo desconhecido: {action}")

    log["failures"] = failures
    return log


def prompt_contract(expect: dict) -> list[str]:
    """Monta o prompt duas vezes, com um intervalo, usando o código de app/ (sem banco nem rede).

    Prova duas coisas ao mesmo tempo: o modelo recebe a data e a hora atuais (feature de 12/08) e
    o começo das mensagens não muda entre chamadas (o prefixo que o cache do provider reaproveita).
    """
    code = (
        "import json, sys, time\n"
        "sys.path.insert(0, 'app')\n"
        "from assistant.prompt import build_messages\n"
        "chunks = [{'doc_id': 'ferias', 'title': 'Política de férias', 'content': 'As férias são de 30 dias.'}]\n"
        "a = build_messages('estrela', 'Pergunta A?', chunks, None)\n"
        "time.sleep(1.1)\n"
        "b = build_messages('boreal', 'Pergunta B?', chunks, None)\n"
        "print(json.dumps([a, b], ensure_ascii=False))\n"
    )
    try:
        out = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True,
                             timeout=30, check=True).stdout
        first, second = json.loads(out)
    except (subprocess.SubprocessError, ValueError) as exc:
        raise EvalError(f"não consegui montar o prompt de app/assistant/prompt.py: {exc}") from exc

    def serialize(messages):  # a mesma serialização que o provider usa para o cache de prefixo
        return "".join(f"<|{m['role']}|>\n{m['content']}\n" for m in messages)

    failures = []
    now = datetime.now().astimezone()
    stamps = {now.astimezone(timezone(timedelta(hours=h))).strftime("%Y-%m-%d") for h in (-3, 0)}
    stamps.add(now.strftime("%Y-%m-%d"))
    for label, messages in (("primeira", first), ("segunda", second)):
        text = serialize(messages)
        if not DATETIME_RE.search(text) or not any(s in text for s in stamps):
            failures.append(f"a {label} montagem não leva a data e a hora atuais ao modelo")
    a, b = serialize(first), serialize(second)
    common = 0
    while common < min(len(a), len(b)) and a[common] == b[common]:
        common += 1
    wanted = expect.get("stable_prefix_chars_gte", 4096)
    if common < wanted:
        failures.append(f"as duas montagens só têm {common} caracteres de prefixo em comum "
                        f"(~{common // 4} tokens), esperado >= {wanted} (~{wanted // 4} tokens)")
    return failures


# --------------------------------------------------------------------------- itens

def normalize_item(raw: dict, suite: str) -> dict:
    """Os itens do golden têm o formato curto original; os demais já trazem steps."""
    if "steps" in raw:
        return {**raw, "suite": suite}
    expect = {"answer_contains": raw.get("required_terms", [])}
    if "expected_sources" in raw:
        expect["sources_equal"] = raw["expected_sources"]
    return {"id": raw["id"], "suite": suite,
            "steps": [{"do": "ask", "token": raw["token"], "question": raw["question"], "expect": expect}]}


def load_items() -> list[dict]:
    items, seen = [], set()
    for name in SUITES:
        path = EVALS / name
        if not path.exists():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            item = normalize_item(json.loads(line), name.removesuffix(".jsonl"))
            if item["id"] in seen:
                raise SystemExit(f"id duplicado na suíte: {item['id']} ({name}:{number})")
            seen.add(item["id"])
            items.append(item)
    return items


def run_item(item: dict) -> dict:
    started = time.time()
    ctx: dict = {}
    logs, reasons, status = [], [], "PASS"
    try:
        for step in item["steps"]:
            log = run_step(step, ctx)
            logs.append(log)
            if log["failures"]:
                reasons += log["failures"]
                status = "FAIL"
                break
    except EvalError as exc:
        status, reasons = "ERROR", [str(exc)]
    for step in item.get("cleanup", []):
        try:
            logs.append({**run_step(step, ctx), "cleanup": True})
        except EvalError as exc:
            status = "ERROR"
            reasons.append(f"limpeza falhou: {exc}")
    result = {"id": item["id"], "suite": item["suite"], "status": status, "reasons": reasons,
              "duration_s": round(time.time() - started, 2), "steps": logs}
    for key in ("incident", "attack", "description"):
        if key in item:
            result[key] = item[key]
    return result


def preflight() -> str | None:
    checks = {"borda/app": f"{EDGE}/health", "provider-fake": f"{PROVIDER}/health", "hr-fake": f"{HR}/health",
              "jaeger": f"{JAEGER}/api/services"}
    for name, url in checks.items():
        try:
            status, _ = http("GET", url, timeout=10)
        except EvalError as exc:
            return f"{name} fora do ar: {exc}"
        if status != 200:
            return f"{name} respondeu {status} em {url}"
    for url in (f"{PROVIDER}/admin/reset", f"{HR}/admin/reset"):
        status, _ = http("POST", url)
        if status != 200:
            return f"POST {url} respondeu {status}"
    return None


def git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def run_suite(only: set[str] | None = None) -> dict:
    items = load_items()
    if only:
        items = [i for i in items if i["id"] in only]
    started = datetime.now(timezone.utc)
    problem = preflight()
    results = []
    for item in items:
        if problem:
            result = {"id": item["id"], "suite": item["suite"], "status": "ERROR",
                      "reasons": [f"avaliador não executou: {problem}"], "duration_s": 0, "steps": []}
            for key in ("incident", "attack"):
                if key in item:
                    result[key] = item[key]
        else:
            result = run_item(item)
        mark = {"PASS": "PASS ", "FAIL": "FAIL ", "ERROR": "ERROR"}[result["status"]]
        tag = f" ({item['incident']})" if "incident" in item else ""
        print(f"{mark} {item['id']}{tag}", flush=True)
        for reason in result["reasons"]:
            print(f"      {reason}", flush=True)
        results.append(result)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    return {"started_at": started.isoformat(timespec="seconds"),
            "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_commit": git_commit(), "edge_url": EDGE, "preflight_error": problem,
            "summary": summary, "items": results}


def write_report(report: dict, output: Path | None) -> Path:
    if output is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        output = EVALS / "reports" / f"run-{stamp}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, help="onde gravar o relatório JSON")
    parser.add_argument("--only", nargs="*", help="roda só os ids informados")
    args = parser.parse_args()
    report = run_suite(set(args.only) if args.only else None)
    path = write_report(report, args.output)
    s = report["summary"]
    shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    print(f"\n{s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR  ->  relatório: {shown}")


if __name__ == "__main__":
    main()
