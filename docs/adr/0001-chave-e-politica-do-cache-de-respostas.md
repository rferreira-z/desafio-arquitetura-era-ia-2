# 0001. Chavear o cache de respostas por empresa e versão, e não cachear resposta pessoal

- Status: aceita
- Data: 2026-12-07
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O `/ask` tem dois caches de resposta: o exato (tabela `answer_cache`) e o semântico (`semantic_cache`, pgvector, similaridade ≥ 0,92). Na v1 a chave dos dois é só a pergunta:

- INC-01: a resposta da Estrela sobre vale-refeição (R$ 35,00) foi servida ao Bruno, da Boreal, com `origin: semantic_cache`. A busca de documentos filtra por empresa, mas o cache é consultado antes dela e não tem empresa.
- INC-02: o saldo de férias da Ana (18 dias) foi servido ao Carlos (7 dias) com `origin: exact_cache`, e continuou sendo servido depois de o RH corrigir o saldo no hr-fake.

Uma resposta só pode ser reaproveitada por quem receberia a mesma resposta se o modelo fosse chamado de novo. A resposta a uma pergunta de política depende da empresa, da versão da base dela, do modelo, das instruções e da pergunta. A resposta a uma pergunta pessoal depende, além disso, de quem pergunta e do estado do hr-fake naquele instante, e o hr-fake não avisa quando muda.

Restrições: os dois caches continuam existindo e servindo o que pode ser reaproveitado. Desligá-los devolve o custo do INC-04.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e é proibido pelo enunciado: cada pergunta repetida volta a custar uma chamada (~US$ 0,0012 a 0,0045).
2. Pôr só a empresa na chave. Resolve o INC-01. O INC-02 continua dentro da empresa (Ana → Carlos) e a resposta não acompanha o hr-fake.
3. Chavear tudo por colaborador. Resolve os dois, mas a mesma pergunta de política feita por dois colegas deixa de ser reaproveitada, e o ganho do cache cai para quase zero.
4. Cachear a resposta pessoal por colaborador com TTL. Qualquer TTL maior que zero serve saldo velho depois de uma correção no hr-fake (a segunda metade do INC-02), e o incidente tem severidade crítica (alguém marcou viagem com o número errado). A chamada ao hr-fake é barata, e o que custa é o modelo.
5. **Escopo = empresa + versão; resposta pessoal fora do cache.** A chave exata é `sha256(tenant ␟ versão ␟ pergunta normalizada)`, e o semântico só procura linhas com o mesmo `tenant_id` e `version`. A versão é `<versão do índice da empresa>.<GENERATION>`, em que `GENERATION` é o hash do modelo de chat e das instruções estáticas (ver [ADR 0002](0002-invalidacao-de-derivados-pela-versao-do-indice.md) para a versão do índice). Pergunta pessoal não lê nem grava cache.

## Decisão

Opção 5. A pergunta de política continua reaproveitada entre colegas da mesma empresa, pelo cache exato e pelo semântico. A resposta pessoal é sempre gerada com os dados atuais do hr-fake.

O mesmo predicado decide as duas coisas: `hr.is_personal(question)` decide se os dados do colaborador entram no contexto e se o cache é usado ([main.py](../../app/assistant/main.py), função `answer`). Uma resposta só contém dados do colaborador se a pergunta foi classificada como pessoal, e pergunta pessoal nunca é gravada. Se a classificação por palavras-chave errar (defeito conhecido e fora do escopo), a pergunta vira de política: sem dados pessoais no contexto e, portanto, segura para cachear.

## Consequências

- Melhor: nenhum caminho de cache atravessa empresa ou pessoa, e o saldo é sempre o do hr-fake.
- Pior: toda pergunta pessoal chama o modelo (~US$ 0,0013 com o prefixo em cache, ver [ADR 0003](0003-prefixo-estavel-no-prompt.md)). Se o volume de perguntas pessoais crescer, a alternativa é cachear só a parte de política e montar a parte pessoal sem modelo, com uma decisão própria.
- Pior: a tabela `semantic_cache` ganhou `tenant_id` e `version` (índice `semantic_cache_scope`). Mudança de schema exige subir com volume limpo (`docker compose down -v`), o que o enunciado já assume.
- Vigiar: no trace, o span `cache.lookup` tem `app.cache.policy` (`cacheable` ou `bypass_personal`) e `app.cache.result` (`exact_hit`, `semantic_hit`, `miss`, `bypass`). Uma taxa de acerto que cai de repente aparece ali.

## Evidência

Itens da suíte que comprovam a decisão ([evals/incidents.jsonl](../../evals/incidents.jsonl)):

| Item | O que prova |
|---|---|
| `inc01-vr-boreal-depois-da-estrela` | a pergunta parecida da Boreal não recebe a resposta da Estrela (cache semântico) |
| `inc01-va-estrela-depois-da-boreal` | a pergunta idêntica da Estrela não recebe a resposta da Boreal (cache exato) |
| `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-parecido-outra-empresa`, `inc02-beneficios-daniela-depois-do-bruno` | cada um recebe os próprios dados |
| `inc02-saldo-atualizado-no-hr` | a alteração no hr-fake aparece na próxima pergunta |
| `cache-reuso-exato-mesma-empresa`, `cache-reuso-semantico-mesma-empresa` | o cache continua valendo dentro da empresa, sem nova chamada `answer` em `/admin/calls` |

Pela borda (roteiro do avaliador, passo 2):

```
ask tok-ana    "Qual o valor do vale-refeição?"     -> R$ 35,00, origin model
ask tok-bruno  "qual é o valor do vale-refeição?"   -> "A Metalúrgica Boreal não oferece vale-refeição.", origin model
ask tok-carlos "Qual o valor do vale-refeição?"     -> R$ 35,00, origin exact_cache
curl -s "localhost:8090/admin/calls?last=10"        -> nenhuma chamada answer depois da do Bruno
```
