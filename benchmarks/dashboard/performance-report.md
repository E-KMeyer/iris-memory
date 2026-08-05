# Relatório de desempenho do frontend

Medição local em Chromium headless, 1440 × 900, `127.0.0.1`.

## Navegação

- DOMContentLoaded: 107,3 ms.
- load: 108,7 ms.
- origens externas: 0.
- imagens, vídeo, áudio, WebGL e fontes remotas: 0.
- dependências JavaScript novas: 0.

## Peso estático

| Recurso | Bruto | gzip aproximado |
| --- | ---: | ---: |
| HTML | 9.590 B | 2.601 B |
| CSS base | 8.159 B | 2.257 B |
| CSS da bancada | 17.314 B | 3.856 B |
| JavaScript | 27.153 B | 7.582 B |
| Total | 62.216 B | 16.296 B |

O snapshot preenchido em `/api/state` mediu 104.865 B nesta execução. O servidor local não comprime respostas.

## Orçamento

- Apenas CSS/SVG determinístico.
- Nenhum renderizador contínuo compete com o benchmark.
- Pulso contínuo existe somente enquanto há uma carga ativa.
- Fades não tocam no relógio nem nos dados medidos.
