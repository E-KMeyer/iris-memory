# Relatório de QA — IRIS Benchmark

Data: 2026-08-05  
Alvo: Chromium, 1440 × 900, servidor local.

## Fluxo validado

1. Estado inicial: três alvos, sete gráficos e sete seletores de métrica.
2. Start bloqueou os três alvos e exibiu exatamente um próximo segmento ativo.
3. Os sete gráficos permaneceram simultâneos no painel `live` durante a coleta.
4. A execução terminou em 5/5 e abriu automaticamente o painel `review`.
5. O gráfico ampliado exibiu séries, pontos e três linhas de valores finais.
6. `Ver grade` recuperou os sete gráficos gravados e `Ver análise` retornou ao gráfico ampliado sem nova execução.
7. A troca para “Ingestão” alterou gráfico, tabela, direção e resultado por fade.
8. A troca do alvo para Graphify atualizou destaque e estado sem repetir o benchmark.
9. O PID e o horário de início permaneceram iguais antes e depois do Start.

## Integridade

- 131 testes Python aprovados.
- lint, JavaScript e build aprovados.
- 0 erros de console, exceções de página ou requisições falhas.
- 0 overflow horizontal ou vertical em 1440 × 900 nos estados `running` e `complete`.
- movimento reduzido: transições efetivas de `0.01 ms`.
- execução em árvore suja exibiu `INELEGÍVEL`, sem posição ou vitória falsa.

## Evidência visual

- `screenshots/results-1440x900.png`
- `screenshots/results-reduced-1440x900.png`
