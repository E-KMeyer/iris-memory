# Relatório de acessibilidade

Alvo de projeto: WCAG AA. Este relatório registra inspeção automatizada e manual limitada; não declara conformidade total nem substitui teste com tecnologia assistiva.

## Verificado

- Um `h1` identifica o produto e títulos seguem hierarquia por seção.
- Start é um botão nativo, alcançável por teclado e com foco visível.
- Estado global usa região `status` com `aria-live="polite"`.
- O pulso de carga usa `role="progressbar"`, limites 0–5 e valor atualizado.
- Cada SVG possui nome acessível, descrição textual e valores finais na legenda.
- Sistemas não dependem apenas de cor: rótulos e padrões sólido, tracejado e pontilhado permanecem.
- `prefers-reduced-motion: reduce` reduz animações a `0.01 ms` e mantém todo o conteúdo.

## Contraste medido

- Texto principal `#f4f6ff` / `#050713`: 18,61:1.
- Texto secundário `#9aa3bc` / `#050713`: 7,97:1.
- Texto discreto `#77809a` / `#050713`: 5,10:1.
- Linha Iris `#6556ff` / plot `#070b17`: 4,05:1, acima do limiar de 3:1 para gráficos.
- Linha OptMem `#008dff` / plot: 5,85:1.
- Linha Graphify `#14d9ef` / plot: 11,41:1.

## Pendente para alegar conformidade

- teste real com leitor de tela;
- auditoria automatizada com engine dedicada de acessibilidade;
- validação por usuário que dependa de tecnologia assistiva.
