# 0002. Invalidar tudo o que deriva da base pela versão do índice da empresa

- Status: aceita
- Data: 2026-12-07
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH da Estrela removeu o `auxilio-academia`. A remoção respondeu 200 e o documento sumiu da lista, mas:

- a pergunta já feita continuou vindo do cache exato com R$ 80,00;
- uma pergunta nova também devolveu R$ 80,00, agora com `origin: model`, porque os 2 trechos do documento continuavam em `chunks`: o `reindex` percorre só os documentos que existem e nunca vê o que deixou de existir;
- publicar uma versão alterada (home office R$ 150,00 → R$ 200,00) atualizava o índice, mas a pergunta já feita continuava com R$ 150,00 vindo do cache;
- um "Não encontrei" guardado antes de o RH publicar um documento novo sobrevivia à publicação.

O índice e as respostas guardadas são estado derivado dos documentos. Quando a base muda, os dois precisam mudar junto: o índice não pode guardar trecho de documento que não existe, e uma resposta gerada com a base antiga não pode ser servida com a nova.

## Opções consideradas

1. Só corrigir o `reindex` para apagar trechos órfãos. Resolve a pergunta nova. A pergunta já feita continua no cache.
2. Apagar do cache as respostas que citam o documento removido ou alterado. Não pega o "Não encontrei" guardado antes de um documento novo (ele não cita nada), nem a resposta que citava outro documento e que, com a base nova, seria outra.
3. TTL nos caches. Serve resposta revogada até expirar, e no INC-03 isso virou 14 pedidos de reembolso.
4. Apagar todas as respostas da empresa a cada mudança. Correto, mas depende de todo caminho que escreve na base lembrar de chamar a limpeza; um esquecimento volta a servir resposta velha em silêncio.
5. **Versão do índice na chave, mais limpeza como manutenção.** `knowledge.index_version(tenant)` é o `md5` dos pares `doc_id:doc_hash` que estão em `chunks` daquela empresa. Ela entra no escopo do cache ([ADR 0001](0001-chave-e-politica-do-cache-de-respostas.md)), então uma resposta gerada com outra versão não casa com nenhuma chave. Depois de cada publicação ou remoção, `refresh_derived` reindexa e apaga as linhas de versão antiga (`cache.purge_stale`), só para não acumular lixo.

## Decisão

Opção 5, com o `reindex` corrigido (opção 1) por baixo:

- [knowledge.py](../../app/assistant/knowledge.py) `reindex`: remove os trechos de documentos que não estão mais em `documents` (`summary.removed`), reindexa os alterados dentro de uma transação (apaga e insere os trechos do documento juntos) e devolve a versão nova. Rodar de novo não muda nada (idempotente).
- A correção não depende da limpeza: mesmo que uma linha velha fique na tabela, ela tem outra `version` e nunca é lida.
- A versão é derivada do próprio índice, não de um contador. Se a base volta ao mesmo conteúdo (o RH republica o documento original), a versão volta ao mesmo valor, e as respostas daquela versão estão corretas para ela.

## Consequências

- Melhor: publicar, alterar ou remover documento invalida tudo o que derivava da versão anterior, pelo mesmo mecanismo nos três casos.
- Pior: qualquer publicação esfria todo o cache da empresa, inclusive respostas sobre documentos que não mudaram. O RH publica poucas vezes por mês, e o custo de uma pergunta reaprendida é uma chamada (~US$ 0,0013). Se isso pesar, o passo seguinte é versionar por documento recuperado, com outra decisão.
- Pior: cada `/ask` de política faz uma consulta de agregação em `chunks` da empresa (dezenas de linhas hoje).
- Fora de escopo: concorrência entre publicação e pergunta (uma resposta gerada no meio do reindex pode ser gravada com a versão nova). O enunciado declara concorrência fora do desafio.
- Vigiar: o resumo do reindex na resposta do `POST`/`DELETE /admin/documents` traz `removed`, `version` e `purged_answers`; o span `cache.lookup` traz `app.cache.version`.

## Evidência

Itens da suíte ([evals/incidents.jsonl](../../evals/incidents.jsonl)):

| Item | O que prova |
|---|---|
| `inc03-academia-removida-pergunta-repetida` | depois da remoção, a pergunta já feita não devolve R$ 80,00 nem cita o documento |
| `inc03-academia-removida-pergunta-nova` | uma pergunta nunca feita não acha trecho do documento removido |
| `inc03-documento-alterado-pergunta-repetida` | a versão alterada substitui a anterior para a pergunta já feita |
| `inc03-documento-novo-pergunta-repetida` | um "Não encontrei" guardado antes da publicação não sobrevive a ela |
| `reindex-documento-alterado-pergunta-nova` | não regressão: depois da alteração, só a versão nova é encontrada |

Pela borda (roteiro do avaliador, passo 4):

```
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"],"version":"9a0652453946a054","purged_answers":4}}
ask tok-carlos "Qual o valor do auxílio academia?"           -> "Não encontrei ...", origin model
ask tok-ana "Como funciona o auxílio academia da empresa?"  -> "Não encontrei ...", origin model
```

E no banco: `select count(*) from chunks where doc_id = 'auxilio-academia'` → 0.
