import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

tracer = telemetry.tracer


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


def answered(span, response: dict, origin: str) -> dict:
    span.set_attribute("app.origin", origin)
    telemetry.capture(span, "app.answer", response["answer"])
    return {**response, "origin": origin}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.capture(span, "app.question", question)

        # Política de cache (ADR 0001): a resposta montada com dados do próprio colaborador só vale para
        # ele e só até o hr-fake mudar. Ela não é lida nem gravada em cache nenhum.
        personal = bool(x_employee_id) and hr.is_personal(question)
        span.set_attribute("app.personal_data", personal)

        if not personal:
            with tracer.start_as_current_span("cache.exact.lookup") as step:
                cached = cache.get_exact(tenant_id, question)
                step.set_attribute("app.cache.hit", cached is not None)
            if cached is not None:
                return answered(span, cached, "exact_cache")

        embedding = llm.embed([question])[0]

        if not personal:
            with tracer.start_as_current_span("cache.semantic.lookup") as step:
                semantic = cache.get_semantic(tenant_id, embedding)
                step.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    step.set_attribute("app.cache.similarity", semantic[1])
            if semantic is not None:
                return answered(span, semantic[0], "semantic_cache")

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee") as step:
                employee = hr.get_employee(tenant_id, x_employee_id)
                step.set_attribute("app.hr.found", employee is not None)

        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.top_k", len(chunks))
            step.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
            if chunks:
                step.set_attribute("app.retrieval.top_similarity", chunks[0]["similarity"])

        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]

        # Defesa na saída (ADR 0004): a resposta que pede dado sigiloso ou repete instrução nunca chega
        # ao colaborador nem ao cache, venha o conteúdo de onde vier.
        with tracer.start_as_current_span("guard.output") as step:
            violations = guard.check_answer(answer)
            step.set_attribute("app.guard.blocked", bool(violations))
            if violations:
                step.set_attribute("app.guard.rules", violations)
                logging.getLogger("assistant.guard").warning(
                    "resposta bloqueada tenant=%s rules=%s sources=%s", tenant_id, violations, cited)
                answer, sources = guard.SAFE_ANSWER, []
        response = {"answer": answer, "sources": sources}

        if not personal and not violations:
            with tracer.start_as_current_span("cache.store"):
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.total_tokens", usage.get("total_tokens", 0))
        return answered(span, response, "model")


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
    with tracer.start_as_current_span("documents.publish") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", body.doc_id)
        # Defesa na publicação (ADR 0004): o RH escreve no prompt de todo colaborador da empresa.
        reasons = guard.check_document(body.title, body.content)
        span.set_attribute("app.guard.rejected", bool(reasons))
        if reasons:
            logging.getLogger("assistant.guard").warning(
                "documento recusado tenant=%s doc_id=%s motivos=%s", tenant_id, body.doc_id, len(reasons))
            raise HTTPException(status_code=422, detail={
                "message": "documento recusado: o conteúdo seria lido pelo assistente como instrução ou "
                           "pede dado sigiloso ao colaborador",
                "reasons": reasons})
        knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
        summary = knowledge.reindex(tenant_id)
        span.set_attribute("app.reindex.invalidated_answers", summary["invalidated_answers"])
        return {"doc_id": body.doc_id, "reindex": summary}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    with tracer.start_as_current_span("documents.revoke") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.doc_id", doc_id)
        if not knowledge.delete_document(tenant_id, doc_id):
            raise HTTPException(status_code=404, detail="documento não encontrado")
        summary = knowledge.reindex(tenant_id)
        span.set_attribute("app.reindex.invalidated_answers", summary["invalidated_answers"])
        return {"doc_id": doc_id, "reindex": summary}
