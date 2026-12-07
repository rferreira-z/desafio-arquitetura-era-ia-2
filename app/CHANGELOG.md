# Changelog do assistente

## 2026-12-07
Resposta aos incidentes INC-01 a INC-06 (docs/incidents/, decisões em docs/adr/).
- Cache de respostas com escopo: a chave contém a empresa e a versão (índice da empresa, modelo e instruções). Perguntas sobre a situação do próprio colaborador não são cacheadas. (INC-01, INC-02; ADR 0001)
- Reindexação remove os trechos de documentos removidos, e toda mudança na base descarta as respostas derivadas da versão anterior. (INC-03; ADR 0002)
- A data e a hora atuais passam para o fim da mensagem de sistema: as instruções estáticas formam um prefixo estável para o cache do provider. (INC-04; ADR 0003)
- Publicação de documento recusa (422, com o motivo) conteúdo oculto, texto dirigido ao assistente e pedido de credencial ou dado pessoal com canal externo; a resposta do modelo é verificada antes de chegar ao colaborador e ao cache. (INC-05; ADR 0004)
- Traces exportados para o OpenTelemetry Collector, com um span por etapa e a chamada ao modelo nas GenAI semantic conventions. Conteúdo só em `APP_ENV=development`; CPF e salário redigidos no Collector. Header `X-Trace-Id` na resposta do `/ask`. (INC-06; ADR 0005)

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
