# Arquitetura

```
src/
  nucleo.py   sem interface: rede, feeds, extrator do modo leitura, agrupamento, estado e exportação
  nonews.py   janela GTK4/libadwaita: tópicos, lista, leitor, galeria e preferências
  pagina.py   página original em WebKitGTK (GTK3), processo separado e sob demanda
```

O `nucleo.py` não importa GTK, por isso os testes rodam sem tela e sem rede: o `baixador` é injetável.

## Fluxo de uma atualização

1. A janela manda cada tópico para um pool de 6 threads (`buscar_topico`).
2. Para cada palavra-chave, a busca vai ao RSS do Bing News; se ele não trouxer nada, ao Google News. Cada feed do tópico é baixado direto.
3. `ler_feed` normaliza RSS 2.0, Atom e os formatos de busca no mesmo dicionário:
   - tira o redirecionamento do Bing;
   - tira os parâmetros de rastreio do link;
   - descobre a fonte e a imagem.
4. `no_idioma` descarta manchetes de outros idiomas, e `juntar` remove repetidas (mesmo link ou mesmo título) e ordena da mais nova para a mais antiga.
5. O resultado volta à thread da interface com `GLib.idle_add`. Ali ele entra no cache do tópico (`~/.cache/nonews/topicos`) e no arquivo da semana.

A atualização automática roda só enquanto a janela está aberta (15, 30 ou 60 min, ou manual).

## Modo leitura

`extrair(html, url)`:

1. **Árvore leve:** `HTMLParser` da biblioteca padrão. Já descarta `script`, `style`, `nav`, `footer`, `aside`, formulários etc., e guarda as metas (`og:*`) e o JSON-LD.
2. **Miolo:** soma o texto de cada `<p>` nos antepassados (até 6 níveis) e escolhe o nó mais fundo com pelo menos 80% do maior total. Assim pega o corpo da matéria sem o "leia também" em volta. Parágrafos dentro de classes de comentários, menus ou compartilhamento são ignorados.
3. **Blocos:** parágrafos (em Pango markup, com negrito, itálico e links), intertítulos, citações, listas (exceto listas de links), imagens com legenda e código. Também caem fora as chamadas de divulgação ("siga no WhatsApp", "leia também"…).
4. **Plano B:** se o JSON-LD tiver o `articleBody` e a página não, usa o JSON-LD.
5. **MSN:** a página é montada em JavaScript, então o app usa a API de conteúdo do próprio MSN.

Matéria com pouco texto é marcada como `parcial`, e o leitor oferece a página original.

## Impacto da semana

- `palavras(titulo)`: tira acentos e palavras vazias, corta cada palavra nas 5 primeiras letras e guarda os números relevantes.
- `agrupar`: com um índice invertido por palavra, cada manchete é comparada só com os grupos que dividem alguma palavra com ela. Duas manchetes são a mesma história quando dividem 3 ou mais palavras e pelo menos metade das palavras da menor.
- **Nota de cada história:** `3 × fontes diferentes + manchetes + bônus de recência`. Só entram histórias com 2 fontes ou mais.

## Imagens e memória

- Decodificadas numa thread já no tamanho de exibição (`PixbufLoader` + `size-prepared`): miniatura 88×66, capa 360×150, leitor até a largura da coluna.
- Cache em disco (`~/.cache/nonews/imagens`, até 40 MiB, apagando as menos usadas) e na memória (LRU com orçamento de 16 MiB).
- `mallopt(M_ARENA_MAX, 2)` e `malloc_trim` ao fim de cada leva, para a memória das decodificações voltar ao sistema.
- Renderizador do GTK em Cairo (`GSK_RENDERER=cairo`), como nos outros apps.

## Estado

| Arquivo | O quê |
|---|---|
| `~/.config/nonews/config.json` | tópicos, aparência, região, alertas, fontes escondidas |
| `~/.local/state/nonews/lidos.json` | ids lidos (até 5000) |
| `~/.local/state/nonews/salvos.json` | salvos, com o texto extraído |
| `~/.local/state/nonews/semana.json` | arquivo dos últimos 7 dias |
| `~/.local/state/nonews/historico.json` | últimas 300 abertas |
| `~/.local/state/nonews/posicoes.json` | onde parou em cada matéria |
| `~/.cache/nonews/` | tópicos, imagens, cache do WebKit |

Toda gravação vai para um `.tmp` e só depois troca de nome: se o app cair no meio, o arquivo anterior continua inteiro.
