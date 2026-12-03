# Como eu construí o NONews

Pair programming com IA (Claude): eu defini o produto, as restrições e a direção, revisei cada entrega e medi o resultado. A IA implementou dentro dessas regras.

## Regras do projeto

- **Mesmo padrão do Sense8 e do WriteSome:** GTK4/libadwaita, nomes em PT-BR, regiões e temas compartilhados.
- **Zero dependências fora do sistema:** nada de `feedparser`, `BeautifulSoup` ou `requests`; só a biblioteca padrão e o GTK.
- **Leveza medida:** CPU e PSS medidos a cada mudança. Foi assim que o vazamento de memória das capas apareceu, e foi corrigido.
- **Sem navegador:** a matéria abre no app; a página original só sob demanda, num processo isolado.
- **Atualização só com o app aberto:** nada rodando em segundo plano.

## Comandos

1. `Crie o NONews: leitor de notícias com tópicos configuráveis, temas e leitura dentro do app, sem navegador. Mesmo padrão de qualidade do Sense8 e do WriteSome.`
2. `10 funcionalidades. Obrigatórias: imagens na prévia e uma aba com as notícias de maior impacto da semana.`
3. `Ícone na linha visual do Sense8. Fixe o app na barra de tarefas.`
4. `Estruture como repositório: docs, testes, instalador e histórico do git.`
5. `README enxuto, focado em quem avalia. Detalhes em docs/.`

## Decisões que eu validei

- **Fontes de notícia:**
  - Bing News RSS como busca principal (traz o link real e a imagem);
  - Google News como reserva;
  - feeds dos portais quando o tópico pede.
- **Modo leitura:** extrator próprio em vez de uma biblioteca externa, com testes em páginas reais (g1, Canaltech, MSN).
- **WebKit:** no sistema só existe para GTK3, então a página original roda num processo à parte, que só sobe quando é chamado.
- **Impacto da semana:** a métrica é o número de fontes diferentes cobrindo a mesma história, não cliques nem popularidade.

## Build

```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit2-4.1
git clone <url-do-repo> NONews && cd NONews
python3 src/nonews.py           # rodar sem instalar
./install.sh                    # instalar em ~/.local
python3 -m unittest             # testes
```

Detalhes: [arquitetura](docs/arquitetura.md) · [uso](docs/uso.md) · [instalação](docs/instalacao.md)
