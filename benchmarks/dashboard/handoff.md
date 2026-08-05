# Handoff — IRIS Efficiency Observatory

## Executar

```bash
uv run python benchmarks/dashboard_server.py --daemon --open
uv run python benchmarks/dashboard_server.py --status
uv run python benchmarks/dashboard_server.py --stop
```

A interface fica em `http://127.0.0.1:8765`.

## Estrutura

- `index.html`: semântica, fluxo operacional e sete áreas de gráfico.
- `styles.css`: base funcional e fallback responsivo existente.
- `cinematic.css`: direção KaymaSoft, profundidade, estados e motion determinístico.
- `app.js`: snapshot, SSE, pulso, sinais e SVGs.
- `project-manifest.json`, `creative-brief.md`, `site-architecture.md`, `storyboard.md`, `motion-map.json`: contrato de direção.
- `asset-manifest.json`: confirma que não há mídia externa.

## Contratos que não devem ser quebrados

- Start continua sendo a única ação primária.
- Cada segmento concluído exige um evento `sample` real.
- Marcadores são medições; linhas são interpolação visual.
- N/D representa capacidade ausente ou não comparável e nunca vira zero.
- Cobertura funcional não é fundida em um score universal de velocidade.
- As três séries mantêm rótulo e padrão de linha além da cor.
- O conteúdo inteiro continua disponível com movimento reduzido.

## Publicação

Nenhum deploy de produção foi executado ou autorizado. O servidor permanece local e não usa segredos, analytics ou integrações externas.
