"""Testes do núcleo (sem rede e sem interface): python3 -m unittest"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
import nucleo  # noqa: E402

AGORA = 1_780_000_000

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>g1 &gt; Todas as not\xc3\xadcias</title>
<item><title>Congresso promulga a PEC da Seguran\xc3\xa7a</title><link>https://g1.globo.com/politica/noticia/pec.ghtml?utm_source=rss</link>
<description><![CDATA[<img src="https://s2.glbimg.com/foto.jpg"/> Resumo da <b>mat\xc3\xa9ria</b>]]></description>
<pubDate>Thu, 03 Dec 2026 15:47:00 -0300</pubDate></item>
<item><title>Sem link</title></item>
</channel></rss>"""

BING = b"""<?xml version="1.0" encoding="utf-8"?><rss xmlns:News="https://www.bing.com/news/search?q=x&amp;format=rss" version="2.0"><channel><title>linux - BingNews</title>
<item><title>Ubuntu 26.04 chega com novidades</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;aid=&amp;url=https%3a%2f%2fexemplo.com.br%2fubuntu-2604&amp;c=1</link>
<description>Texto</description><pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate>
<News:Source>Exemplo on MSN</News:Source><News:Image>http://www.bing.com/th?id=OVFT.abc&amp;pid=News</News:Image></item>
</channel></rss>"""

ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
<entry><title>Post novo</title><link rel="alternate" href="https://blog.exemplo.com/post"/>
<updated>2026-12-03T10:00:00Z</updated><summary>Oi</summary></entry></feed>"""

MATERIA = """<html><head><title>T</title>
<meta property="og:title" content="Toyota revela a nova Hilux">
<meta property="og:image" content="/img/capa.jpg">
<meta property="og:site_name" content="Canaltech">
<script type="application/ld+json">{"@type":"NewsArticle","author":{"name":"Danielle"},"datePublished":"2026-12-03T13:00:00-03:00"}</script>
</head><body class="share-buttons-everywhere">
<nav><p>Menu com um texto bem comprido que não deveria entrar na matéria de jeito nenhum aqui</p></nav>
<article><div class="conteudo">
<h1>Toyota revela a nova Hilux</h1>
<p>A nova geração da <b>Hilux</b> está a caminho da América do Sul, com produção na Argentina e lançamento previsto.</p>
<p>As entregas nas concessionárias começam em dezembro, segundo a <a href="/toyota">Toyota</a>, com versões híbridas.</p>
<figure><img src="/img/interna.jpg" width="800"><figcaption>A picape</figcaption></figure>
<h2>Motor</h2>
<p>O motor 2.8 turbodiesel segue na linha, com 204 cv e câmbio automático de seis marchas na versão de topo.</p>
<p>Leia também: outra matéria qualquer que não tem nada a ver com esta aqui e só atrapalha a leitura</p>
<span>Cupons e alertas de preço selecionados pela equipe, direto no seu WhatsApp e no seu e-mail.</span>
<ul class="related-posts"><li><a href="/a">Outra notícia relacionada número um</a></li></ul>
</div></article>
<footer><p>Rodapé com texto comprido o suficiente para parecer um parágrafo de verdade, mas não é.</p></footer>
</body></html>"""


class Feeds(unittest.TestCase):
    def test_rss(self):
        itens = nucleo.ler_feed(RSS, 'destaques', agora=AGORA)
        self.assertEqual(len(itens), 1)   # o item sem link fica de fora
        i = itens[0]
        self.assertEqual(i['fonte'], 'g1')
        self.assertEqual(i['imagem'], 'https://s2.glbimg.com/foto.jpg')
        self.assertEqual(i['resumo'], 'Resumo da matéria')
        self.assertEqual(i['topico'], 'destaques')
        self.assertNotEqual(i['data'], AGORA)

    def test_bing(self):
        i = nucleo.ler_feed(BING)[0]
        self.assertEqual(i['link'], 'https://exemplo.com.br/ubuntu-2604')   # sem o redirecionamento do Bing
        self.assertEqual(i['fonte'], 'Exemplo')                            # sem o "on MSN"
        self.assertTrue(i['imagem'].startswith('http://www.bing.com/th?id=OVFT.abc'))

    def test_atom(self):
        i = nucleo.ler_feed(ATOM)[0]
        self.assertEqual(i['link'], 'https://blog.exemplo.com/post')
        self.assertEqual(i['fonte'], 'Blog')

    def test_xml_quebrado(self):
        self.assertEqual(nucleo.ler_feed(b'<rss><channel><item>'), [])

    def test_id_ignora_rastreio(self):
        self.assertEqual(nucleo.id_de('https://a.com/x?utm_source=rss&id=2'), nucleo.id_de('https://a.com/x?id=2'))

    def test_juntar_sem_repetir(self):
        a = {'id': '1', 'titulo': 'Mesma manchete!', 'data': 10}
        b = {'id': '2', 'titulo': 'mesma manchete', 'data': 20}
        c = {'id': '3', 'titulo': 'Outra', 'data': 5}
        self.assertEqual([i['id'] for i in nucleo.juntar([[a, c], [b]])], ['2', '3'])

    def test_busca_cai_para_o_google(self):
        pedidos = []

        def baixador(url):
            pedidos.append(url)
            if 'bing.com' in url:
                raise OSError('fora do ar')
            return RSS, url, 'utf-8'
        itens, erros = nucleo.buscar_topico({'id': 't', 'termos': ['pec'], 'feeds': []}, 'br', baixador)
        self.assertEqual((len(itens), erros), (1, 0))
        self.assertIn('news.google.com', pedidos[1])

    def test_idioma(self):
        self.assertTrue(nucleo.no_idioma('Congresso promulga a PEC da Segurança Pública', 'br'))
        self.assertFalse(nucleo.no_idioma('Linux kernel 6.18 is out with new drivers', 'br'))
        self.assertFalse(nucleo.no_idioma('NVIDIA RTX Spark裝置支援Linux', 'br'))
        self.assertTrue(nucleo.no_idioma('Linux kernel 6.18 is out with new drivers', 'us'))


class ModoLeitura(unittest.TestCase):
    def setUp(self):
        self.a = nucleo.extrair(MATERIA, 'https://canaltech.com.br/carros/hilux/')

    def test_metadados(self):
        self.assertEqual(self.a['titulo'], 'Toyota revela a nova Hilux')
        self.assertEqual(self.a['site'], 'Canaltech')
        self.assertEqual(self.a['autor'], 'Danielle')
        self.assertEqual(self.a['imagem'], 'https://canaltech.com.br/img/capa.jpg')

    def test_blocos(self):
        tipos = [b[0] for b in self.a['blocos']]
        self.assertEqual(tipos, ['p', 'p', 'img', 'h', 'p'])   # sem o h1 repetido, sem "leia também" e sem a lista
        self.assertIn('<b>Hilux</b>', self.a['blocos'][0][1])
        self.assertIn('<a href="https://canaltech.com.br/toyota">', self.a['blocos'][1][1])
        self.assertEqual(self.a['blocos'][2][1:], ('https://canaltech.com.br/img/interna.jpg', 'A picape'))

    def test_sem_menu_rodape_e_divulgacao(self):
        texto = ' '.join(b[1] for b in self.a['blocos'])
        for lixo in ('Menu com', 'Rodapé', 'WhatsApp', 'relacionada'):
            self.assertNotIn(lixo, texto)

    def test_markup_valido(self):
        import html.parser
        for b in self.a['blocos']:
            if b[0] == 'p':
                html.parser.HTMLParser().feed(b[1])   # não lança

    def test_jsonld_quando_a_pagina_nao_tem_texto(self):
        corpo = 'Primeira frase longa da matéria. ' * 40
        pagina = ('<html><head><script type="application/ld+json">{"@type":"NewsArticle","headline":"H",'
                  f'"articleBody":"{corpo}"}}</script></head><body><div id="app"></div></body></html>')
        a = nucleo.extrair(pagina, 'https://x.com/a')
        self.assertTrue(a['blocos'])
        self.assertFalse(a['parcial'])

    def test_markdown(self):
        md = nucleo.para_markdown(self.a, {'titulo': 'x', 'fonte': 'y', 'link': 'https://l', 'data': AGORA})
        self.assertTrue(md.startswith('# Toyota revela a nova Hilux\n'))
        self.assertIn('**Hilux**', md)
        self.assertIn('[Toyota](https://canaltech.com.br/toyota)', md)
        self.assertIn('## Motor', md)


class Impacto(unittest.TestCase):
    def item(self, n, titulo, fonte, horas=1):
        return {'id': str(n), 'titulo': titulo, 'fonte': fonte, 'data': AGORA - horas * 3600, 'resumo': '',
                'imagem': '', 'link': f'https://x/{n}'}

    def test_agrupa_a_mesma_historia(self):
        itens = [self.item(1, 'Congresso promulga a PEC da Segurança Pública', 'g1'),
                 self.item(2, 'Após promulgação da PEC da Segurança Pública, Lula assina decreto', 'CNN Brasil'),
                 self.item(3, 'PEC da Segurança Pública é promulgada pelo Congresso', 'UOL'),
                 self.item(4, 'Bitcoin despenca 14% depois de alerta', 'InfoMoney'),
                 self.item(5, 'Bitcoin despenca 14% e mercado reage ao alerta', 'InfoMoney')]   # mesma fonte não conta
        top = nucleo.impactantes(itens, agora=AGORA)
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]['cobertura'], 3)
        self.assertEqual(top[0]['fontes'], ['CNN Brasil', 'UOL', 'g1'])

    def test_relacionadas(self):
        base = self.item(1, 'Congresso promulga a PEC da Segurança Pública', 'g1')
        outras = [base, self.item(2, 'PEC da Segurança Pública é promulgada pelo Congresso', 'UOL'),
                  self.item(3, 'Receita abre consulta ao lote do imposto de renda', 'UOL')]
        self.assertEqual([r['id'] for r in nucleo.relacionadas(base, outras)], ['2'])

    def test_opml_ida_e_volta(self):
        topicos = [{'nome': 'Tech & cia', 'feeds': ['https://a.com/feed?x=1&y=2'], 'termos': []},
                   {'nome': 'Vazio', 'feeds': [], 'termos': ['x']}]
        self.assertEqual(nucleo.ler_opml(nucleo.gerar_opml(topicos).encode()),
                         [('Tech & cia', 'https://a.com/feed?x=1&y=2', 'https://a.com/feed?x=1&y=2')])


class Estado(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.e = nucleo.Estado(os.path.join(self.pasta.name, 'estado'), os.path.join(self.pasta.name, 'cache'))

    def tearDown(self):
        self.pasta.cleanup()

    def novo(self):
        return nucleo.Estado(os.path.join(self.pasta.name, 'estado'), os.path.join(self.pasta.name, 'cache'))

    def test_lidos_e_salvos_persistem(self):
        self.e.marcar(['a', 'b'])
        self.e.marcar(['b'], False)
        self.e.salvar_lidos()
        self.assertTrue(self.e.alternar_salvo({'id': 'z', 'titulo': 'Z'}, {'blocos': []}))
        e = self.novo()
        self.assertTrue(e.lido('a') and not e.lido('b'))
        self.assertEqual(e.artigo_salvo('z'), {'blocos': []})
        self.assertFalse(e.alternar_salvo({'id': 'z'}))

    def test_posicao(self):
        self.e.guardar_posicao('a', 0.42)
        self.e.guardar_posicao('b', 0.99)   # leu até o fim: não guarda
        self.e.salvar_extras()
        e = self.novo()
        self.assertEqual((e.posicao('a'), e.posicao('b')), (0.42, 0))

    def test_semana_descarta_as_velhas(self):
        agora = time.time()
        self.e.guardar_semana([{'id': 'n', 'titulo': 'N', 'link': '', 'fonte': 'f', 'resumo': '', 'data': agora},
                               {'id': 'v', 'titulo': 'V', 'link': '', 'fonte': 'f', 'resumo': '', 'data': agora - 9 * 86400}])
        self.assertEqual(list(self.e.semana), ['n'])

    def test_historico_sem_repetir(self):
        for chave in ('a', 'b', 'a'):
            self.e.abriu({'id': chave, 'titulo': chave})
        self.assertEqual([h['id'] for h in self.novo().historico], ['a', 'b'])

    def test_config_corrompida(self):
        arquivo = os.path.join(self.pasta.name, 'config.json')
        with open(arquivo, 'w') as f:
            f.write('{quebrado')
        c = nucleo.ler_config(arquivo)
        self.assertEqual(c['regiao'], 'br')
        self.assertTrue(c['topicos'])

    def test_atualizar_sem_janela(self):
        antes = nucleo.buscar_topico
        cfg = nucleo.ler_config(os.path.join(self.pasta.name, 'nao-existe.json'))
        try:
            nucleo.buscar_topico = lambda t, r: ([{'id': 'x', 'titulo': 'Manchete', 'fonte': 'g1'}], 0)
            self.assertEqual(nucleo.atualizar_sem_janela('destaques', cfg, self.e), 1)
            self.assertEqual(self.e.ler_topico('destaques')[0][0]['titulo'], 'Manchete')
            nucleo.buscar_topico = lambda t, r: ([], 3)      # sem rede: o cache antigo fica
            self.assertEqual(nucleo.atualizar_sem_janela('destaques', cfg, self.e), 0)
            self.assertEqual(len(self.e.ler_topico('destaques')[0]), 1)
        finally:
            nucleo.buscar_topico = antes


if __name__ == '__main__':
    unittest.main()
