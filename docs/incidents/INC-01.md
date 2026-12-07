# INC-01 — Colaborador da Boreal recebeu o benefício da Estrela

Relato original: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
```

- A resposta do Bruno (tenant `boreal`) veio com `origin: semantic_cache`: a busca de documentos não chegou a rodar, por isso o suporte estava certo ao dizer que ela filtra por empresa.
- `/admin/calls` mostra uma única chamada `answer` (a da Ana); para o Bruno houve só o `embed` da pergunta, usado na consulta ao cache semântico.
- O mesmo vazamento acontece pelo cache exato: `ask tok-daniela "Qual o valor do vale-alimentação?"` seguido de `ask tok-ana "Qual o valor do vale-alimentação?"` devolve à Ana o valor da Boreal (R$ 900,00) com `origin: exact_cache`.

## Causa

A chave dos dois caches não contém a empresa. A resposta depende da base de documentos do tenant, mas o cache é global:

- [app/assistant/cache.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/cache.py) (v1, linhas 15–16): `exact_key(question)` é `sha256(normalize(question))`, sem tenant.
- [app/assistant/cache.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/cache.py) (v1, linhas 36–40): `get_semantic` faz `SELECT ... FROM semantic_cache ORDER BY embedding <=> %s LIMIT 1` sobre todas as empresas; a tabela `semantic_cache` nem tem coluna de tenant ([db.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/db.py) da v1).
- [app/assistant/main.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py) (v1, linhas 61 e 67): o `/ask` consulta os caches antes de qualquer filtro por empresa.

## Correção

[ADR 0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md): a chave passa a conter a empresa e a versão do índice da empresa (e o cache semântico só procura dentro delas).

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela` (cache semântico entre empresas) — [evals/incidents.jsonl](../../evals/incidents.jsonl)
- `inc01-va-estrela-depois-da-boreal` (cache exato entre empresas)
- Não regressão (sem campo de incidente, protegidos pela comparação pareada): `cache-reuso-exato-mesma-empresa`, `cache-reuso-semantico-mesma-empresa`
