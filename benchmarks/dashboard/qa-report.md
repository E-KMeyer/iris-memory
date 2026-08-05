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
10. `Gerar laudo` permaneceu oculto antes e durante a execução e apareceu nos
    painéis `live` e `review` somente após um resultado completo.
11. O download produziu um HTML autocontido de 187.025 bytes com quatro análises
    custo × retorno, seis seções, provas algorítmicas, hash SHA-256 do resultado e
    anexo JSON canônico.
12. A troca `Ver grade` → `Ver análise` preservou o acesso ao laudo e não reiniciou
    o servidor.

## Integridade

- 134 testes Python aprovados.
- lint, JavaScript e build aprovados.
- 0 erros de console, exceções de página ou requisições falhas.
- 0 overflow horizontal ou vertical em 1440 × 900 nos estados `running` e `complete`.
- movimento reduzido: transições efetivas de `0.01 ms`.
- execução em árvore suja exibiu `INELEGÍVEL`, sem posição ou vitória falsa.
- endpoint do laudo rejeitou alvo inválido (`422`) e resultado ausente (`409`).
- o processo do servidor permaneceu no PID `2050168` durante benchmark, download
  e navegação.

## Evidência visual

- `screenshots/results-1440x900.png`
- `screenshots/results-reduced-1440x900.png`
- `benchmark-results/technical-dashboard/review-with-report-1440x900.png`
- `benchmark-results/technical-dashboard/laudo-first-view-1440x900.png`
