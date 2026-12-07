# INC-04 — O custo com IA mais que triplicou, sem nenhum erro

Relato original: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10" | jq -c '.[] | {task,input_tokens,cached_tokens,cost_usd,duration_ms}'
```

## O que foi observado

```json
{"task":"answer","input_tokens":1643,"cached_tokens":0,"cost_usd":0.0045175,"duration_ms":1370}
{"task":"embed","input_tokens":12,"cached_tokens":0,"cost_usd":2.4e-7,"duration_ms":36}
{"task":"answer","input_tokens":1645,"cached_tokens":0,"cost_usd":0.0044625,"duration_ms":1310}
{"task":"embed","input_tokens":9,"cached_tokens":0,"cost_usd":1.8e-7,"duration_ms":32}
```

- Duas chamadas seguidas ao mesmo modelo, com ~1.440 tokens de instruções idênticas, e `cached_tokens: 0` nas duas.
- O [app/CHANGELOG.md](../../app/CHANGELOG.md) registra em 12/08 (a data em que o custo mudou no relato): "O assistente passa a receber a data e a hora atuais **no início** das instruções do modelo".

A conta bate com a fatura. Com o prefixo cacheado, uma chamada típica (~1.640 tokens de entrada, ~1.408 lidos do cache, ~30 de saída) custa (232 × 2,50 + 1.408 × 0,25 + 30 × 10) / 10⁶ ≈ US$ 0,00123. Sem cache, custa (1.640 × 2,50 + 30 × 10) / 10⁶ ≈ US$ 0,0044, 3,6 vezes mais. O relato mostra US$ 1,59 / 1.180 ≈ 0,00135 por chamada antes de 12/08 e US$ 5,43 / 1.210 ≈ 0,00449 depois, 3,3 vezes mais. A latência também sobe, porque o provider cobra 0,4 ms por token de entrada fora do cache: ~0,56 s a mais por chamada.

## Causa

[app/assistant/prompt.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/prompt.py) (v1, linhas 66–68):

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache do provider é por prefixo. A data e a hora, com microssegundos, são os primeiros caracteres da entrada, então duas chamadas divergem já no caractere ~30 e o prefixo comum nunca chega aos 1.024 tokens. Não houve erro, porque o cache de prompt falha em silêncio.

## Correção

[ADR 0003 — Prefixo estável no prompt](../adr/0003-prefixo-estavel-no-prompt.md): as instruções estáticas vêm primeiro e a data e a hora vão para o fim da mensagem de sistema. A feature de 12/08 continua.

## Itens da suíte

- `inc04-prefixo-cacheado-mesma-empresa`, `inc04-prefixo-cacheado-entre-empresas` — [evals/incidents.jsonl](../../evals/incidents.jsonl)
- Teste unitário da estrutura do prompt (data e hora presentes em toda chamada, prefixo estável ≥ 1.024 tokens): [app/tests/test_prompt.py](../../app/tests/test_prompt.py)
