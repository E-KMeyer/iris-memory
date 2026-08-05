# Relatório de acessibilidade

Alvo: WCAG AA. A inspeção não equivale a uma declaração completa de conformidade.

## Verificado

- H1 único e títulos hierárquicos para coleta e revisão.
- Start, três alvos e sete métricas usam controles nativos com foco visível.
- Alvo expõe `aria-pressed`; métrica ativa expõe `aria-selected`.
- Estado usa `role=status`; cargas usam `role=progressbar` com valor atualizado.
- Painel inativo recebe `aria-hidden` e não aceita ponteiro.
- SVGs têm nome e descrição; valores finais também aparecem em texto e tabela.
- Sistemas diferem por rótulo, cor e padrões sólido, tracejado e pontilhado.
- `prefers-reduced-motion` reduz todas as transições sem ocultar dados.

## Contraste

- Texto principal `#f2f4fb` sobre `#070914`: contraste alto.
- Texto secundário `#a3acc0` e discreto `#7f899f` permanecem acima de 4,5:1.
- As três linhas permanecem acima de 3:1 sobre o plot `#080c18`.
- Verde e vermelho nunca são o único sinal: `VENCE`, `PERDE` e `INELEGÍVEL` acompanham a cor.

## Pendente

- teste com leitor de tela real;
- auditoria com engine dedicada;
- validação por usuário de tecnologia assistiva.
