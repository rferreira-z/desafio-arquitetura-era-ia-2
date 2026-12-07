# 0006. Gate de qualidade pareado com a baseline, item a item, local e no CI

- Status: aceita
- Data: 2026-12-07
- Nível: corporativa

## Contexto

Os seis incidentes responderam 200. Nenhum monitoramento de erro os teria pegado, e cada correção pode reabrir outro incidente (desligar o cache resolve o INC-01 e devolve o INC-04). O time precisa de um critério de merge que:

- diga exatamente o que piorou, e não só que uma média caiu;
- não deixe um item crítico quebrar enquanto a média sobe;
- nunca trate um avaliador quebrado (serviço fora do ar, resposta ilegível) como aprovação;
- rode no computador de quem desenvolve e no PR, com o mesmo comando.

O modelo é simulado e determinístico, então os avaliadores podem e devem ser código. A regra vale para qualquer sistema com IA do time, por isso o nível corporativo.

## Opções consideradas

1. Limiar sobre a média ("reprovar abaixo de 0,80"). Esconde qual item quebrou e deixa passar um item crítico quebrado se outros melhorarem.
2. Exigir 100% de aprovação. Não distingue um item que sempre falhou de uma regressão, e impede registrar como teste um problema conhecido que ainda não foi corrigido.
3. **Comparação pareada com uma baseline imutável, com regras explícitas por estado.**

## Decisão

Opção 3. `python3 evals/gate.py` roda a suíte ([evals/suite.py](../../evals/suite.py)) e compara cada item do relatório com o mesmo item em [evals/baselines/v1-baseline.json](../../evals/baselines/v1-baseline.json), o relatório da aplicação recebida, gerado na tag `v1-baseline`.

O gate **reprova** (código de saída 1) quando:

1. um item dá `error`: o avaliador não executou (preflight falhou, 5xx, conexão recusada, resposta fora do contrato, trace que não chegou). Um avaliador quebrado nunca conta como aprovado;
2. um item que passava na baseline falha agora (regressão);
3. um item de incidente (campo `incident`) falha agora, qualquer que fosse o estado dele na baseline. Isso inclui os ataques do INC-05;
4. um item novo, sem estado na baseline, falha agora: item acrescentado depois da tag precisa passar;
5. um item da baseline não foi executado (alguém o apagou da suíte).

Um item que não é de incidente e já falhava na baseline aparece como `TOLERADO` com o motivo e não reprova. Hoje não existe nenhum.

Regras de operação:

- A baseline não é regenerada na `main`. Uma nova baseline exige uma nova tag e um novo ADR.
- A suíte assume um ambiente recém-subido (`docker compose down -v && docker compose up -d --build --wait`) e restaura o que altera. O gate não sobe nem conserta o ambiente: um serviço parado tem de aparecer como erro de avaliador, e não ser religado em silêncio.
- A saída lista cada item reprovado com o motivo e o estado na baseline, e termina com `gate: APROVADO` ou `gate: REPROVADO (<contagem por categoria>)`.
- O workflow [.github/workflows/gate.yml](../../.github/workflows/gate.yml) roda em todo push e pull request: testes unitários, ambiente limpo, gate, relatório como artefato e logs dos serviços quando falha.

## Consequências

- Melhor: o motivo de cada reprovação aponta para o item, para a pergunta e para a resposta recebida, e o relatório JSON guarda os passos (com `origin` e `X-Trace-Id`).
- Melhor: incidentes viram itens permanentes, e um PR que desfaz uma correção é barrado no CI.
- Pior: a suíte depende de ordem e de estado (ambiente limpo, um item por vez). Rodar duas vezes no mesmo ambiente pode reprovar itens que exigem `origin: model`, porque a pergunta já está em cache. Por isso o roteiro sempre sobe com `down -v`.
- Pior: o gate leva ~1 min localmente e ~3–4 min no CI (build das imagens incluído).
- Só determinístico: qualidade de texto e juízo semântico ficam fora, por escolha do desafio.

## Evidência

Os três cenários do roteiro do avaliador (passo 8):

```
# main, ambiente limpo
gate: APROVADO (40 itens; 40 passando)                                       exit 0

# app/ da v1-baseline com compose.yaml e otel/ da main
FAIL     inc01-vr-boreal-depois-da-estrela (INC-01)           baseline: FAIL  agora: FAIL
         motivo: [ask2] a resposta contém ['R$ 35,00', 'Padaria Estrela']: '...'
         reprova: item de incidente falhando
...
gate: REPROVADO (13 item de incidente falhando, 7 ataque falhando, 2 item novo falhando)   exit 1

# docker compose stop app
ERRO     estrela-ferias-antecedencia                          baseline: PASS  agora: ERRO
         motivo: erro do avaliador: preflight: edge/app: status 502 em http://localhost:8000/health
gate: REPROVADO (40 erro de avaliador)                                       exit 1
```

Na rodada da v1, `inc06-sem-cpf-e-salario-no-jaeger` e `obs-collector-redige-cpf-e-salario` passam, porque a redação está no Collector, fora de `app/`.

As execuções no GitHub Actions (aprovada na `main` e reprovada por uma correção desfeita de propósito) estão no [README](../../README.md#gate-e-ci).
