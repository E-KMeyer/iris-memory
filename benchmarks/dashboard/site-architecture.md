# Arquitetura da experiência

## Fluxo

1. Selecionar Iris Memory, OptMem ou Graphify como memória-alvo.
2. Pressionar `Start`.
3. Acompanhar sete gráficos simultâneos e cinco cargas reais sem scroll.
4. Ao concluir, analisar um gráfico ampliado.
5. Usar `Ver grade` e `Ver análise` para alternar as duas leituras sem repetir a execução.
6. Gerar um laudo HTML determinístico para o alvo selecionado, sem repetir ou alterar a execução.
7. Alternar entre tokens, latência, ingestão e armazenamento sem perder os pontos gravados.
8. Trocar a memória-alvo para recalcular destaque, posição e vitória/derrota sobre o mesmo ensaio.

## Hierarquia fixa

1. Barra: identidade, seletor de alvo, conexão, relógio e Start.
2. Faixa: progresso, validade do protocolo, repetições, gates e resultado do alvo.
3. Estado `live`: grade 4 × 2 com todas as métricas.
4. Estado `review`: sete seletores, gráfico ampliado, valores e posições.

## Estados

- `idle`: grade ao vivo sem dados.
- `running`: alvo bloqueado, pontos entram via SSE.
- `complete`: análise ampliada ou grade completa, ambas sobre a série persistida pelo servidor.
- `ineligible`: valores continuam visíveis, classificação é suprimida.
- `error` e `offline`: falha de execução e conexão são distintas.

## Contrato

O frontend não calcula score universal. Vitória/derrota existe por métrica, no último ponto, somente quando `measurement_protocol.conclusion_eligible` é verdadeiro. `N/D` nunca vira zero.
