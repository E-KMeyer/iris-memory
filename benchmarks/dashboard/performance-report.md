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
| HTML | 10.704 B | 2.827 B |
| CSS base | 8.159 B | 2.257 B |
| CSS da bancada | 23.640 B | 4.990 B |
| JavaScript | 45.883 B | 11.566 B |
| Total | 88.386 B | 21.640 B |

O snapshot preenchido em `/api/state` mediu 104.865 B nesta execução. O servidor local não comprime respostas.

## Orçamento

- Apenas CSS/SVG determinístico.
- Nenhum renderizador contínuo compete com o benchmark.
- Eventos são coalescidos por `requestAnimationFrame`; progresso sem nova
  observação não reconstrói os SVGs.
- Pulso e indicadores contínuos existem somente enquanto há uma carga ativa.
- Fades não tocam no relógio nem nos dados medidos.
