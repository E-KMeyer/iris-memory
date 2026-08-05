# Limitações conhecidas

- Os workloads são sintéticos e não provam qualidade em datasets públicos de memória longa.
- CPU, pico de RAM, energia e custo de modelo/API ainda não são medidos.
- O proxy `ceil(codepoints / 3.5)` não é um tokenizer de modelo.
- Artefatos de armazenamento carregam responsabilidades diferentes e não devem ser tratados como equivalentes.
- A Iris ainda não passa o gate de extração estrutural nativa.
- Execuções com árvore suja, fontes externas alteradas ou menos de três repetições exibem valores, mas suprimem posição e vitória/derrota.
- Desktop 1440 × 900 é o alvo principal. A janela estreita oferece somente fallback funcional.
- A conexão SSE é intencionalmente persistente; ferramentas que esperam `networkidle` precisam usar o snapshot renderizado como prontidão.
