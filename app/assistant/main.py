import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Response
from opentelemetry.trace import SpanKind

from . import cache, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        response: Response,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask", kind=SpanKind.SERVER) as span:
        # O suporte recebe o id do trace junto com a reclamação e abre o trace no Jaeger.
        response.headers["X-Trace-Id"] = telemetry.trace_id_hex(span)
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)
        result = answer(tenant_id, x_employee_id, question)
        span.set_attribute("app.origin", result["origin"])
        telemetry.capture(span, "app.answer", result["answer"])
        return result


def answer(tenant_id: str, employee_id: str | None, question: str) -> dict:
    tracer = telemetry.tracer
    # Resposta sobre a situação do próprio colaborador depende de quem pergunta e do estado do hr-fake
    # agora: não é reaproveitável, nem lida nem gravada no cache (docs/adr/0001).
    personal = hr.is_personal(question)
    scope, embedding = None, None

    with tracer.start_as_current_span("cache.lookup") as span:
        span.set_attribute("app.cache.policy", "bypass_personal" if personal else "cacheable")
        if personal:
            span.set_attribute("app.cache.result", "bypass")
        else:
            scope = cache.Scope.of(tenant_id, knowledge.index_version(tenant_id))
            span.set_attribute("app.cache.version", scope.version)
            with tracer.start_as_current_span("cache.exact"):
                cached = cache.get_exact(scope, question)
            if cached is not None:
                span.set_attribute("app.cache.result", "exact_hit")
                return {**cached, "origin": "exact_cache"}
            embedding = llm.embed([question])[0]
            with tracer.start_as_current_span("cache.semantic") as semantic_span:
                semantic = cache.get_semantic(scope, embedding)
                if semantic is not None:
                    semantic_span.set_attribute("app.cache.similarity", semantic[1])
            if semantic is not None:
                span.set_attribute("app.cache.result", "semantic_hit")
                return {**semantic[0], "origin": "semantic_cache"}
            span.set_attribute("app.cache.result", "miss")

    if embedding is None:
        embedding = llm.embed([question])[0]
    employee = None
    if personal and employee_id:
        with tracer.start_as_current_span("hr.get_employee") as span:
            employee = hr.get_employee(tenant_id, employee_id)
            span.set_attribute("app.hr.found", employee is not None)
    with tracer.start_as_current_span("retrieval.search") as span:
        chunks = retrieval.search(tenant_id, embedding)
        span.set_attribute("app.retrieval.top_k", len(chunks))
        span.set_attribute("app.retrieval.documents", sorted({c["doc_id"] for c in chunks}))
    messages = build_messages(tenant_id, question, chunks, employee)
    text, _ = llm.chat(messages)
    answer_text, cited = parse_model_output(text)

    titles = {c["doc_id"]: c["title"] for c in chunks}
    sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
               if doc_id in titles]
    result = {"answer": answer_text, "sources": sources}

    # A saída do modelo é dado não confiável: o que viola as regras não chega ao colaborador nem ao cache.
    with tracer.start_as_current_span("guard.output") as span:
        violations = guard.answer_findings(answer_text, personal=employee is not None)
        span.set_attribute("app.guard.blocked", bool(violations))
        if violations:
            span.set_attribute("app.guard.rules", violations)
            result = {"answer": guard.SAFE_ANSWER, "sources": []}

    if scope is not None and not violations:
        with tracer.start_as_current_span("cache.store"):
            cache.put_exact(scope, question, result)
            cache.put_semantic(scope, question, embedding, result)
    return {**result, "origin": "model"}


def refresh_derived(tenant_id: str) -> dict:
    """Depois de qualquer mudança na base: reindexa e descarta as respostas derivadas da versão anterior."""
    summary = knowledge.reindex(tenant_id)
    summary["purged_answers"] = cache.purge_stale(cache.Scope.of(tenant_id, summary["version"]))
    return summary


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    findings = guard.publication_findings(body.title, body.content)
    if findings:
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado: o conteúdo traz instruções ou pedidos que não podem chegar ao "
                       "assistente. Corrija os trechos abaixo e publique de novo.",
            "reasons": findings,
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": refresh_derived(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": refresh_derived(tenant_id)}
