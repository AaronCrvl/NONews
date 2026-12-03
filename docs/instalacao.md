# Instalação e testes

## Requisitos

Linux com GTK 4.8+ e libadwaita 1.2+ (testado no Debian 12, X11). No Debian/Ubuntu:

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
sudo apt install gir1.2-webkit2-4.1   # opcional: página original dentro do app
```

Sem o WebKit, o modo leitura funciona normal e a página original abre no navegador.

## Instalar

```bash
./install.sh
```

Instala só para o seu usuário, sem root:

- o app em `~/.local/share/nonews/`;
- os ícones em `~/.local/share/icons/hicolor/`;
- o atalho no menu em `~/.local/share/applications/`.

## Desinstalar

```bash
./uninstall.sh          # mantém tópicos, salvos e histórico
./uninstall.sh --tudo   # apaga também config, estado e cache
```

## Testes

```bash
python3 -m unittest -v
```

São 22 testes do `nucleo.py`, sem rede e sem tela:

- leitura de RSS, Atom e Bing;
- busca com fallback;
- filtro de idioma;
- extrator do modo leitura (metadados, blocos, lixo, JSON-LD);
- Markdown, agrupamento de histórias, relacionadas e OPML;
- persistência do estado.

## Estrutura

```
src/        nonews.py (janela), nucleo.py (lógica), pagina.py (WebKit)
data/       ícones e o modelo do atalho (.desktop)
tests/      testes do núcleo (unittest)
docs/       arquitetura, uso, instalação e prints
```
