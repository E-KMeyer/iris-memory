# Handoff — IRIS Benchmark

## Executar

```bash
uv run python benchmarks/dashboard_server.py --daemon --open
uv run python benchmarks/dashboard_server.py --status
uv run python benchmarks/dashboard_server.py --stop
```

Interface: `http://127.0.0.1:8765`.

## Estrutura

- `index.html`: seletor de alvo e painéis `live`/`review`.
- `cinematic.css`: tela desktop sem scroll, legibilidade, estados e fades funcionais.
- `app.js`: snapshot, SSE, persistência do alvo, sete SVGs e classificação qualificada.
- `dashboard_server.py`: execução, proveniência e retenção do último resultado.

## Contratos

- Start é a única ação que inicia trabalho.
- Sete gráficos permanecem simultâneos durante a coleta.
- `complete` abre automaticamente o gráfico ampliado.
- `Ver grade` e `Ver análise` alternam as visualizações do mesmo resultado, sem nova execução.
- `Gerar laudo` baixa um HTML autocontido do alvo selecionado com evidência, trade-offs, provas algorítmicas e plano de ablação.
- Trocar alvo ou métrica não repete nem altera a medição gravada.
- Verde/vermelho só aparecem se a execução for elegível; amarelo bloqueia conclusão em árvore suja.
- Posições seguem a direção da métrica; `N/D` não participa do ranking.
- O servidor não encerra nem reinicia ao final de uma execução.

## Publicação

Servidor local, sem analytics, mídia, fontes remotas, segredos ou deploy de produção.
