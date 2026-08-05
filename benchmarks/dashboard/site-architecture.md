# Arquitetura da experiência

## Fluxo principal

1. O operador identifica conexão, estado e parâmetros congelados.
2. O operador pressiona `Start`.
3. Uma trilha de cinco cargas mostra progresso observável enquanto as curvas recebem pontos reais.
4. O painel de sinais da Iris resume cobertura, contexto, latência e ingestão sem esconder lacunas funcionais.
5. O operador compara os sete gráficos e lê a conclusão do protocolo.

## Hierarquia da tela

1. Barra de comando: identidade, protocolo, conexão, relógio e Start.
2. Pulso de execução: estado global e cinco cargas medidas.
3. Sinais da Iris: eficácia funcional e indicadores de recursos do último ponto.
4. Candidatos: descrição, cobertura e linguagem visual de cada série.
5. Protocolo: validade, assimetrias e limites de interpretação.
6. Gráficos: contexto → latência → ingestão/armazenamento.

## Estados obrigatórios

- `idle`: sem resultado; valores mostram `—` e gráficos aguardam Start.
- `running`: Start bloqueado, progresso ativo e pontos entram ao vivo.
- `complete`: resultado, conclusão e duração persistem sem encerrar o servidor.
- `experimental`: dados diagnósticos visíveis, mas sem ranking ou conclusão.
- `error`: falha anunciada no estado global; execução pode ser tentada novamente.
- `offline`: conexão indisponível é distinta de benchmark com erro.

## Contrato de dados

A interface não calcula um score universal. Ela apresenta `independent_readiness`, `measurement_protocol`, `benchmark_series`, `token_efficiency` e `resource_views` fornecidos pelo backend. Razões derivadas no cliente são apenas apresentação do último ponto e sempre mantêm unidade e direção.
