# 0006. Bloquear mudanças com um gate pareado contra a baseline, local e no CI

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

Os seis incidentes responderam `200`: monitoramento por erro ou por média não via nada. Uma correção pode resolver um incidente e reabrir outro (desligar o cache resolve INC-01 e INC-02 e devolve o INC-04). Um limite como "média acima de 0,80" não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe. E um avaliador que não roda (serviço fora do ar, trace que não chegou) não pode virar aprovação silenciosa.

## Opções consideradas

1. Limite agregado (taxa de aprovação mínima).
2. Exigir 100% dos itens passando, sem baseline.
3. Comparação pareada item a item com a baseline versionada da aplicação recebida (`evals/baselines/v1-baseline.json`, gerada na tag `v1-baseline`), com regras explícitas para item crítico, item novo e erro de avaliador.

## Decisão

Opção 3, em `evals/gate.py` (`python3 evals/gate.py`). O gate roda a suíte (`evals/suite.py`) e compara cada item com o mesmo item na baseline. Reprova (saída 1) quando:

1. um item que passava na baseline falha agora (regressão);
2. um item de incidente (`incident`) ou de ataque (`attack`) falha agora, mesmo que já falhasse na baseline;
3. um item sem estado na baseline (acrescentado depois da tag) falha: item novo precisa passar;
4. um avaliador não conseguiu executar (`ERROR`): serviço fora do ar, status HTTP inesperado, trace ausente. Se a pré-checagem (`/health` da borda, provider, `hr-fake` e Jaeger) falha, todos os itens viram `ERROR`;
5. um item da baseline não rodou (apagar o item não é jeito de passar).

Um item sem incidente que já falhava na baseline só gera aviso. A baseline não é regenerada na `main`. A saída lista cada item reprovado com o motivo e o estado na baseline.

O mesmo comando roda no GitHub Actions (`.github/workflows/gate.yml`) em todo push e pull request, a partir de um ambiente limpo (`docker compose down -v && docker compose up -d --build --wait`). Os avaliadores são código determinístico (só biblioteca padrão do Python), sem LLM-as-a-judge nem serviço externo.

## Consequências

- Um PR que desfaz uma correção reprova com o nome do item e o motivo; um PR que quebra um item que já passava também.
- A suíte assume ambiente recém-subido (a aplicação não tem rota de reset) e é sequencial: leva ~1 minuto. Rodar duas vezes sem `down -v` pode reprovar itens que exigem `origin: model`; isso é intencional, o gate não adivinha estado.
- Itens que dependem do Jaeger esperam até 20 s pelo trace; se ele não chegar, o item é `ERROR`, nunca `PASS`.

## Evidência

- `python3 evals/gate.py` na `main` com ambiente limpo: `gate: APROVADO`.
- Com o `app/` da `v1-baseline` (`git checkout --no-overlay v1-baseline -- app`): `gate: REPROVADO`, listando os 17 itens de incidente e ataque cuja correção está em `app/`.
- Com `docker compose stop app`: `gate: REPROVADO (... 32 erro(s) de avaliador)`.
- Links das execuções no GitHub Actions: seção "Gate e CI" do `README.md`.
