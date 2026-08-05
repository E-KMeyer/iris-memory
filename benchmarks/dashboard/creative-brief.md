# IRIS Benchmark — direção de interface

## Evidências

- Ferramenta técnica desktop para comparar Iris Memory, OptMem e Graphify.
- O backend transmite cinco pontos reais por SSE para sete métricas.
- O operador escolhe uma memória-alvo; todas as séries permanecem visíveis.
- Cobertura funcional e proveniência qualificam qualquer comparação de recursos.

## Decisão

Construir uma bancada de medição sem narrativa promocional. A tela tem dois estados: durante a coleta, sete gráficos simultâneos; ao concluir, um gráfico ampliado com seletores de métrica, tabela final e resultado da memória-alvo. O movimento é limitado ao progresso e ao fade entre dados.

## Ação e linguagem

- Ação primária única: `Start`.
- Rótulos curtos, valores, unidades, direção e `N/D` ocupam a interface.
- Verde e vermelho são reservados a vitória e derrota qualificadas; amarelo indica execução inelegível.
- Nenhum score universal, claim ou texto decorativo.

## Hipóteses reversíveis

- Aceite principal em 1440 × 900 sem scroll.
- Estado completo substitui automaticamente a grade ao vivo pela análise ampliada.
- O alvo pode ser trocado depois da execução sem repetir o benchmark.
