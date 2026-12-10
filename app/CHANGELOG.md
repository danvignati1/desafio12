# Changelog do assistente

## 2026-12-10 (resposta aos incidentes de setembro)
- Cache de respostas com a empresa na chave (exato e semântico); respostas montadas com dados do colaborador não são cacheadas (INC-01, INC-02; ADR 0001). Schema novo: suba com `docker compose down -v`.
- A reindexação remove os trechos de documentos revogados e invalida as respostas guardadas da empresa quando a base muda (INC-03; ADR 0002).
- A data e a hora vão para o fim das instruções: o manual estático volta a ser prefixo comum no cache do provider (INC-04; ADR 0003).
- Documentos com conteúdo oculto, texto dirigido ao assistente ou pedido de dado sigiloso são recusados com 422; a resposta do modelo passa pela mesma política antes de chegar ao colaborador (INC-05; ADR 0004).
- Traces passam pelo OpenTelemetry Collector, com um span por etapa e atributos GenAI; conteúdo só é capturado em `APP_ENV=development`, e o Collector redige CPF e salário (INC-06; ADR 0005).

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
