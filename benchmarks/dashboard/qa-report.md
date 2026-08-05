# Relatório de QA — IRIS Efficiency Observatory

Data: 2026-08-05  
Alvo principal: Chromium, 1440 × 900, servidor local.

## Fluxo validado

1. Estado inicial carregou com Start habilitado, 0/5 cargas, quatro sinais, três sistemas e sete gráficos.
2. Start iniciou uma execução real e ficou desabilitado durante o processamento.
3. O estado `running` exibiu “Coletando evidência” e exatamente um próximo segmento ativo.
4. A execução terminou em `complete`, com 5/5 segmentos concluídos.
5. Foram renderizadas 15 linhas suportadas e 75 marcadores medidos.
6. Cobertura, contexto estrutural, latência exata e ingestão durável da Iris receberam valores.
7. O servidor manteve o mesmo PID e o mesmo horário de início antes e depois do benchmark.

## Resultado observado

- Cobertura Iris: 7/8.
- Contexto estrutural no último ponto: 331 proxy.
- Latência exata Iris no ensaio: 61,24 ms.
- Ingestão durável Iris no ensaio: 33,2 mil eventos/s.
- Conclusão do protocolo: diagnóstico sem ranking por proveniência inelegível nesta execução.

Os valores são evidência daquele ensaio local; não são fixtures incorporadas à interface.

## Integridade da interface

- 0 erros de console.
- 0 exceções de página.
- 0 requisições falhas.
- 0 overflow horizontal em 1440 × 900.
- foco programático e visível confirmado no botão Start.
- modo de movimento reduzido confirmado.

## Evidência visual

- `screenshots/results-1440x900.png`
- `screenshots/results-reduced-1440x900.png`
