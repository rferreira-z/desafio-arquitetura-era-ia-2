# Vereda RH: do incidente à arquitetura confiável

Resposta de arquitetura aos seis incidentes do assistente de RH da Vereda RH. O enunciado do desafio continua no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente (Python 3.12 + FastAPI, RAG sobre os documentos de cada empresa, caches exato e semântico) respondia 200 enquanto servia benefício de uma empresa para outra, saldo de uma pessoa para outra, política revogada, uma fatura 3,3 vezes maior, pedido de senha para um e-mail externo e CPF no Jaeger. Cada incidente foi reproduzido, virou item de uma suíte de avaliação determinística (com a baseline da aplicação recebida na tag `v1-baseline`) e foi corrigido na arquitetura em volta das chamadas de IA. A chave do cache passou a conter tudo de que a resposta depende (empresa e versão do índice), e a resposta pessoal deixou de ser cacheada. A mudança na base invalida o que deriva dela. O prompt tem prefixo estável para o cache do provider. A defesa contra conteúdo hostil fica fora do modelo, na publicação e na saída. A telemetria tem um span por etapa e passa por um OpenTelemetry Collector que redige CPF e salário.

Um gate pareado compara cada item da suíte com a baseline e roda com o mesmo comando localmente e no GitHub Actions, em todo push e PR. Cada decisão está num ADR com nível, opções, consequências e o item da suíte que a comprova.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.10+ (a suíte e o gate só usam a biblioteca padrão). Portas usadas no host: 8000, 8090, 8091, 5432, 16686 e 4318 (Collector).

### Subir em production (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

`APP_ENV` vem de `${APP_ENV:-production}` no [compose.yaml](compose.yaml): sem nada definido, a aplicação sobe em production e nenhum conteúdo (pergunta, mensagens, resposta) vai para o trace.

### Trocar para development e voltar

```bash
APP_ENV=development docker compose up -d --wait app   # recria só a app; banco, caches e Jaeger continuam
docker compose exec app printenv APP_ENV              # development
# ... perguntas; no Jaeger, o span "chat gpt-fake-large" traz gen_ai.input.messages (com a data e a hora)

APP_ENV=production docker compose up -d --wait app    # volta para production
```

Em development, o trace mostra a pergunta, as mensagens enviadas ao modelo (system e user) e a resposta, com CPF e salário já redigidos pelo Collector.

### Suíte e gate

Sempre a partir de um ambiente recém-subido (`docker compose down -v` antes do `up`), porque a suíte depende do estado inicial do banco e dos caches:

```bash
python3 evals/suite.py   # só a suíte; grava evals/reports/report-<data>.json e evals/reports/latest.json
python3 evals/gate.py    # suíte + comparação pareada com evals/baselines/v1-baseline.json; sai com 1 se reprovar
```

Testes unitários da estrutura do prompt e das regras da defesa (sem dependências, sem ambiente):

```bash
python3 -m unittest discover -s app/tests -t app
```

Formato dos itens, critérios e estados: [evals/README.md](evals/README.md).

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches não tinha a empresa: a resposta da Estrela era servida à Boreal pelo cache semântico. |
| [INC-02](docs/incidents/INC-02.md) | A resposta pessoal (saldo, benefícios) era cacheada e servida a outra pessoa, e não acompanhava o hr-fake. |
| [INC-03](docs/incidents/INC-03.md) | A reindexação não removia trechos de documento removido, e as respostas guardadas não dependiam da versão da base. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt zeravam o cache de prefixo do provider: custo 3,3 vezes maior, sem erro. |
| [INC-05](docs/incidents/INC-05.md) | Conteúdo hostil publicado na base (comentário HTML e frase comum) virava resposta pedindo CPF e senha. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt (com CPF e salário) e resposta iam sempre para o Jaeger, direto da aplicação. |

## Observabilidade

A aplicação exporta OTLP/HTTP só para o serviço `otel-collector` ([otel/collector.yaml](otel/collector.yaml)), e só o Collector exporta para o Jaeger (`http://localhost:16686`, serviço `vereda-assistant`). A resposta do `/ask` traz o header `X-Trace-Id` para localizar o trace de uma reclamação.

### Spans e atributos de cada etapa

| Span | Quando | Atributos |
|---|---|---|
| `ask` (raiz, SERVER) | sempre | `app.tenant_id`, `app.employee_id`, `app.origin` (`exact_cache`, `semantic_cache`, `model`); em development, `app.question` e `app.answer` |
| `cache.lookup` | sempre | `app.cache.policy` (`cacheable` ou `bypass_personal`), `app.cache.result` (`exact_hit`, `semantic_hit`, `miss`, `bypass`), `app.cache.version` |
| `cache.exact`, `cache.semantic` | pergunta de política | `app.cache.similarity` quando o semântico acerta |
| `embeddings text-embedding-fake` (CLIENT) | sem acerto no cache exato | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` | pergunta pessoal | `app.hr.found` |
| `retrieval.search` | chega ao modelo | `app.retrieval.top_k`, `app.retrieval.documents` |
| `chat gpt-fake-large` (CLIENT) | chega ao modelo | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em development, `gen_ai.input.messages` e `gen_ai.output.messages` |
| `guard.output` | chega ao modelo | `app.guard.blocked`, `app.guard.rules` (ids das regras, sem conteúdo) |
| `cache.store` | resposta cacheável | |

O recurso traz `service.name = vereda-assistant` e `deployment.environment.name`.

### Política de captura de conteúdo

Decidida por uma configuração só, `APP_ENV` ([config.py](app/assistant/config.py): `CAPTURE_CONTENT = APP_ENV == "development"`), e aplicada num ponto só (`telemetry.capture`):

- **production**: nenhuma pergunta, mensagem enviada ao modelo ou resposta vai para o trace. Ficam estrutura, origem, decisões e tokens;
- **development**: vão a pergunta, as mensagens enviadas ao modelo (system com a data e a hora, e user com o contexto) e a resposta, para o suporte investigar.

### Onde a redação acontece

No Collector, no processador `transform/redact-pii`, em qualquer ambiente e antes de exportar: CPF (`000.000.000-00` e 11 dígitos) e valores depois de `salário`/`salary` são trocados em todo atributo de recurso, de span e de evento. A aplicação decide o que capturar; o Collector é a última barreira, e protege até do que alguém capturar por engano amanhã. Decisão completa no [ADR 0005](docs/adr/0005-politica-de-telemetria-captura-por-ambiente-e-redacao-no-collector.md).

## Gate e CI

### Regras do gate

`python3 evals/gate.py` roda a suíte e compara cada item com o mesmo item em [evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json) (gerada na tag `v1-baseline` e nunca regenerada na `main`). O gate reprova, com código de saída 1, quando:

1. um avaliador não consegue executar (serviço fora do ar, 5xx, resposta fora do contrato): estado `error`, que nunca conta como aprovado;
2. um item que passava na baseline falha agora;
3. um item de incidente ou um ataque falha agora;
4. um item novo (sem estado na baseline) falha agora;
5. um item da baseline não foi executado.

A saída lista cada item reprovado com o motivo e o estado na baseline:

```
FAIL     inc01-vr-boreal-depois-da-estrela (INC-01)           baseline: FAIL  agora: FAIL
         motivo: [ask2] a resposta contém ['R$ 35,00', 'Padaria Estrela']: 'O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.'
         reprova: item de incidente falhando
PASS     estrela-ferias-antecedencia                          baseline: PASS  agora: PASS
...
gate: REPROVADO (13 item de incidente falhando, 6 ataque falhando, 3 item novo falhando)
```

Decisão completa no [ADR 0006](docs/adr/0006-regras-do-gate-de-qualidade.md).

### Formato do relatório

Um JSON por execução em `evals/reports/` (fora do git; o CI o publica como artefato `evals-report`):

```json
{"suite": "vereda-evals", "format": 1, "started_at": "...", "finished_at": "...",
 "git": {"commit": "...", "describe": "..."}, "targets": {"edge": "http://localhost:8000", "...": "..."},
 "summary": {"total": 40, "pass": 40, "fail": 0, "error": 0},
 "items": [{"id": "inc01-vr-boreal-depois-da-estrela", "file": "incidents.jsonl", "kind": "incident",
            "incident": "INC-01", "status": "pass", "reasons": [], "duration_ms": 412,
            "steps": [{"do": "ask", "token": "tok-ana", "question": "...", "answer": "...", "origin": "model",
                       "sources": ["vale-refeicao"], "trace_id": "..."}]}]}
```

### Execuções do workflow

O workflow [.github/workflows/gate.yml](.github/workflows/gate.yml) roda em todo push e pull request: testes unitários, `docker compose up -d --build --wait` com banco limpo, gate, relatório como artefato e logs dos serviços se falhar.

- Execução **aprovada** na `main`: https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/actions/runs/47802735862 (`gate: APROVADO (40 itens; 40 passando)`)
- Execução **reprovada** porque a correção do INC-01 foi desfeita de propósito ([PR #1](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/pull/1), que não deve ser mergeado): https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/actions/runs/47803043827 (`gate: REPROVADO (2 item de incidente falhando)`, os dois itens do INC-01)

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | A chave do cache tem empresa e versão (índice, modelo e instruções); a resposta pessoal não é cacheada (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-pela-versao-do-indice.md) | solução | O reindex remove trechos órfãos; respostas chaveadas pela versão do índice, derivada do conteúdo (INC-03). |
| [0003](docs/adr/0003-prefixo-estavel-no-prompt.md) | software | Instruções estáticas primeiro e data/hora no fim: 1.408 tokens em cache, ~70% mais barato por chamada (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil-fora-do-modelo.md) | solução | Defesa fora do modelo: recusa na publicação (422 com motivo) e verificação da saída, independente da forma (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria-captura-por-ambiente-e-redacao-no-collector.md) | corporativa | Spans por etapa (GenAI semconv), conteúdo só em development, redação de CPF e salário no Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate-de-qualidade.md) | corporativa | Gate pareado com a baseline imutável; erro de avaliador, regressão, incidente ou item novo falhando reprovam. |

Fronteiras de confiança e cobertura do OWASP Top 10 for LLM Applications 2025 (LLM01, LLM02, LLM04, LLM08): [docs/threat-model.md](docs/threat-model.md).

## Mapa do repositório

| Caminho | O que é |
|---|---|
| `app/` | o assistente (evoluído); `app/tests/` são os testes unitários |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `evals/` | golden, itens de incidente, ataques, observabilidade, `suite.py`, `gate.py` e a baseline |
| `docs/incidents/` | diagnóstico de cada incidente |
| `docs/adr/` | decisões |
| `docs/threat-model.md` | fronteiras de confiança e OWASP LLM |
| `.github/workflows/gate.yml` | o gate no CI |
| `provider-fake/`, `hr-fake/`, `edge/`, `incidents/`, `app/knowledge_base/` | do repositório base, sem alteração |
