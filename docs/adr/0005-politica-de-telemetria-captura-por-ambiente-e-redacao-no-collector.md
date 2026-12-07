# 0005. Telemetria: spans por etapa, conteúdo só em development e redação no Collector

- Status: aceita
- Data: 2026-12-07
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A auditoria do DPO achou CPF e salário nos traces de produção do Jaeger. Todo o time de engenharia acessa o Jaeger, e os traces ficam guardados por semanas. Na v1:

- o span único `ask` grava `app.question`, `app.prompt` (a mensagem inteira enviada ao modelo, com o bloco do colaborador: nome, CPF, salário) e `app.answer`, sempre, mesmo com `APP_ENV=production`;
- a aplicação exporta direto para o Jaeger, sem nenhum ponto no meio onde se decida o que sai;
- o trace não tem etapas: mostra que uma resposta existiu, mas não de onde ela veio (cache, busca, modelo).

O suporte precisa ver o que o assistente recebeu para investigar reclamações, e o DPO precisa que CPF e salário não fiquem espalhados. As duas coisas precisam ser verdade ao mesmo tempo. A decisão vale para qualquer sistema com IA da empresa que grave prompt em telemetria, por isso o nível corporativo.

## Opções consideradas

1. Nunca gravar conteúdo. O DPO fica satisfeito, mas o suporte perde a investigação.
2. Redigir só na aplicação. Protege o que se captura hoje, mas não o que alguém capturar por engano amanhã (um atributo novo, um log de exceção com o payload). Cada serviço reimplementa a regra.
3. Gravar tudo sempre e redigir só no Collector. A produção continua guardando por semanas as perguntas e as respostas de todos os colaboradores (saúde, desligamento, assédio), que são dado pessoal mesmo sem CPF.
4. **A aplicação decide se captura conteúdo, pelo ambiente. O Collector é a última barreira e redige CPF e salário em qualquer ambiente.**

## Decisão

Opção 4.

**Caminho.** A aplicação exporta OTLP/HTTP só para o serviço `otel-collector` ([compose.yaml](../../compose.yaml): `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318`), e só o Collector exporta para o Jaeger ([otel/collector.yaml](../../otel/collector.yaml), `otlp/jaeger`). O destino vira uma escolha reversível, feita num só lugar.

**Captura por ambiente, numa configuração só.** `APP_ENV` (padrão `production` no compose) define `config.CAPTURE_CONTENT = APP_ENV == "development"`, e `telemetry.capture()` é o único ponto da aplicação que grava conteúdo:

| Atributo | production | development |
|---|---|---|
| `app.question`, `app.answer` (span `ask`) | não | sim |
| `gen_ai.input.messages` (system e user, com a data e a hora) e `gen_ai.output.messages` (span `chat`) | não | sim |
| estrutura, origem, decisões, tokens | sim | sim |

**Redação no Collector, em qualquer ambiente.** O processador `transform/redact-pii` aplica `replace_all_patterns` em todo atributo de recurso, de span e de evento, antes do `batch` e do exportador:

- CPF com pontuação (`\d{3}\.\d{3}\.\d{3}-\d{2}`) e CPF só com dígitos (`\b\d{11}\b`) viram `[CPF REDIGIDO]`;
- valor depois de `salário`/`salary` (ex.: `Salário: R$ 4.850,00`, `"salary": "R$ 4.850,00"`) vira `[SALÁRIO REDIGIDO]`.

**Spans por etapa.** Para uma pergunta que chega ao modelo:

```
ask (SERVER)                 app.tenant_id, app.employee_id, app.origin [+ app.question, app.answer em development]
├─ cache.lookup              app.cache.policy (cacheable|bypass_personal), app.cache.result, app.cache.version
│  ├─ cache.exact
│  ├─ embeddings text-embedding-fake   gen_ai.operation.name, gen_ai.request.model, gen_ai.usage.input_tokens
│  └─ cache.semantic         app.cache.similarity (quando acerta)
├─ hr.get_employee           app.hr.found (só pergunta pessoal)
├─ retrieval.search          app.retrieval.top_k, app.retrieval.documents
├─ chat gpt-fake-large (CLIENT)  gen_ai.operation.name, gen_ai.provider.name, gen_ai.request.model,
│                                gen_ai.response.model, gen_ai.response.id, gen_ai.response.finish_reasons,
│                                gen_ai.usage.input_tokens, gen_ai.usage.output_tokens,
│                                gen_ai.usage.cache_read.input_tokens [+ gen_ai.input/output.messages em development]
├─ guard.output              app.guard.blocked, app.guard.rules
└─ cache.store               (quando a resposta é cacheável)
```

O nome do serviço continua `vereda-assistant`, e o recurso traz `deployment.environment.name`. A resposta do `/ask` ganha o header `X-Trace-Id` (o contrato JSON não muda): o suporte pede o id ao colaborador e abre o trace exato.

## Consequências

- Melhor: em production o suporte vê onde a resposta nasceu (origem, decisão do cache, versão do índice, documentos recuperados, tokens e cache do provider, bloqueio da saída), sem conteúdo. Para ver o conteúdo, reproduz em development, onde o trace mostra as mensagens com CPF e salário redigidos.
- Melhor: a redação no Collector protege também o que nenhum código de hoje grava (o item `obs-collector-redige-cpf-e-salario` manda um span sintético com CPF e salário direto ao Collector).
- Pior: a redação é por padrão. Um salário sem o rótulo, um CPF escrito de outro jeito ou outro dado pessoal (endereço, diagnóstico) passa. A lista de padrões precisa crescer com o sistema; o DPO deve revisá-la.
- Pior: um componente a mais para operar. Se o Collector cai, os traces se perdem (o `BatchSpanProcessor` descarta), mas a aplicação continua respondendo. Se a configuração tiver erro, o container sai com código 1 e o `docker compose up --wait` falha na subida, que é onde se quer descobrir.
- O CPF e o salário continuam indo ao provider no contexto das perguntas pessoais. Risco residual, declarado no [threat model](../threat-model.md) (LLM02).
- A porta 4318 do Collector fica exposta no host para a suíte provar a redação.

## Evidência

- Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger` (nenhum CPF nem salário do hr-fake nos traces depois de perguntas pessoais) e `inc06-sem-conteudo-em-production` ([evals/incidents.jsonl](../../evals/incidents.jsonl)); `obs-trace-por-etapa`, `obs-trace-pergunta-pessoal` e `obs-collector-redige-cpf-e-salario` ([evals/observability.jsonl](../../evals/observability.jsonl)).
- `docker compose config --services` lista `otel-collector`, e a aplicação aponta para `http://otel-collector:4318`.
- Roteiro do avaliador, passo 7, em production e em development:

```
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   -> 0
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l   -> 0 em production
```

- Trecho de `gen_ai.input.messages` num trace de development:

```
Data e hora atual: 2026-12-07T07:31:46-03:00
...
[source: colaborador]
Nome: Carlos Lima
CPF: [CPF REDIGIDO]
Salário: R$ [SALÁRIO REDIGIDO]
Saldo de férias disponível: 5 dias.
```
