# Relatório de QA — IRIS Benchmark

Data: 2026-08-05  
Alvo: Chromium, 1440 × 900, servidor local.

## Fluxo validado

1. Estado inicial: três alvos, sete gráficos e sete seletores de métrica.
2. Start bloqueou os três alvos, exibiu `Carregando`, `aria-busy` e o estágio ativo.
3. Os sete gráficos permaneceram simultâneos no painel `live` durante a coleta.
4. O smoke `randomized_mixed` terminou em 3/3 e abriu automaticamente o painel `review`.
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
13. Cada observação cronometrada acrescentou apenas um endpoint provisório
    tracejado/vazado; o `sample` consolidado o substituiu sem entrar duas vezes.
14. Uma sequência sintética de 1.000 eventos de progresso foi coalescida sem
    reconstruir os SVGs; gaps de sequência acionam reconciliação por snapshot.

## Integridade

- 153 testes Python aprovados.
- lint, JavaScript e build aprovados.
- 0 erros de console, exceções de página ou requisições falhas.
- 0 overflow horizontal ou vertical em 1440 × 900 nos estados `running` e `complete`.
- movimento reduzido: animações provisórias desativadas sem esconder progresso.
- Playwright: 17 extensões provisórias e burst de 1.000 eventos em 1,1 ms.
- smoke real: 54 observações, 124 eventos SSE monotônicos, três seeds e hashes
  semânticos/grafo correspondentes entre os sistemas.
- execução em árvore suja exibiu `INELEGÍVEL`, sem posição ou vitória falsa.
- endpoint do laudo rejeitou alvo inválido (`422`) e resultado ausente (`409`).
- o processo do servidor permaneceu estável durante benchmark, download e navegação.

## Evidência visual

- `/tmp/iris-streaming-ui-1440x900.png` (artefato local descartável de QA)
- resultado, laudo e capturas da campanha permanecem em `benchmark-results/`
  (diretório operacional ignorado pelo Git).
