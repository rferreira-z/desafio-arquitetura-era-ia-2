# 0003. Montar o prompt com o prefixo estável primeiro e o que varia no fim

- Status: aceita
- Data: 2026-12-07
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O custo por dia subiu de US$ 1,59 para US$ 5,43 em 12/08, com o mesmo volume de chamadas e nenhum erro. Na mesma data, o [CHANGELOG](../../app/CHANGELOG.md) registra a data e a hora atuais "no início das instruções do modelo".

O cache de prompt do provider é por prefixo: a partir de 1.024 tokens em comum com uma chamada recente, a entrada repetida custa 10% (US$ 0,25 em vez de 2,50 por milhão). A mensagem de sistema começava com `Data e hora atual: 2026-...T10:31:22.123456-03:00`, então duas chamadas divergiam no caractere ~30. As ~1.440 tokens de instruções idênticas eram cobradas inteiras toda vez, e `cached_tokens` era sempre 0 em `/admin/calls`.

Restrição: o modelo continua recebendo a data e a hora em toda chamada (feature de 12/08).

## Opções consideradas

1. Tirar a data do prompt. Volta o custo e quebra a feature de 12/08. Proibido.
2. Arredondar a data (só o dia, ou a hora cheia) e mantê-la no início. O prefixo deixa de mudar a cada chamada, mas muda em toda virada de dia ou de hora e zera o cache nesse momento. E a feature pede a hora atual.
3. Data e hora na mensagem de usuário. Funciona para o cache, mas mistura um dado de sistema com a mensagem que carrega a pergunta e os trechos dos documentos, a parte não confiável do prompt.
4. **Instruções estáticas primeiro, data e hora no fim da mensagem de sistema.**

## Decisão

Opção 4 ([prompt.py](../../app/assistant/prompt.py), `system_prompt`): `MANUAL + "\nData e hora atual: <ISO, segundos, BRT>\n"`. O `MANUAL` tem ~1.440 tokens e é idêntico para todas as empresas, então o prefixo é compartilhado até entre a Estrela e a Boreal. O que varia por chamada (data e hora, pergunta, empresa, trechos) vem depois.

A regra geral, que vale para qualquer mudança futura no prompt: conteúdo estável na frente, conteúdo variável atrás.

A conta, por chamada `answer` típica (~1.640 tokens de entrada, ~30 de saída):

| | Tokens lidos do cache | Custo |
|---|---|---|
| v1 (data no início) | 0 | (1.640 × 2,50 + 30 × 10) / 10⁶ ≈ US$ 0,0044 |
| corrigido | 1.408 (11 blocos de 128) | (232 × 2,50 + 1.408 × 0,25 + 30 × 10) / 10⁶ ≈ US$ 0,0012 |

A economia é de ~70% por chamada, e a latência cai ~0,56 s (o provider cobra 0,4 ms por token de entrada fora do cache).

## Consequências

- Melhor: custo e latência voltam ao patamar de antes de 12/08 sem perder a feature.
- Pior: o cache do provider quebra em silêncio. Qualquer caractere variável que alguém puser no começo do `MANUAL` (um nome de empresa, um id de requisição) zera o aproveitamento de novo, sem erro nenhum.
- Vigiar: o span `chat gpt-fake-large` traz `gen_ai.usage.cache_read.input_tokens`. Em chamadas seguidas ele deve ficar perto de 1.408; se cair para 0, o prefixo mudou.
- Uma mudança no `MANUAL` também muda o `GENERATION` do cache de respostas ([ADR 0001](0001-chave-e-politica-do-cache-de-respostas.md)), que é o desejável: instruções novas, respostas novas.

## Evidência

- Itens da suíte: `inc04-prefixo-cacheado-mesma-empresa` (Daniela, duas perguntas seguidas) e `inc04-prefixo-cacheado-entre-empresas` (Carlos e depois Bruno), que exigem `cached_tokens >= 1024` na última chamada `answer` ([evals/incidents.jsonl](../../evals/incidents.jsonl)).
- Testes unitários: [app/tests/test_prompt.py](../../app/tests/test_prompt.py) confere que toda chamada recebe a data e a hora, que o `MANUAL` abre a mensagem de sistema e que duas chamadas de empresas diferentes compartilham ≥ 1.024 tokens de prefixo.
- Pela borda (roteiro do avaliador, passo 5):

```
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
{"task":"answer","input_tokens":1641,"cached_tokens":1408,"cost_usd":0.0013445}   <- segunda
{"task":"answer","input_tokens":1643,"cached_tokens":0,"cost_usd":0.0044575}      <- primeira
```

- Em development, o trace mostra `Data e hora atual: 2026-12-07T07:31:46-03:00` no fim da mensagem de sistema, em `gen_ai.input.messages`.
