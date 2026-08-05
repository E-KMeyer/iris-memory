# Limitações conhecidas

- Os workloads são sintéticos e não provam qualidade em datasets públicos de memória longa.
- CPU, pico de RAM, energia e custo de modelo/API ainda não são medidos.
- O proxy `ceil(codepoints / 3.5)` não é um tokenizer de modelo.
- Artefatos de armazenamento carregam responsabilidades diferentes e não devem ser tratados como equivalentes.
- A Iris ainda não passa o gate de extração estrutural nativa.
- A execução visualmente validada ficou inelegível para ranking porque sua proveniência não estava ligada a fontes limpas e reproduzíveis; a interface expôs isso em vez de ocultar.
- Desktop é o alvo principal. O layout estreito oferece fallback funcional, sem paridade de composição cinematográfica.
- A conexão SSE é intencionalmente persistente; ferramentas que esperam `networkidle` precisam usar o snapshot renderizado como prontidão.
