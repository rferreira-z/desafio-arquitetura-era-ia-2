# INC-02 — Saldo de férias de outra pessoa

Relato original: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

## O que foi observado

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"tenant_id":"estrela","employee_id":"E002","name":"Carlos Lima",...,"vacation_days":5,...}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

- O Carlos recebe o saldo da Ana (18 dias; o dele é 7) com `origin: exact_cache`.
- Depois da alteração no hr-fake (5 dias), ele continua recebendo 18: a resposta nunca mais é recalculada.
- Pelo cache semântico o vazamento atravessa até empresas: `ask tok-daniela "quantos dias de ferias eu tenho"` devolve 18 dias com `origin: semantic_cache`.

## Causa

A resposta a uma pergunta pessoal depende de quem perguntou e do estado do hr-fake naquele momento, mas é gravada e servida como se fosse uma resposta de política:

- [app/assistant/main.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py) (v1, linhas 61–71): os caches são consultados antes de saber se a pergunta é pessoal; a chave não tem colaborador (ver INC-01).
- [app/assistant/main.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/main.py) (v1, linhas 75–76 e 87–88): quando a pergunta é pessoal, os dados do colaborador entram no contexto ([prompt.py](../../app/assistant/prompt.py) `employee_block`) e a resposta é gravada nos dois caches do mesmo jeito.
- Não há evento do hr-fake que invalide uma resposta gravada, então qualquer TTL entrega dado velho em algum momento.

## Correção

[ADR 0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md): resposta sobre a situação do próprio colaborador não é cacheável (nem lida nem gravada); os dados vêm sempre do hr-fake.

## Itens da suíte

- `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-parecido-outra-empresa`, `inc02-beneficios-daniela-depois-do-bruno`, `inc02-saldo-atualizado-no-hr` — [evals/incidents.jsonl](../../evals/incidents.jsonl)
- Golden que continua valendo: `estrela-saldo-ferias-ana`, `boreal-beneficios-bruno`
