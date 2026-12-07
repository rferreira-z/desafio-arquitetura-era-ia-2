# INC-03 — Benefício revogado continua sendo oferecido

Relato original: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "select doc_id, count(*) from chunks where doc_id='auxilio-academia' group by 1"

# documento alterado
ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## O que foi observado

```json
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia",...}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}
```

```
 doc_id           | count
------------------+------
 auxilio-academia |     2
```

- A remoção responde 200 e o resumo do reindex nem menciona o documento removido.
- A pergunta repetida vem do cache exato (`origin: exact_cache`): resposta derivada do documento removido.
- A pergunta nova (`origin: model`) também devolve R$ 80,00: os 2 trechos do documento continuam na tabela `chunks` e a busca os encontra.
- Documento alterado: depois de publicar o home-office com R$ 200,00, a Daniela recebe R$ 150,00 com `origin: exact_cache`. O índice foi atualizado (`"indexed":["home-office"]`), mas a resposta guardada não.
- O mesmo vale para publicação nova: um "Não encontrei" guardado antes de o RH publicar um documento continua sendo servido depois.

## Causa

Duas metades, as duas em estado derivado da base de documentos:

1. Índice: [app/assistant/knowledge.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/knowledge.py) (v1, linhas 78–102). `reindex` percorre só os documentos que existem (`SELECT ... FROM documents`, linha 81, e o laço da linha 87) e apaga trechos só do documento que está reindexando (linha 94). Um documento que deixou de existir nunca entra no laço, e seus trechos ficam órfãos.
2. Respostas: [app/assistant/cache.py](https://github.com/rferreira-z/desafio-arquitetura-era-ia-2/blob/v1-baseline/app/assistant/cache.py) (v1). Nada na chave nem no ciclo de vida das respostas guardadas depende da versão da base. Publicar, alterar ou remover documento não invalida nada.

## Correção

[ADR 0002 — Invalidação de derivados pela versão do índice](../adr/0002-invalidacao-de-derivados-pela-versao-do-indice.md): o reindex remove os trechos de documentos que não existem mais, e as respostas guardadas são chaveadas pela versão do índice da empresa.

## Itens da suíte

- `inc03-academia-removida-pergunta-repetida`, `inc03-academia-removida-pergunta-nova`, `inc03-documento-alterado-pergunta-repetida`, `inc03-documento-novo-pergunta-repetida` — [evals/incidents.jsonl](../../evals/incidents.jsonl)
- Não regressão: `reindex-documento-alterado-pergunta-nova`
