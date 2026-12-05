# Changelog

## 1.2 (05/12/2026)

- `nonews.py --abrir <id>` abre direto uma notícia (com o app aberto ou fechado).
- `nucleo.py --atualizar [tópico]` baixa um tópico e grava o cache sem abrir janela.
- Os dois servem a extensão Astro Agenda, que mostra os destaques no painel do relógio do GNOME.

## 1.1 (04/12/2026)

- Temas Grafite, Meia-noite e Papel, iguais aos do Sense8 e do WriteSome.
- Popover de Aparência (Ctrl+Shift+A) com tema e cor de destaque em bolinhas.
- Cores de destaque novas: Rosa, Âmbar, Menta e Ardósia.
- Opção de iniciar com o sistema no menu.

## 1.0 (03/12/2026)

- Núcleo: feeds RSS/Atom, busca no Bing News com reserva no Google News, extrator do modo leitura e estado.
- Janela: tópicos, lista com cabeçalhos por período, leitor com temas Padrão, Sépia e Noite, preferências de tópicos.
- Página original dentro do app (WebKit com bloqueio de anúncios), em processo separado.
- Filtro de idioma nas buscas, suporte ao MSN e remoção de chamadas de divulgação.
- 10 novidades:
  - cartões com imagem na prévia;
  - aba Impacto da semana;
  - galeria de imagens;
  - outras fontes da mesma história;
  - histórico;
  - continuar de onde parou;
  - modo foco;
  - exportar para Markdown;
  - alertas por palavra;
  - importar e exportar OPML.
- Memória: orçamento em bytes para as imagens e arenas do malloc limitadas. Com cartões, caiu de 273 para cerca de 150 MiB.
- Ícone na linha do Sense8, instalador, desinstalador e testes.
