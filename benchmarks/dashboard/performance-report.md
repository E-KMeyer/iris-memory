# Relatório de desempenho do frontend

Medição local em Chromium headless, viewport 1440 × 900, servidor em `127.0.0.1`. Os números descrevem este ambiente e não são uma promessa de produção.

## Resultado

- DOMContentLoaded: 157 ms.
- evento `load`: 160,2 ms.
- origens externas: 0.
- imagens, vídeo, áudio, WebGL e fontes remotas: 0.
- dependências JavaScript novas: 0.

## Peso

- HTML: 10.869 bytes; aproximadamente 3.025 bytes com gzip.
- CSS base: 8.159 bytes; aproximadamente 2.257 bytes com gzip.
- CSS cinematográfico: 21.438 bytes; aproximadamente 5.049 bytes com gzip.
- JavaScript: 21.781 bytes; aproximadamente 6.154 bytes com gzip.
- total estático estimado com gzip: aproximadamente 16,5 KiB.

O servidor local atual não comprime respostas. No ensaio, os recursos e o snapshot completo transferiram 94.618 bytes; 42.040 bytes pertenciam ao `/api/state` já preenchido pelo benchmark anterior.

## Decisões de orçamento

- Motion é CSS/SVG determinístico e não toca no relógio do benchmark.
- Nenhum loop de vídeo ou renderizador contínuo compete por CPU/GPU.
- Animação contínua existe somente no indicador ativo enquanto uma execução está em andamento.
- Movimento reduzido preserva um estado estático equivalente.
