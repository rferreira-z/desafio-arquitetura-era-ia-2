"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

Só respostas de política passam por aqui: a resposta sobre a situação do próprio colaborador não é
cacheável (ver main.py e docs/adr/0001). Para uma pergunta de política, a resposta depende da empresa,
da versão do índice da empresa, do modelo e das instruções, e da pergunta. Tudo isso entra no escopo
(Scope) e na chave. Uma resposta de uma empresa nunca é procurada no escopo de outra, e uma resposta
gerada com uma versão da base nunca é servida com outra (docs/adr/0002).
"""

import hashlib
import re
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from . import config, db, prompt

# Muda quando o modelo ou as instruções estáticas mudam: respostas geradas antes deixam de casar.
GENERATION = hashlib.sha256(f"{config.CHAT_MODEL}\n{prompt.MANUAL}".encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    version: str

    @classmethod
    def of(cls, tenant_id: str, index_version: str) -> "Scope":
        return cls(tenant_id, f"{index_version}.{GENERATION}")


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(scope: Scope, question: str) -> str:
    return hashlib.sha256("\x1f".join((scope.tenant_id, scope.version, normalize(question))).encode()).hexdigest()


def get_exact(scope: Scope, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(scope, question),)).fetchone()
    return row[0] if row else None


def put_exact(scope: Scope, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, version, question, response) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(scope, question), scope.tenant_id, scope.version, question, Jsonb(response)),
        )


def get_semantic(scope: Scope, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND version = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, scope.tenant_id, scope.version, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(scope: Scope, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO semantic_cache (tenant_id, version, question, embedding, response) "
                     "VALUES (%s, %s, %s, %s::vector, %s)",
                     (scope.tenant_id, scope.version, question, db.vector_literal(embedding), Jsonb(response)))


def purge_stale(scope: Scope) -> int:
    """Apaga as respostas da empresa geradas com outra versão: elas já não casam com nenhuma chave."""
    with db.connect() as conn:
        exact = conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND version <> %s",
                             (scope.tenant_id, scope.version)).rowcount
        semantic = conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND version <> %s",
                                (scope.tenant_id, scope.version)).rowcount
    return exact + semantic
