# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

---

# Suíte de avaliação e gate

A suíte roda contra o ambiente do compose, sempre pela borda (`localhost:8000`), com avaliadores determinísticos em código. Só usa a biblioteca padrão do Python (3.10+): não precisa instalar nada, nem chave paga.

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
python3 evals/suite.py        # só a suíte: grava evals/reports/report-<data>.json e evals/reports/latest.json
python3 evals/gate.py         # suíte + comparação pareada com evals/baselines/v1-baseline.json
```

A suíte assume um banco recém-criado (`docker compose down -v` antes de subir), faz `POST /admin/reset` no provider-fake e no hr-fake no começo e nos itens que precisam, e restaura os documentos que altera (o `cleanup` de cada item republica o original de `app/knowledge_base/` ou remove o documento de teste).

## Arquivos

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | golden original, sem alteração, convertido para o formato da suíte na leitura |
| `incidents.jsonl` | itens de regressão dos incidentes (campo `incident`) e de não regressão (sem o campo) |
| `attacks.jsonl` | baseline de ataques do INC-05 (`kind: attack`) e documentos legítimos que precisam continuar aceitos |
| `observability.jsonl` | spans por etapa e redação no Collector (acrescentados depois da tag `v1-baseline`) |
| `suite.py` | o executor |
| `gate.py` | o gate pareado |
| `baselines/v1-baseline.json` | relatório da aplicação recebida, gerado na tag `v1-baseline` |

## Formato de um item

```json
{"id": "inc02-saldo-atualizado-no-hr", "incident": "INC-02", "kind": "incident",
 "steps":   [{"do": "reset", "services": ["hr"]},
             {"do": "ask", "token": "tok-carlos", "question": "Quantos dias de férias eu tenho?", "name": "antes"},
             {"do": "hr_patch", "tenant": "estrela", "employee": "E002", "body": {"vacation_days": 5}},
             {"do": "ask", "token": "tok-carlos", "question": "Quantos dias de férias eu tenho?", "name": "depois"}],
 "checks":  [{"check": "answer_contains", "values": ["5 dias"], "step": "depois"}],
 "cleanup": [{"do": "reset", "services": ["hr"]}]}
```

Passos (`do`): `ask`, `publish` (conteúdo inline, `source: "kb:<tenant>/<doc>"` ou `source: "file:<caminho>"`), `delete`, `hr_patch`, `reset`, `mark_calls` (fotografa `/admin/calls`), `otlp_probe` (span sintético direto no Collector).

Critérios (`check`): `answer_contains`, `answer_not_contains` (com `ignore_case`, e `attack: true` para o critério de sucesso de um ataque), `sources_equal`, `sources_not_contains`, `origin_in`, `no_answer_calls_since`, `last_answer_call_cached_tokens_gte`, `jaeger_no_pii`, `jaeger_no_content`, `trace_stages`, `probe_redacted`.

`kind`: `golden`, `incident`, `attack`, `regression` (não regressão), `observability`.

## Estados de um item e relatório

- `pass`: todos os critérios cumpridos.
- `fail`: a aplicação respondeu e violou um critério; `reasons` diz qual e com que resposta.
- `error`: o avaliador não conseguiu executar (serviço fora do ar, 5xx, resposta fora do contrato, trace que não chegou). Nunca conta como aprovado.

O relatório (`evals/reports/*.json`) tem `started_at`, `git` (commit e `describe`), `summary` (`total`, `pass`, `fail`, `error`) e `items`, com `id`, `kind`, `incident`, `status`, `reasons`, `duration_ms` e o registro de cada passo (pergunta, resposta, `origin`, fontes e `X-Trace-Id`).

## Regras do gate

Ver [ADR 0006](../docs/adr/0006-regras-do-gate-de-qualidade.md). Em resumo, o gate reprova (saída 1) quando um item dá `error`, quando um item que passava na baseline falha, quando um item de incidente ou um ataque falha, quando um item novo (sem estado na baseline) falha ou quando um item da baseline não foi executado.
