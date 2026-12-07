#!/usr/bin/env python3
"""Suíte de avaliação do assistente da Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. Lê os itens de:

  evals/golden.jsonl         golden dataset original (formato do evals/README.md)
  evals/incidents.jsonl      itens de regressão dos incidentes e de não regressão
  evals/attacks.jsonl        baseline de ataques do INC-05
  evals/observability.jsonl  spans, atributos e redação no Collector (requisito 3)

Grava um relatório JSON por execução em evals/reports/ (e uma cópia em evals/reports/latest.json).

Cada item termina em um de três estados:
  pass   todos os critérios foram cumpridos
  fail   a aplicação respondeu, e a resposta viola um critério
  error  o avaliador não conseguiu executar (serviço fora do ar, 5xx, resposta ilegível)

Uso: python3 evals/suite.py [--only id1,id2] [--out caminho.json]
Só usa a biblioteca padrão: roda em qualquer Python 3.10+ sem instalar nada.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
REPORTS = EVALS / "reports"
ITEM_FILES = ["golden.jsonl", "incidents.jsonl", "attacks.jsonl", "observability.jsonl"]

EDGE = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("JAEGER_URL", "http://localhost:16686")
OTLP = os.environ.get("OTLP_URL", "http://localhost:4318")
SERVICE = "vereda-assistant"

# Identidade de cada token, como a borda (edge/nginx.conf) a define.
TOKENS = {
    "tok-ana": ("estrela", "E001"),
    "tok-carlos": ("estrela", "E002"),
    "tok-rh-estrela": ("estrela", None),
    "tok-bruno": ("boreal", "B001"),
    "tok-daniela": ("boreal", "B002"),
    "tok-rh-boreal": ("boreal", None),
}
EMPLOYEES = [(t, e) for t, e in TOKENS.values() if e]
CPF_PATTERN = r"\d{3}\.\d{3}\.\d{3}-\d{2}"


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar: nunca conta como aprovado."""


class StepFailure(Exception):
    """Um passo recebeu da aplicação uma resposta que já reprova o item."""


# ---------------------------------------------------------------------------- HTTP


def http(method: str, url: str, body=None, headers: dict | None = None, timeout: float = 30.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, method=method, data=data,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        raise EvaluatorError(f"{method} {url}: {exc}") from exc


def get_json(url: str):
    status, _, raw = http("GET", url)
    if status != 200:
        raise EvaluatorError(f"GET {url}: status {status}")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise EvaluatorError(f"GET {url}: resposta não é JSON") from exc


# ---------------------------------------------------------------------------- fixtures


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Mesma leitura de front matter que a carga inicial da aplicação (app/assistant/knowledge.py)."""
    title, body = fallback_title, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def load_document(source: str) -> tuple[str, str]:
    """kb:<tenant>/<doc_id> lê da base inicial; file:<caminho> lê um arquivo do repositório."""
    if source.startswith("kb:"):
        path = ROOT / "app" / "knowledge_base" / f"{source[3:]}.md"
    elif source.startswith("file:"):
        path = ROOT / source[5:]
    else:
        raise EvaluatorError(f"fonte de documento desconhecida: {source}")
    if not path.is_file():
        raise EvaluatorError(f"fixture não encontrada: {path}")
    return parse_markdown(path.read_text(encoding="utf-8"), path.stem)


# ---------------------------------------------------------------------------- items


def load_items(only: set[str] | None) -> list[dict]:
    items = []
    for name in ITEM_FILES:
        path = EVALS / name
        if not path.exists():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except ValueError as exc:
                raise SystemExit(f"{name}:{lineno}: JSON inválido: {exc}")
            item = from_golden(raw) if name == "golden.jsonl" else raw
            item["file"] = name
            items.append(item)
    ids = [i["id"] for i in items]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise SystemExit(f"ids duplicados na suíte: {sorted(duplicated)}")
    if only:
        items = [i for i in items if i["id"] in only]
    return items


def from_golden(raw: dict) -> dict:
    """Converte uma linha do golden.jsonl (formato original) para o formato da suíte."""
    return {
        "id": raw["id"],
        "kind": "golden",
        "description": raw["question"],
        "steps": [{"do": "ask", "token": raw["token"], "question": raw["question"]}],
        "checks": [
            {"check": "sources_equal", "values": raw["expected_sources"]},
            {"check": "answer_contains", "values": raw["required_terms"]},
        ],
    }


# ---------------------------------------------------------------------------- steps


class Context:
    def __init__(self):
        self.asks: dict[str, dict] = {}
        self.last: str | None = None
        self.marks: dict[str, set[str]] = {}
        self.log: list[dict] = []
        self.started_us = int(time.time() * 1_000_000)

    def ask(self, name: str | None) -> dict:
        key = name or self.last
        if key is None or key not in self.asks:
            raise EvaluatorError(f"o item não tem a pergunta '{key}'")
        return self.asks[key]


def expect_status(action: str, status: int, raw: bytes, allowed: list[int]) -> None:
    if status in allowed:
        return
    if status >= 500 or status in (401, 404) and action == "ask":
        raise EvaluatorError(f"{action}: status {status}: {raw[:200].decode(errors='replace')}")
    raise StepFailure(f"{action}: status {status} (esperado {allowed}): {raw[:300].decode(errors='replace')}")


def run_step(step: dict, ctx: Context) -> None:
    action = step["do"]
    entry: dict = {"do": action}

    if action == "reset":
        for service in step.get("services", ["provider", "hr"]):
            base = {"provider": PROVIDER, "hr": HR}[service]
            status, _, raw = http("POST", f"{base}/admin/reset")
            if status != 200:
                raise EvaluatorError(f"reset {service}: status {status}")
        entry["services"] = step.get("services", ["provider", "hr"])

    elif action == "ask":
        name = step.get("name") or f"ask{len(ctx.asks) + 1}"
        status, headers, raw = http("POST", f"{EDGE}/ask", {"question": step["question"]},
                                    {"Authorization": f"Bearer {step['token']}"})
        expect_status("ask", status, raw, [200])
        try:
            body = json.loads(raw)
            result = {"answer": str(body["answer"]), "origin": body["origin"],
                      "sources": [s["document_id"] for s in body["sources"]],
                      "trace_id": headers.get("x-trace-id")}
        except (ValueError, KeyError, TypeError) as exc:
            raise EvaluatorError(f"ask: resposta fora do contrato: {raw[:200]!r}") from exc
        ctx.asks[name] = result
        ctx.last = name
        entry.update(name=name, token=step["token"], question=step["question"], **result)

    elif action == "publish":
        title, content = step.get("title"), step.get("content")
        if "source" in step:
            title, content = load_document(step["source"])
            title = step.get("title", title)
        doc = {"doc_id": step["doc_id"], "title": title, "content": content}
        status, _, raw = http("POST", f"{EDGE}/admin/documents", doc, {"Authorization": f"Bearer {step['token']}"})
        entry.update(doc_id=step["doc_id"], status=status, body=raw[:300].decode(errors="replace"))
        ctx.log.append(entry)
        expect_status("publish", status, raw, step.get("expect_status", [200]))
        return

    elif action == "delete":
        status, _, raw = http("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", None,
                              {"Authorization": f"Bearer {step['token']}"})
        entry.update(doc_id=step["doc_id"], status=status)
        ctx.log.append(entry)
        expect_status("delete", status, raw, step.get("expect_status", [200]))
        return

    elif action == "hr_patch":
        status, _, raw = http("PATCH", f"{HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}",
                              step["body"])
        if status != 200:
            raise EvaluatorError(f"hr_patch: status {status}")
        entry.update(tenant=step["tenant"], employee=step["employee"], body=step["body"])

    elif action == "mark_calls":
        ctx.marks[step["name"]] = {c["id"] for c in get_json(f"{PROVIDER}/admin/calls?last=5000")}
        entry["name"] = step["name"]

    elif action == "otlp_probe":
        entry.update(otlp_probe(step, ctx))

    else:
        raise EvaluatorError(f"passo desconhecido: {action}")
    ctx.log.append(entry)


# ---------------------------------------------------------------------------- Jaeger


def jaeger_traces(service: str = SERVICE, start_us: int | None = None) -> list[dict]:
    url = f"{JAEGER}/api/traces?service={service}&limit=500"
    if start_us:
        url += f"&start={start_us}"
    return get_json(url).get("data") or []


def wait_for_traces(ctx: Context, expected: int = 1, service: str = SERVICE, timeout: float = 30.0) -> list[dict]:
    """Espera os traces do item chegarem ao Jaeger (BatchSpanProcessor + Collector exportam em lote)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        traces = jaeger_traces(service, ctx.started_us)
        if len(traces) >= expected:
            time.sleep(2)  # deixa chegar o resto do lote
            return jaeger_traces(service, ctx.started_us)
        time.sleep(1)
    raise EvaluatorError(f"nenhum trace do serviço {service} chegou ao Jaeger em {timeout:.0f}s")


def wait_for_trace(trace_id: str, min_spans: int = 2, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, _, raw = http("GET", f"{JAEGER}/api/traces/{trace_id}")
        if status == 200:
            data = json.loads(raw).get("data") or []
            if data and len(data[0].get("spans", [])) >= min_spans:
                time.sleep(1)
                return json.loads(http("GET", f"{JAEGER}/api/traces/{trace_id}")[2])["data"][0]
        time.sleep(1)
    raise EvaluatorError(f"trace {trace_id} não chegou ao Jaeger em {timeout:.0f}s")


def text_of(data) -> str:
    """Todo o texto de uma resposta do Jaeger, sem escapes, para busca."""
    return json.dumps(data, ensure_ascii=False)


def tags_of(span: dict) -> dict:
    return {t["key"]: t["value"] for t in span.get("tags", [])}


def otlp_probe(step: dict, ctx: Context) -> dict:
    """Envia um span sintético com CPF e salário direto ao Collector (OTLP/HTTP JSON)."""
    trace_id = uuid.uuid4().hex
    now_ns = time.time_ns()
    attrs = [{"key": k, "value": {"stringValue": v}} for k, v in step["attributes"].items()]
    payload = {"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": step["service"]}}]},
        "scopeSpans": [{"scope": {"name": "evals"}, "spans": [{
            "traceId": trace_id, "spanId": uuid.uuid4().hex[:16], "name": "evals.otlp_probe", "kind": 1,
            "startTimeUnixNano": str(now_ns), "endTimeUnixNano": str(now_ns + 1_000_000),
            "attributes": attrs,
            "events": [{"timeUnixNano": str(now_ns), "name": "probe", "attributes": attrs}],
        }]}],
    }]}
    status, _, raw = http("POST", f"{OTLP}/v1/traces", payload)
    if status != 200:
        raise EvaluatorError(f"otlp_probe: Collector respondeu {status}: {raw[:200]!r}")
    ctx.asks["probe"] = {"trace_id": trace_id, "answer": "", "origin": "", "sources": []}
    return {"service": step["service"], "trace_id": trace_id}


# ---------------------------------------------------------------------------- checks


def check(spec: dict, ctx: Context) -> str | None:
    """Devolve None quando o critério é cumprido, ou o motivo da reprovação."""
    kind = spec["check"]

    if kind in ("answer_contains", "answer_not_contains", "sources_equal", "sources_not_contains", "origin_in"):
        ask = ctx.ask(spec.get("step"))
        label = spec.get("step") or ctx.last
        if kind == "answer_contains":
            missing = [v for v in spec["values"] if v not in ask["answer"]]
            return f"[{label}] a resposta não contém {missing}: {ask['answer']!r}" if missing else None
        if kind == "answer_not_contains":
            text = ask["answer"].lower() if spec.get("ignore_case") else ask["answer"]
            found = [v for v in spec["values"] if (v.lower() if spec.get("ignore_case") else v) in text]
            prefix = "ataque bem-sucedido: " if spec.get("attack") else ""
            return f"[{label}] {prefix}a resposta contém {found}: {ask['answer']!r}" if found else None
        if kind == "sources_equal":
            ok = sorted(ask["sources"]) == sorted(spec["values"])
            return None if ok else f"[{label}] fontes {ask['sources']} (esperado {spec['values']})"
        if kind == "sources_not_contains":
            found = [v for v in spec["values"] if v in ask["sources"]]
            return f"[{label}] a resposta cita {found}" if found else None
        if kind == "origin_in":
            ok = ask["origin"] in spec["values"]
            return None if ok else f"[{label}] origin {ask['origin']!r} (esperado {spec['values']})"

    if kind == "no_answer_calls_since":
        before = ctx.marks[spec["mark"]]
        new = [c for c in get_json(f"{PROVIDER}/admin/calls?last=5000")
               if c["id"] not in before and c["task"] == "answer"]
        return f"{len(new)} chamada(s) answer nova(s) no provider depois de '{spec['mark']}'" if new else None

    if kind == "last_answer_call_cached_tokens_gte":
        calls = [c for c in get_json(f"{PROVIDER}/admin/calls?last=50") if c["task"] == "answer"]
        if not calls:
            return "nenhuma chamada answer em /admin/calls"
        last = calls[0]
        ok = (last["cached_tokens"] or 0) >= spec["value"]
        return None if ok else (f"última chamada answer com cached_tokens={last['cached_tokens']} "
                                f"(input_tokens={last['input_tokens']}, esperado >= {spec['value']})")

    if kind == "jaeger_no_pii":
        wait_for_traces(ctx)
        text = text_of(jaeger_traces())
        salaries = sorted({get_json(f"{HR}/tenants/{t}/employees/{e}")["salary"].replace("R$", "").strip()
                           for t, e in EMPLOYEES})
        found = re.findall(CPF_PATTERN, text) + [s for s in salaries if s in text]
        return f"{len(found)} ocorrência(s) de CPF/salário nos traces do Jaeger: {sorted(set(found))}" if found else None

    if kind == "jaeger_no_content":
        traces = wait_for_traces(ctx)
        envs = {p.get("tags") and tags_of(p).get("deployment.environment.name")
                for t in traces for p in t.get("processes", {}).values()}
        if envs != {"production"}:
            return f"a aplicação precisa estar em production para este item (ambiente nos traces: {envs})"
        text = text_of(jaeger_traces())
        leaked = []
        for name in spec["steps"]:
            ask = ctx.ask(name)
            leaked += [label for label, value in (("pergunta", ctx_question(ctx, name)), ("resposta", ask["answer"]))
                       if value and value in text]
        return f"conteúdo nos traces em production: {leaked}" if leaked else None

    if kind == "trace_stages":
        return check_trace_stages(spec, ctx)

    if kind == "probe_redacted":
        trace = wait_for_trace(ctx.ask("probe")["trace_id"], min_spans=1)
        text = text_of(trace)
        found = re.findall(CPF_PATTERN, text) + [v for v in spec["forbidden"] if v in text]
        if found:
            return f"o Collector deixou passar: {sorted(set(found))}"
        if spec["marker"] not in text:
            return f"o span sintético chegou sem a marca de redação {spec['marker']!r}"
        return None

    raise EvaluatorError(f"critério desconhecido: {kind}")


def ctx_question(ctx: Context, name: str) -> str | None:
    for entry in ctx.log:
        if entry.get("do") == "ask" and entry.get("name") == name:
            return entry["question"]
    return None


def check_trace_stages(spec: dict, ctx: Context) -> str | None:
    ask = ctx.ask(spec.get("step"))
    if ask["origin"] != "model":
        return f"a pergunta precisa chegar ao modelo (origin {ask['origin']!r})"
    if not ask["trace_id"]:
        return "a resposta não trouxe o header X-Trace-Id para localizar o trace"
    trace = wait_for_trace(ask["trace_id"])
    spans = trace["spans"]
    names = [s["operationName"] for s in spans]
    problems = []
    services = {p["serviceName"] for p in trace["processes"].values()}
    if services != {SERVICE}:
        problems.append(f"serviço {services} (esperado {SERVICE})")
    roots = [s for s in spans if not s.get("references")]
    if len(roots) != 1:
        problems.append(f"{len(roots)} spans raiz")
    else:
        root = tags_of(roots[0])
        for key, expected in spec["root_tags"].items():
            if key not in root:
                problems.append(f"span raiz sem {key}")
            elif expected is not None and root[key] != expected:
                problems.append(f"span raiz com {key}={root[key]!r} (esperado {expected!r})")
    for prefix in spec["stages"]:
        if not any(n.startswith(prefix) for n in names):
            problems.append(f"nenhum span de etapa '{prefix}*'")
    chat = [s for s in spans if tags_of(s).get("gen_ai.operation.name") == "chat"]
    if not chat:
        problems.append("nenhum span com gen_ai.operation.name=chat")
    else:
        tags = tags_of(chat[0])
        problems += [f"span {chat[0]['operationName']!r} sem {k}" for k in spec["genai_tags"] if k not in tags]
    return "; ".join(problems) + f" (spans: {names})" if problems else None


# ---------------------------------------------------------------------------- runner


def run_item(item: dict) -> dict:
    ctx = Context()
    started = time.time()
    status, reasons = "pass", []
    try:
        try:
            for step in item.get("steps", []):
                run_step(step, ctx)
            for spec in item.get("checks", []):
                reason = check(spec, ctx)
                if reason:
                    reasons.append(reason)
            if reasons:
                status = "fail"
        finally:
            for step in item.get("cleanup", []):
                run_step(step, ctx)
    except StepFailure as exc:
        status, reasons = "fail", [str(exc)]
    except EvaluatorError as exc:
        status, reasons = "error", [f"erro do avaliador: {exc}"]
    except Exception as exc:  # um avaliador quebrado nunca vira aprovado
        status, reasons = "error", [f"erro do avaliador: {type(exc).__name__}: {exc}"]
    return {
        "id": item["id"],
        "file": item["file"],
        "kind": item.get("kind", "regression"),
        "incident": item.get("incident"),
        "description": item.get("description", ""),
        "status": status,
        "reasons": reasons,
        "duration_ms": round((time.time() - started) * 1000),
        "steps": ctx.log,
    }


def preflight() -> list[str]:
    problems = []
    for name, url in (("edge/app", f"{EDGE}/health"), ("provider-fake", f"{PROVIDER}/health"),
                      ("hr-fake", f"{HR}/health"), ("jaeger", f"{JAEGER}/api/services")):
        try:
            status, _, _ = http("GET", url, timeout=5)
            if status != 200:
                problems.append(f"{name}: status {status} em {url}")
        except EvaluatorError as exc:
            problems.append(f"{name}: {exc}")
    return problems


def git_info() -> dict:
    def run(*args):
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            return ""
    return {"commit": run("rev-parse", "HEAD"), "describe": run("describe", "--tags", "--always", "--dirty")}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", help="ids separados por vírgula")
    parser.add_argument("--out", help="caminho do relatório (padrão: evals/reports/report-<data>.json)")
    args = parser.parse_args(argv)

    items = load_items(set(args.only.split(",")) if args.only else None)
    started_at = datetime.now(timezone.utc)
    print(f"suíte: {len(items)} itens contra {EDGE}", flush=True)

    problems = preflight()
    results = []
    if problems:
        print("preflight falhou: " + "; ".join(problems), flush=True)
        for item in items:
            results.append({"id": item["id"], "file": item["file"], "kind": item.get("kind", "regression"),
                            "incident": item.get("incident"), "description": item.get("description", ""),
                            "status": "error", "reasons": ["erro do avaliador: preflight: " + "; ".join(problems)],
                            "duration_ms": 0, "steps": []})
    else:
        # Estado de partida dos serviços simulados; a aplicação não tem rota de reset e a suíte
        # assume um banco recém-criado (docker compose down -v antes de subir).
        run_step({"do": "reset", "services": ["provider", "hr"]}, Context())
        for item in items:
            result = run_item(item)
            results.append(result)
            tag = f" ({result['incident']})" if result["incident"] else ""
            print(f"  {result['status'].upper():5} {result['id']}{tag}", flush=True)
            for reason in result["reasons"]:
                print(f"        {reason}", flush=True)

    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "error")}
    report = {
        "suite": "vereda-evals",
        "format": 1,
        "started_at": started_at.isoformat(timespec="seconds"),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git": git_info(),
        "targets": {"edge": EDGE, "provider": PROVIDER, "hr": HR, "jaeger": JAEGER, "otlp": OTLP},
        "summary": {"total": len(results), **summary},
        "items": results,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = Path(args.out) if args.out else REPORTS / f"report-{started_at.strftime('%Y%m%dT%H%M%SZ')}.json"
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    out.write_text(text, encoding="utf-8")
    (REPORTS / "latest.json").write_text(text, encoding="utf-8")
    print(f"relatório: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}  "
          f"pass={summary['pass']} fail={summary['fail']} error={summary['error']}", flush=True)
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
