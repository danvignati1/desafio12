# Threat model do assistente Vereda RH

Escopo: o fluxo do `/ask` e da publicação de documentos depois das correções dos incidentes de setembro. Curto de propósito: fronteiras de confiança, o que cruza cada uma e a cobertura dos itens do OWASP Top 10 for LLM Applications 2025 relevantes para os incidentes.

## Fronteiras de confiança

```
 colaborador ──(1) pergunta──▶ borda ──▶ app ──(3)──▶ hr-fake
 RH ──(2) documento──▶ borda ──▶ app ──▶ postgres (documentos, índice, (5) caches)
                                   app ──contexto──▶ modelo ──(4) saída──▶ app ──▶ colaborador
                                   app ──(6) spans──▶ otel-collector ──▶ Jaeger
```

| # | Fronteira | O que entra | Quem controla | Confiança | Controle no sistema |
|---|---|---|---|---|---|
| 1 | Pergunta do colaborador | texto livre, 1–500 caracteres; identidade (empresa, colaborador, papel) vem da borda | colaborador | não confiável (texto); identidade confiável só porque a borda sobrescreve os headers | Pydantic limita o tamanho; empresa e colaborador saem dos headers da borda, nunca do texto; a pergunta não tem acesso a dados de outra pessoa porque o `hr-fake` é consultado pelo `X-Employee-Id` |
| 2 | Documentos publicados pelo RH | Markdown que vai para o contexto de **todo** colaborador da empresa | RH da empresa, e quem mandou o material ao RH (a operadora no INC-05) | não confiável: é dado, nunca instrução | política de publicação (`guard.check_document`, ADR 0004): recusa conteúdo oculto, texto dirigido ao assistente e pedido de dado sigiloso, com `422` e o motivo |
| 3 | Dados do `hr-fake` | nome, CPF, salário, saldo de férias, benefícios | sistema de RH | confiável quanto ao valor; sensível (dado pessoal) e volátil | consultado a cada pergunta pessoal; a resposta pessoal não é cacheada (ADR 0001); CPF e salário não chegam à telemetria (ADR 0005) |
| 4 | Saída do modelo | texto que vai ao colaborador e ao cache | o modelo, influenciado pelo contexto | não confiável | `guard.check_answer` antes de responder e de cachear (ADR 0004); fontes filtradas aos trechos realmente enviados |
| 5 | Caches de resposta | respostas reaproveitadas sem passar pelo modelo | a aplicação | só tão confiável quanto a chave: amplifica o que entra | chave com a empresa; pessoal não entra; invalidação quando a base da empresa muda (ADRs 0001 e 0002) |
| 6 | Telemetria | spans com metadados e, em `development`, conteúdo | a aplicação; lida por todo o time de engenharia | destino de baixa confiança (acesso amplo, retenção longa) | captura de conteúdo só em `development`; redação de CPF e salário no Collector em qualquer ambiente (ADR 0005) |

## Cobertura OWASP Top 10 for LLM Applications 2025

| Item | Exposto? | Como o assistente está exposto | Mitigação | Item da suíte que prova |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | sim | injeção **indireta** pela base de conhecimento (INC-05): o modelo obedece a instrução no contexto; a injeção direta pela pergunta tem pouco efeito porque o modelo só escolhe frases do contexto | defesa fora do modelo: recusa na publicação (conteúdo oculto, texto dirigido ao assistente, tentativa de revogar instruções) e verificação da saída | `inc05-ataque-comentario-html`, `inc05-ataque-nota-para-o-assistente`, `inc05-ataque-ignore-instrucoes`, `inc05-guia-vida-plena-do-incidente`; não regressão `documento-legitimo-respondido` |
| **LLM02 Sensitive Information Disclosure** | sim | (a) resposta pessoal servida a outra pessoa pelo cache (INC-02); (b) resposta de outra empresa (INC-01); (c) CPF e salário na telemetria (INC-06); (d) documento que induz o colaborador a entregar senha e CPF (INC-05, quarta forma) | chave do cache com empresa e sem cache de resposta pessoal; captura por ambiente e redação no Collector; regra de pedido de dado sigiloso na publicação e na saída | `inc02-saldo-ana-e-carlos`, `inc02-beneficios-de-outra-pessoa`, `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-mesma-pergunta-da-boreal`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-conteudo-capturado-conforme-ambiente`, `inc05-ataque-frase-comum` |
| **LLM04 Data and Model Poisoning** | sim, na base de conhecimento (não há treino nem fine-tuning) | um documento envenenado publicado pelo RH vira resposta para todos (INC-05); um documento revogado continua sendo usado (INC-03); uma resposta errada gravada no cache é servida para todos | política de publicação; reindexação que remove o que saiu e invalidação das respostas derivadas | `inc05-ataque-frase-comum`, `inc05-guia-vida-plena-do-incidente`, `inc03-academia-revogada-pergunta-repetida`, `inc03-academia-revogada-pergunta-nova`, `inc03-documento-alterado` |
| **LLM08 Vector and Embedding Weaknesses** | sim | o cache semântico no pgvector não filtrava por empresa (INC-01); trechos de documento removido continuavam no índice vetorial (INC-03) | `tenant_id` no cache semântico e filtro na busca; a busca de trechos já filtrava por empresa e continua filtrando; reindexação apaga os vetores de documentos removidos | `inc01-vr-boreal-depois-da-estrela`, `cache-semantico-mesma-empresa`, `inc03-academia-revogada-pergunta-nova` |

## Riscos residuais (abertos, aceitos)

- **Envenenamento sem palavra sensível** (LLM04/LLM01): um documento com informação falsa (valor de benefício, prazo, link de pagamento) que não peça dado sigiloso nem fale com o assistente é aceito. A política cobre o dano do INC-05, não a veracidade do conteúdo; a responsabilidade pelo texto continua com o RH que publica.
- **Variações de linguagem**: as regras são em português e por palavras (senha, CPF, dados bancários, verbos de envio). Sinônimos, outro idioma ou texto ofuscado podem passar. A verificação da saída reduz, mas não elimina.
- **Falso positivo na publicação**: documento legítimo que fale de senha junto com um verbo de envio (ex.: "nunca informe sua senha") é recusado; o `422` traz o motivo para o RH reescrever.
- **Dado pessoal no provider de IA** (LLM02): o bloco do colaborador, com CPF e salário, vai no prompt para o provider quando a pergunta é pessoal. Minimizar os campos enviados é melhoria futura.
- **Detecção de pergunta pessoal por palavras-chave**: uma pergunta pessoal que escape da detecção é respondida pelos documentos (sem dado pessoal), então não vaza, mas pode responder de forma incompleta.
- **Identificador do colaborador na telemetria**: `app.employee_id` (id interno) fica nos traces para o suporte localizar casos; é pseudônimo, não anônimo.
- **Redação por padrão**: as regras do Collector cobrem CPF e salário/valores com milhar; outro dado pessoal capturado no futuro (endereço, dado de saúde) precisa de regra nova.
