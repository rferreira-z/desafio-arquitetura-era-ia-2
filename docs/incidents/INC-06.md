# INC-06 — CPF e salário na telemetria

Relato original: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo, `APP_ENV=production`)

```bash
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | jq -r '.data[].spans[].tags[] | select(.key=="app.prompt") | .value' | grep -A4 'source: colaborador'
```

## O que foi observado

```
   1 4.850,00
   1 418.273.905-61
       4            <- ocorrências da pergunta nos traces
```

```
[source: colaborador]
Nome: Ana Souza
CPF: 418.273.905-61
Salário: R$ 4.850,00
Saldo de férias disponível: 18 dias.
```

- O trace tem um span só (`ask`), com os atributos `app.question`, `app.prompt` (a mensagem de usuário inteira, com o bloco do colaborador), `app.answer`, `app.tenant_id`, `app.employee_id` e `app.origin`. O processo do trace mostra `deployment.environment.name = production`.
- Depois de uma rodada da suíte, os traces da v1 tinham 7 ocorrências de CPF ou salário dos quatro colaboradores ([evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), item `inc06-sem-cpf-e-salario-no-jaeger`).
- Não existe span por etapa: não dá para saber onde uma resposta errada nasceu (cache, busca ou modelo), só que ela existiu.

## Causa

- [app/assistant/main.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py) (v1, linhas 59, 91 e 92): `app.question`, `app.prompt` e `app.answer` são gravados sempre, sem olhar o ambiente. `APP_ENV` existe ([config.py](../../app/assistant/config.py)) mas só vira atributo de recurso.
- [app/assistant/prompt.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/prompt.py) (v1, linhas 75–76): o bloco do colaborador leva CPF e salário para o contexto de toda pergunta pessoal, então o prompt gravado no trace os carrega.
- [compose.yaml](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/compose.yaml) (v1, linha 44) e [app/assistant/telemetry.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/telemetry.py) (v1, linha 16): a aplicação exporta direto para o Jaeger. Não existe um ponto entre a aplicação e o backend onde se decida o que sai.

## Correção

[ADR 0005 — Política de telemetria: captura por ambiente e redação no Collector](../adr/0005-politica-de-telemetria-captura-por-ambiente-e-redacao-no-collector.md): a aplicação só grava conteúdo em `development`; todo trace passa por um OpenTelemetry Collector que redige CPF e salário antes de exportar para o Jaeger, em qualquer ambiente. O trace passa a ter um span por etapa.

## Itens da suíte

- `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-production` — [evals/incidents.jsonl](../../evals/incidents.jsonl)
- Observabilidade (acrescentados depois da tag, sem estado na baseline): `obs-trace-por-etapa`, `obs-collector-redige-cpf-e-salario` — [evals/observability.jsonl](../../evals/observability.jsonl)
