# Limitações conhecidas

- Os workloads são sintéticos e não provam qualidade em datasets públicos de memória longa.
- CPU, RSS e I/O são snapshots do harness e de filhos no início/fim da campanha;
  não são uma série temporal nem atribuição isolada por sistema. Energia e custo
  de modelo/API não são medidos.
- O proxy `ceil(codepoints / 3.5)` não é um tokenizer de modelo.
- Artefatos de armazenamento carregam responsabilidades diferentes e não devem ser tratados como equivalentes.
- A Iris ainda não passa o gate de extração estrutural nativa.
- Execuções com árvore suja, fontes externas alteradas ou menos de três repetições exibem valores, mas suprimem posição e vitória/derrota.
- Desktop 1440 × 900 é o alvo principal. A janela estreita oferece somente fallback funcional.
- A conexão SSE é intencionalmente persistente; ferramentas que esperam `networkidle` precisam usar o snapshot renderizado como prontidão.
- A campanha local é single-run: concorrência, saturação, cancelamento forçado,
  kill/restart e soak prolongado permanecem gates separados.
- O deadline é conferido entre observações reais; um subprocesso em andamento
  continua sujeito ao timeout próprio antes de a execução publicar `timed_out`.
