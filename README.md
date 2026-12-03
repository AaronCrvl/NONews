# NONews

Leitor de notícias para Linux: você define os tópicos, ele busca nas fontes e abre cada matéria dentro do app, em modo leitura, sem anúncios e sem navegador.

**Python 3 · GTK4 · libadwaita · WebKitGTK · RSS/Atom · extrator de HTML próprio**

| Início | Leitura | Impacto da semana |
|---|---|---|
| ![Início](docs/imagens/inicio.png) | ![Leitura](docs/imagens/leitor.png) | ![Impacto da semana](docs/imagens/semana.png) |

## Problema e solução

Eu lia notícias pulando de portal em portal, cada um com anúncio, pop-up e vídeo tocando sozinho. O NONews junta tudo num lugar só:

- **tópicos configuráveis:** palavras-chave viram buscas recentes, e feeds RSS entram direto;
- **modo leitura nativo:** só o texto, as imagens e os links da matéria;
- **Impacto da semana:** as histórias que mais fontes diferentes contaram nos últimos 7 dias.

## Destaques técnicos

- **Extrator de matérias próprio**, sem `BeautifulSoup` nem `readability`:
  - monta a árvore com o `HTMLParser` da biblioteca padrão;
  - acha o miolo da matéria somando o texto dos parágrafos em cada antepassado;
  - quando a página não traz o texto, usa o `articleBody` do JSON-LD.
- **Agrupamento de histórias:** índice invertido por palavra-chave para juntar a mesma notícia em fontes diferentes, em cerca de 7 ms para 270 manchetes.
- **Feeds sem dependências:** RSS 2.0, Atom e o RSS de busca do Bing e do Google News lidos com `xml.etree`. Inclui filtro de idioma e deduplicação por link e por título.
- **Memória medida:**
  - orçamento em bytes para as imagens;
  - decodificação já no tamanho em que a imagem é exibida;
  - arenas do malloc limitadas.
  - Com cartões, caiu de 273 para cerca de 150 MiB; com a lista compacta, fica em 112 MiB.
- **Página original isolada:** o WebKit roda num processo separado (GTK3), com bloqueio de anúncios, e só abre quando você pede.
- **22 testes** com `unittest`, sem rede.

## Rodar

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit2-4.1
git clone <url-do-repo> NONews && cd NONews
./install.sh          # ou, sem instalar: python3 src/nonews.py
python3 -m unittest
```

## Documentação

| | |
|---|---|
| [Como eu construí](CONSTRUCAO.md) | método, comandos dados à IA e build |
| [Uso](docs/uso.md) | recursos e atalhos |
| [Arquitetura](docs/arquitetura.md) | módulos, threads, extrator e estado |
| [Instalação](docs/instalacao.md) | requisitos, instalação e testes |
| [CHANGELOG](CHANGELOG.md) | evolução do projeto |

## Sobre

Faz parte do mesmo conjunto do [Sense8](https://github.com/AaronCrvl/Sense8): apps pequenos que criei para o meu ambiente Linux. Usei IA em pair programming: eu defini o produto, as restrições e a arquitetura, e revisei e medi cada entrega. O processo está em [CONSTRUCAO.md](CONSTRUCAO.md).

Licença [MIT](LICENSE).
