"""Núcleo do NONews, sem interface: baixar, ler feeds, extrair o texto das matérias e guardar o estado.
Fica separado da janela para poder ser testado sozinho (e para a janela só cuidar de desenhar)."""
import collections
import datetime
import email.utils
import gzip
import hashlib
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from html.parser import HTMLParser

CONFIG = os.path.expanduser('~/.config/nonews/config.json')
ESTADO = os.path.expanduser('~/.local/state/nonews')
CACHE = os.path.expanduser('~/.cache/nonews')
AGENTE = 'Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0'   # alguns sites recusam o do Python
TEMPO_REDE = 12              # segundos
LIMITE_PAGINA = 5_000_000    # bytes: matéria maior que isso é outra coisa
MAX_ITENS_TOPICO = 120
MAX_LIDOS = 5000

# região: (nome, setlang e cc do Bing, hl, gl e ceid do Google)
REGIOES = {
    'br': ('Brasil (português)', 'pt-br', 'BR', 'pt-BR', 'BR', 'BR:pt-419'),
    'pt': ('Portugal (português)', 'pt-pt', 'PT', 'pt-PT', 'PT', 'PT:pt-150'),
    'us': ('Estados Unidos (inglês)', 'en-us', 'US', 'en-US', 'US', 'US:en'),
}

TOPICOS_PADRAO = [
    {'id': 'destaques', 'nome': 'Destaques', 'icone': 'starred-symbolic', 'termos': [],
     'feeds': ['https://g1.globo.com/rss/g1/', 'https://www.cnnbrasil.com.br/feed/', 'https://rss.uol.com.br/feed/noticias.xml']},
    {'id': 'tecnologia', 'nome': 'Tecnologia', 'icone': 'computer-symbolic', 'termos': ['tecnologia'],
     'feeds': ['https://canaltech.com.br/rss/']},
    {'id': 'ia', 'nome': 'Inteligência artificial', 'icone': 'dialog-information-symbolic',
     'termos': ['inteligência artificial'], 'feeds': []},
    {'id': 'linux', 'nome': 'Linux', 'icone': 'utilities-terminal-symbolic', 'termos': ['linux', 'ubuntu'], 'feeds': []},
    {'id': 'games', 'nome': 'Games', 'icone': 'applications-games-symbolic', 'termos': ['games', 'minecraft'], 'feeds': []},
    {'id': 'fii', 'nome': 'Fundos imobiliários', 'icone': 'go-home-symbolic', 'termos': ['fundos imobiliários'],
     'feeds': ['https://www.infomoney.com.br/feed/']},
    {'id': 'ciencia', 'nome': 'Ciência', 'icone': 'applications-science-symbolic', 'termos': ['ciência'], 'feeds': []},
]

CONFIG_PADRAO = {
    'tema': 'sistema', 'destaque': 'ceu', 'regiao': 'br', 'intervalo': 30, 'imagens': True,
    'leitura': 'padrao', 'fonte_leitura': 'serifa', 'tamanho': 17, 'largura': 'media',
    'topicos': TOPICOS_PADRAO, 'bloqueados': [], 'janela': [1180, 760], 'lateral': True, 'ultimo': 'tudo',
    'visual': 'cartoes', 'alertas': [],
}


# region Arquivos

def ler_json(caminho, padrao):
    try:
        with open(caminho) as f:
            return json.load(f)
    except (OSError, ValueError):
        return padrao


def gravar_json(caminho, dados):
    """Grava num .tmp e troca: se o app cair no meio, o arquivo antigo continua inteiro."""
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho + '.tmp', 'w') as f:
        json.dump(dados, f, ensure_ascii=False)
    os.replace(caminho + '.tmp', caminho)


def ler_config(arquivo=None):
    config = json.loads(json.dumps(CONFIG_PADRAO))   # cópia funda: os tópicos padrão não podem ser alterados
    salvo = ler_json(arquivo or CONFIG, {})
    if isinstance(salvo, dict):
        config.update(salvo)
    config['topicos'] = [t for t in config['topicos'] if isinstance(t, dict) and t.get('id') and t.get('nome')]
    for t in config['topicos']:
        t.setdefault('icone', 'view-list-bullet-symbolic')
        t['termos'] = [x for x in t.get('termos', []) if isinstance(x, str) and x.strip()]
        t['feeds'] = [x for x in t.get('feeds', []) if isinstance(x, str) and x.strip()]
    if config['regiao'] not in REGIOES:
        config['regiao'] = 'br'
    return config


def salvar_config(config, arquivo=None):
    arquivo = arquivo or CONFIG
    os.makedirs(os.path.dirname(arquivo), exist_ok=True)
    with open(arquivo + '.tmp', 'w') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    os.replace(arquivo + '.tmp', arquivo)


def novo_id(nome, existentes):
    base = re.sub(r'[^a-z0-9]+', '-', nome.lower().encode('ascii', 'ignore').decode()).strip('-') or 'topico'
    chave, n = base, 2
    while chave in existentes:
        chave, n = f'{base}-{n}', n + 1
    return chave

# endregion


# region Rede

def baixar(url, limite=LIMITE_PAGINA):
    """(bytes, url final, charset) — com gzip e um teto de tamanho."""
    pedido = urllib.request.Request(url, headers={
        'User-Agent': AGENTE, 'Accept-Encoding': 'gzip, deflate',
        'Accept-Language': 'pt-BR,pt;q=0.9,en;q=0.6', 'Accept': '*/*'})
    with urllib.request.urlopen(pedido, timeout=TEMPO_REDE) as r:
        dados = r.read(limite + 1)
        if len(dados) > limite:
            raise ValueError('arquivo grande demais')
        codificacao = (r.headers.get('Content-Encoding') or '').lower()
        if 'gzip' in codificacao:
            dados = gzip.decompress(dados)
        elif 'deflate' in codificacao:
            try:
                dados = zlib.decompress(dados)
            except zlib.error:
                dados = zlib.decompress(dados, -zlib.MAX_WBITS)
        return dados, r.geturl(), r.headers.get_content_charset()


def decodificar(dados, charset=None):
    if not charset:
        achou = re.search(rb'<meta[^>]+charset=["\']?([\w-]+)', dados[:4000], re.I)
        charset = achou.group(1).decode() if achou else 'utf-8'
    try:
        return dados.decode(charset, errors='replace')
    except LookupError:
        return dados.decode('utf-8', errors='replace')


def url_bing(termo, regiao):
    _, lang, cc, *_ = REGIOES[regiao]
    return (f'https://www.bing.com/news/search?q={urllib.parse.quote_plus(termo)}&format=rss'
            f'&setlang={lang}&cc={cc}&qft=sortbydate%3d%221%22')


def url_google(termo, regiao):
    *_, hl, gl, ceid = REGIOES[regiao]
    return f'https://news.google.com/rss/search?q={urllib.parse.quote_plus(termo)}&hl={hl}&gl={gl}&ceid={ceid}'

# endregion


# region Feeds

def local(tag):
    return tag.rsplit('}', 1)[-1].lower() if isinstance(tag, str) else ''


def sem_tags(texto):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', texto or ''))).strip()


def quando_de(texto):
    """Data de RSS (RFC 822) ou Atom (ISO 8601) em segundos; None se não entender."""
    texto = (texto or '').strip()
    if not texto:
        return None
    try:
        return email.utils.parsedate_to_datetime(texto).timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return datetime.datetime.fromisoformat(texto.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def link_real(link):
    """O Bing passa o link por um redirecionamento; o endereço de verdade vem no parâmetro url."""
    if 'bing.com/news/apiclick' in link:
        alvo = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get('url')
        if alvo:
            return alvo[0]
    return link


def id_de(link):
    partes = urllib.parse.urlsplit(link)
    consulta = '&'.join(p for p in partes.query.split('&') if p and not p.startswith(('utm_', 'fbclid', 'gclid')))
    return hashlib.sha1(f'{partes.netloc}{partes.path}?{consulta}'.encode()).hexdigest()[:16]


def nome_da_fonte(titulo_canal, link):
    """'g1 > Todas as notícias' vira 'g1'; sem título, o domínio sem www."""
    nome = re.split(r'\s+[>|–—-]\s+|:\s', titulo_canal or '', maxsplit=1)[0].strip()
    if nome and len(nome) <= 40:
        return nome
    return urllib.parse.urlsplit(link).netloc.removeprefix('www.')


def ler_feed(dados, topico='', agora=None):
    """Itens de um RSS 2.0, Atom ou do RSS de busca do Bing/Google, num formato só."""
    agora = agora or time.time()
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError:
        return []
    canal = next((e for e in raiz.iter() if local(e.tag) in ('channel', 'feed')), raiz)
    titulo_canal = next((sem_tags(e.text) for e in canal if local(e.tag) == 'title'), '')
    itens = []
    for el in raiz.iter():
        if local(el.tag) not in ('item', 'entry'):
            continue
        c = {'titulo': '', 'link': '', 'resumo': '', 'data': None, 'fonte': '', 'imagem': ''}
        for f in el:
            n, texto = local(f.tag), f.text or ''
            if n == 'title':
                c['titulo'] = sem_tags(texto)
            elif n == 'link':
                href = f.get('href')
                if href and f.get('rel', 'alternate') == 'alternate':
                    c['link'] = href
                elif texto.strip():
                    c['link'] = texto.strip()
            elif n in ('description', 'summary') and not c['resumo']:
                c['resumo'] = texto
            elif n in ('encoded', 'content') and not c['imagem']:
                achou = re.search(r'<img[^>]+src=["\']([^"\']+)', texto)
                c['imagem'] = achou.group(1) if achou else ''
                c['resumo'] = c['resumo'] or texto
            elif n in ('pubdate', 'published', 'updated', 'date') and c['data'] is None:
                c['data'] = quando_de(texto)
            elif n == 'source':
                c['fonte'] = sem_tags(texto)
            elif n == 'image' and texto.strip().startswith('http'):   # News:Image do Bing
                c['imagem'] = texto.strip() + '&w=200&h=150&c=7'
            elif n in ('content', 'thumbnail') and f.get('url') and (f.get('medium') == 'image'
                                                                     or 'image' in (f.get('type') or 'image')):
                c['imagem'] = c['imagem'] or f.get('url')
            elif n == 'enclosure' and (f.get('type') or '').startswith('image') and f.get('url'):
                c['imagem'] = c['imagem'] or f.get('url')
        if not c['titulo'] or not c['link'] or re.match(r'assista (aos|ao|à)\b', c['titulo'], re.I):
            continue   # sem link ou chamada de vídeo ("Assista aos telejornais..."), não é matéria
        link = link_real(c['link'])
        if not c['imagem']:
            achou = re.search(r'<img[^>]+src=["\']([^"\']+)', c['resumo'])
            c['imagem'] = achou.group(1) if achou else ''
        titulo, fonte = c['titulo'], c['fonte']
        if 'news.google.com' in link and ' - ' in titulo:   # o Google põe a fonte no fim do título
            titulo, fonte = titulo.rsplit(' - ', 1)
        itens.append({'id': id_de(link), 'titulo': titulo, 'link': link,
                      'fonte': re.sub(r' (on|via) MSN$', '', fonte) or nome_da_fonte(titulo_canal, link),
                      'resumo': sem_tags(c['resumo'])[:320], 'data': c['data'] or agora,
                      'imagem': html.unescape(c['imagem']) if c['imagem'].startswith('http') else '',
                      'topico': topico, 'externo': 'news.google.com' in link})
    return itens


def chave_titulo(titulo):
    return re.sub(r'\W+', '', titulo.lower())[:70]


def juntar(listas, limite=MAX_ITENS_TOPICO):
    """Junta vários feeds sem repetir a mesma matéria (mesmo link ou mesmo título) e põe a mais nova primeiro."""
    vistos, titulos, saida = set(), set(), []
    for item in sorted((i for lista in listas for i in lista), key=lambda i: -i['data']):
        t = chave_titulo(item['titulo'])
        if item['id'] in vistos or t in titulos:
            continue
        vistos.add(item['id'])
        titulos.add(t)
        saida.append(item)
    return saida[:limite]


IDIOMAS = {   # palavras curtas que só aparecem (quase) num idioma
    'pt': set('o os as do da dos das no na nos nas um uma com para pelo pela não são é em que'.split()),
    'en': set('the and of to with for is are on from after over how what why'.split()),
    'es': set('el los las del con una por para es en y que al según'.split()),
    'fr': set('le les des du et une sur pour avec est dans au aux'.split()),
    'de': set('der die das und mit für ein eine ist auf im zu von'.split()),
    'it': set('il gli della delle del una per con che è nel'.split()),
}


def no_idioma(titulo, regiao):
    """A busca do Bing mistura idiomas; fica só com as manchetes do idioma da região (e nunca CJK/cirílico)."""
    if re.search(r'[\u0400-\u04ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]', titulo):
        return False
    alvo = 'en' if regiao == 'us' else 'pt'
    palavras = re.findall(r'\w+', titulo.lower())
    pontos = {i: sum(p in v for p in palavras) for i, v in IDIOMAS.items()}
    outro = max(v for i, v in pontos.items() if i != alvo)
    return pontos[alvo] >= outro or outro < 2


def buscar_topico(topico, regiao, baixador=baixar):
    """(itens, erros) de um tópico: cada palavra-chave no Bing (Google se o Bing não trouxer nada) e cada feed."""
    listas, erros = [], 0
    fontes = [('busca', t) for t in topico.get('termos', [])] + [('feed', f) for f in topico.get('feeds', [])]
    for tipo, valor in fontes:
        tentativas = [url_bing(valor, regiao), url_google(valor, regiao)] if tipo == 'busca' else [valor]
        for url in tentativas:
            try:
                dados, _, _ = baixador(url)
                itens = ler_feed(dados, topico['id'])
                if tipo == 'busca':
                    itens = [i for i in itens if no_idioma(i['titulo'], regiao)]
            except Exception:   # rede, HTTP, XML quebrado: o tópico segue com o que deu
                itens = None
            if itens:
                listas.append(itens)
                break
        else:
            erros += 1
    return juntar(listas), erros

# endregion


# region Extração (modo leitura)

VAZIOS = {'br', 'img', 'hr', 'meta', 'link', 'input', 'source', 'wbr', 'area', 'base', 'col', 'embed', 'param',
          'track'}
PULAR = {'script', 'style', 'noscript', 'svg', 'iframe', 'form', 'button', 'nav', 'footer', 'aside', 'template',
         'select', 'textarea', 'header', 'video', 'audio', 'canvas', 'object'}
RUIM = re.compile(r'\b(?:comment|coment|share|compart|related|relacionad|recomend|footer|rodape|sidebar|promo|newsletter|'
                  r'banner|publicidade|advert|\bads?\b|social|menu|cookie|leia-?tambem|veja-?tambem|saiba-?mais|'
                  r'tags?\b|breadcrumb|paywall|modal|popup)', re.I)
PROMO = re.compile(r'whatsapp|telegram|newsletter|canal (do|no)|siga (o|a|nosso)|nos acompanhe|google (news|discover)|'
                   r'cupo(m|ns)|baixe o app|inscreva-se', re.I)   # chamada de divulgação no meio do texto
LIXO = re.compile(r'^\s*(leia (também|mais)|veja (também|mais)|publicidade|continua (após|depois)|siga (o|a|nosso)|'
                  r'assine|compartilhe|clique aqui|inscreva-se|receba (as|nossas)|baixe o app|📲|📱|🔔)', re.I)


class No:
    __slots__ = ('tag', 'attrs', 'filhos', 'pai')

    def __init__(self, tag, attrs, pai):
        self.tag, self.attrs, self.filhos, self.pai = tag, attrs, [], pai


class Arvore(HTMLParser):
    """Árvore leve do HTML, já sem script, menu, rodapé e afins; guarda as metas e o JSON-LD no caminho."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.raiz = self.atual = No('raiz', {}, None)
        self.pulando, self.meta, self.titulo, self.jsonld, self.ps = 0, {}, '', [], []
        self._script, self._no_titulo = None, False

    def handle_starttag(self, tag, attrs):
        a = {k: v or '' for k, v in attrs}
        if tag == 'meta':
            chave = (a.get('property') or a.get('name') or a.get('itemprop') or '').lower()
            if chave and a.get('content'):
                self.meta.setdefault(chave, a['content'])
            return
        if tag == 'title':
            self._no_titulo = True
        if tag == 'script':
            self._script = [] if a.get('type', '').lower() == 'application/ld+json' else None
            self.pulando += 1
            return
        if self.pulando or tag in PULAR:
            if tag not in VAZIOS:
                self.pulando += 1
            return
        no = No(tag, a, self.atual)
        self.atual.filhos.append(no)
        if tag == 'p':
            self.ps.append(no)
        if tag not in VAZIOS:
            self.atual = no

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VAZIOS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == 'title':
            self._no_titulo = False
        if tag == 'script':
            if self._script is not None:
                self.jsonld.append(''.join(self._script))
                self._script = None
            self.pulando = max(0, self.pulando - 1)
            return
        if self.pulando:
            if tag not in VAZIOS:
                self.pulando -= 1
            return
        no = self.atual   # sobe até a tag que fechou: aguenta HTML mal fechado
        while no is not self.raiz and no.tag != tag:
            no = no.pai
        if no is not self.raiz:
            self.atual = no.pai

    def handle_data(self, dados):
        if self._script is not None:
            self._script.append(dados)
        elif self._no_titulo:
            self.titulo += dados
        elif not self.pulando and dados:
            self.atual.filhos.append(dados)


def texto_de(no):
    partes, pilha = [], [no]
    while pilha:
        x = pilha.pop()
        if isinstance(x, str):
            partes.append(x)
        else:
            pilha.extend(reversed(x.filhos))
    return re.sub(r'\s+', ' ', ''.join(partes)).strip()


def ruim(no):
    return bool(RUIM.search(f'{no.attrs.get("class", "")} {no.attrs.get("id", "")} {no.attrs.get("role", "")}'))


def profundidade(no):
    n = 0
    while no.pai is not None:
        no, n = no.pai, n + 1
    return n


def container(arvore):
    """O elemento com o texto da matéria: soma o texto dos parágrafos em cada antepassado (até 6 níveis)
    e fica com o mais fundo que ainda tem 80% do maior total — o miolo, sem o 'leia também' em volta."""
    totais = {}
    for p in arvore.ps:
        no, ruins, nivel = p, False, 0   # só os vizinhos: classe do <html> ou do <body> não diz nada
        while no is not None and not ruins and nivel < 5 and no.tag not in ('article', 'main', 'body', 'html'):
            ruins, no, nivel = ruim(no), no.pai, nivel + 1
        if ruins:
            continue
        tamanho = len(texto_de(p))
        if tamanho < 40:
            continue
        no, nivel = p.pai, 0
        while no is not None and no.tag not in ('raiz', 'html', 'body') and nivel < 6:
            atual = totais.get(id(no), (no, 0))
            totais[id(no)] = (no, atual[1] + tamanho)
            no, nivel = no.pai, nivel + 1
    if not totais:
        return None
    maior = max(t for _, t in totais.values())
    return max((no for no, t in totais.values() if t >= maior * 0.8), key=profundidade)


def fonte_imagem(no, base):
    a = no.attrs
    for chave in ('data-srcset', 'srcset'):
        if a.get(chave):
            opcoes = []
            for parte in a[chave].split(','):
                pedacos = parte.strip().split()
                if pedacos:
                    largura = int(re.sub(r'\D', '', pedacos[1]) or 0) if len(pedacos) > 1 and pedacos[1].endswith('w') else 0
                    opcoes.append((largura, pedacos[0]))
            boas = [o for o in opcoes if o[0] <= 1280] or opcoes
            if boas:
                return urllib.parse.urljoin(base, max(boas)[1])
    for chave in ('data-src', 'data-lazy-src', 'data-original', 'src'):
        v = a.get(chave, '')
        if v and not v.startswith('data:'):
            largura = re.sub(r'\D', '', a.get('width', '')) or '999'
            if int(largura) < 80 or v.lower().endswith('.svg') or 'pixel' in v.lower():
                return None
            return urllib.parse.urljoin(base, v)
    return None


def markup(no, base):
    """Texto do parágrafo em Pango markup: negrito, itálico e links; o resto vira texto."""
    partes = []

    def vai(x, em_link=False):
        for f in x.filhos:
            if isinstance(f, str):
                partes.append(html.escape(f, quote=False))
            elif f.tag == 'br':
                partes.append('\x00')
            elif f.tag == 'a' and not em_link and f.attrs.get('href', '').startswith(('http', '/')):
                href = html.escape(urllib.parse.urljoin(base, f.attrs['href']), quote=True)
                partes.append(f'<a href="{href}">')
                vai(f, True)
                partes.append('</a>')
            elif f.tag in ('strong', 'b'):
                partes.append('<b>')
                vai(f, em_link)
                partes.append('</b>')
            elif f.tag in ('em', 'i'):
                partes.append('<i>')
                vai(f, em_link)
                partes.append('</i>')
            elif f.tag != 'img':
                vai(f, em_link)
    vai(no)
    texto = re.sub(r'\s+', ' ', ''.join(partes)).replace('\x00', '\n')
    return re.sub(r' *\n *', '\n', texto).strip()


def densidade_links(no):
    total = len(texto_de(no)) or 1
    links = 0
    pilha = [no]
    while pilha:
        x = pilha.pop()
        if isinstance(x, No):
            if x.tag == 'a':
                links += len(texto_de(x))
            else:
                pilha.extend(x.filhos)
    return links / total


def blocos_de(raiz, base):
    """[(tipo, ...)] na ordem da página: ('p', markup), ('h', texto), ('citacao', texto), ('item', markup),
    ('img', url, legenda), ('pre', texto)."""
    saida = []

    def visita(x):
        for f in x.filhos:
            if isinstance(f, str):
                t = f.strip()
                if len(t) > 80 and not LIXO.match(t) and not (len(t) < 220 and PROMO.search(t)):   # texto solto (sites com <br>)
                    saida.append(('p', html.escape(re.sub(r'\s+', ' ', t), quote=False)))
                continue
            if ruim(f) and f.tag != 'p':
                continue
            tag = f.tag
            if tag == 'p':
                m = markup(f, base)
                t = texto_de(f)
                if m and not LIXO.match(t) and not (len(t) < 220 and PROMO.search(t)):
                    saida.append(('p', m))
                for img in (g for g in f.filhos if isinstance(g, No) and g.tag == 'img'):
                    src = fonte_imagem(img, base)
                    if src:
                        saida.append(('img', src, img.attrs.get('alt', '')))
            elif tag in ('h1', 'h2', 'h3', 'h4', 'h5'):
                t = texto_de(f)
                if t and not LIXO.match(t):
                    saida.append(('h', t))
            elif tag == 'blockquote':
                t = texto_de(f)
                if t:
                    saida.append(('citacao', t))
            elif tag in ('ul', 'ol'):
                if densidade_links(f) > 0.6:   # lista de links: "leia também", tags, menu
                    continue
                for li in (g for g in f.filhos if isinstance(g, No) and g.tag == 'li'):
                    m = markup(li, base)
                    if m:
                        saida.append(('item', m))
            elif tag == 'figure':
                img = next((n for n in iterar(f) if n.tag == 'img'), None)
                legenda = next((texto_de(n) for n in iterar(f) if n.tag == 'figcaption'), '')
                src = fonte_imagem(img, base) if img else None
                if src:
                    saida.append(('img', src, legenda))
            elif tag == 'img':
                src = fonte_imagem(f, base)
                if src:
                    saida.append(('img', src, f.attrs.get('alt', '')))
            elif tag == 'pre':
                saida.append(('pre', ''.join(s if isinstance(s, str) else texto_de(s) for s in f.filhos)))
            elif tag == 'picture':
                img = next((n for n in iterar(f) if n.tag == 'img'), None)
                src = fonte_imagem(img, base) if img else None
                if src:
                    saida.append(('img', src, ''))
            elif tag != 'table':
                visita(f)
    visita(raiz)
    return saida


def iterar(no):
    pilha = [no]
    while pilha:
        x = pilha.pop()
        if isinstance(x, No):
            yield x
            pilha.extend(reversed(x.filhos))


def do_jsonld(textos):
    """O objeto de matéria (NewsArticle e afins) do JSON-LD da página, se tiver."""
    for texto in textos:
        try:
            dados = json.loads(texto.strip())
        except ValueError:
            continue
        pilha = [dados]
        while pilha:
            x = pilha.pop()
            if isinstance(x, list):
                pilha.extend(x)
            elif isinstance(x, dict):
                tipo = x.get('@type')
                tipos = tipo if isinstance(tipo, list) else [tipo]
                if any(isinstance(t, str) and t.endswith('Article') for t in tipos):
                    return x
                pilha.extend(v for v in x.values() if isinstance(v, (list, dict)))
    return {}


def nome_de(valor):
    if isinstance(valor, list):
        return ', '.join(filter(None, (nome_de(v) for v in valor[:3])))
    if isinstance(valor, dict):
        return valor.get('name') or ''
    return valor if isinstance(valor, str) else ''


def extrair(pagina, url):
    """Do HTML da matéria para o que o leitor mostra: título, imagem, data, autor, site e blocos de texto."""
    arvore = Arvore()
    try:
        arvore.feed(pagina)
        arvore.close()
    except Exception:   # o HTMLParser é tolerante, mas não custa
        pass
    m, ld = arvore.meta, do_jsonld(arvore.jsonld)
    titulo = html.unescape(m.get('og:title') or m.get('twitter:title') or ld.get('headline') or arvore.titulo).strip()
    imagem = m.get('og:image') or m.get('twitter:image') or nome_de(ld.get('image')) or ''
    if isinstance(ld.get('image'), dict):
        imagem = imagem or ld['image'].get('url', '')
    data = quando_de(m.get('article:published_time') or ld.get('datePublished') or m.get('date') or '')
    autor = html.unescape(nome_de(ld.get('author')) or m.get('author') or m.get('article:author') or '')
    if autor.startswith('http'):
        autor = ''
    site = html.unescape(m.get('og:site_name') or nome_da_fonte('', url))
    miolo = container(arvore)
    blocos = blocos_de(miolo, url) if miolo else []
    texto_total = sum(len(re.sub(r'<[^>]+>', '', b[1])) for b in blocos if b[0] in ('p', 'item'))
    corpo = ld.get('articleBody')
    if isinstance(corpo, str) and len(corpo) > texto_total * 1.3 and len(corpo) > 400:
        # o JSON-LD tem o texto inteiro e a página não deu: usa ele (perde links e imagens, mas lê)
        paragrafos = [p.strip() for p in re.split(r'\n+', html.unescape(corpo)) if p.strip()]
        if len(paragrafos) < 3:   # veio tudo junto: separa a cada três frases
            frases = re.split(r'(?<=[.!?])\s+', ' '.join(paragrafos))
            paragrafos = [' '.join(frases[i:i + 3]) for i in range(0, len(frases), 3)]
        blocos = [('p', html.escape(p, quote=False)) for p in paragrafos if not LIXO.match(p)]
        texto_total = sum(len(p) for p in paragrafos)
    if blocos and blocos[0][0] == 'h' and chave_titulo(blocos[0][1]) == chave_titulo(titulo):
        blocos = blocos[1:]
    imagem = urllib.parse.urljoin(url, html.unescape(imagem)) if imagem else ''
    if blocos and blocos[0][0] == 'img' and blocos[0][1] == imagem:
        blocos = blocos[1:]
    palavras = sum(len(re.sub(r'<[^>]+>', '', b[1]).split()) for b in blocos if b[0] in ('p', 'item', 'citacao', 'h'))
    return {'titulo': titulo, 'imagem': imagem, 'data': data, 'autor': autor, 'site': site, 'url': url,
            'blocos': blocos, 'parcial': texto_total < 600, 'minutos': max(1, round(palavras / 200))}


def ler_msn(url, baixador):
    """O MSN monta a matéria em JavaScript, mas tem uma API de conteúdo com o HTML pronto."""
    achou = re.search(r'msn\.com/([a-z]{2}-[a-z]{2})/.*/ar-([A-Za-z0-9]+)', url)
    if not achou:
        return None
    dados, _, _ = baixador(f'https://assets.msn.com/content/view/v2/Detail/{achou.group(1)}/{achou.group(2)}')
    j = json.loads(dados)
    corpo = re.sub(r'<img[^>]*data-document-id="cms/api/amp/image/(\w+)"[^>]*>',
                   r'<img src="https://img-s-msn-com.akamaized.net/tenant/amp/entityid/\1.img?w=1000">', j.get('body') or '')
    fonte = (j.get('provider') or {}).get('name') or 'MSN'
    autores = ', '.join(a.get('name', '') for a in j.get('authors') or [] if isinstance(a, dict))
    imagens = j.get('imageResources') or []
    capa = imagens[0].get('url', '') if imagens and isinstance(imagens[0], dict) else ''
    pagina = (f'<html><head><meta property="og:title" content="{html.escape(j.get("title") or "")}">'
              f'<meta property="og:site_name" content="{html.escape(fonte)}">'
              f'<meta name="author" content="{html.escape(autores)}">'
              f'<meta property="og:image" content="{html.escape(capa)}">'
              f'<meta property="article:published_time" content="{j.get("publishedDateTime") or ""}">'
              f'</head><body><article>{corpo}</article></body></html>')
    artigo = extrair(pagina, url)
    if j.get('sourceHref'):
        artigo['original'] = j['sourceHref']
    return artigo


def ler_materia(url, baixador=baixar):
    if 'msn.com/' in url:
        try:
            artigo = ler_msn(url, baixador)
            if artigo and artigo['blocos']:
                return artigo
        except Exception:   # a API mudou ou recusou: tenta a página normal
            pass
    dados, final, charset = baixador(url)
    return extrair(decodificar(dados, charset), final)

# endregion


# region Estado

class Estado:
    """Lidos e salvos, em ~/.local/state/nonews; o cache de cada tópico em ~/.cache/nonews."""

    def __init__(self, pasta=None, cache=None):
        self.pasta, self.cache = pasta or ESTADO, cache or CACHE
        lidos = ler_json(os.path.join(self.pasta, 'lidos.json'), [])
        self.lidos = dict.fromkeys(lidos if isinstance(lidos, list) else [])   # dict: guarda a ordem para cortar os velhos
        salvos = ler_json(os.path.join(self.pasta, 'salvos.json'), [])
        self.salvos = [s for s in salvos if isinstance(s, dict) and s.get('id')] if isinstance(salvos, list) else []
        self.mudou_lidos = False
        self.ler_extras()

    def lido(self, chave):
        return chave in self.lidos

    def marcar(self, chaves, lido=True):
        for chave in chaves:
            if lido:
                self.lidos[chave] = None
            else:
                self.lidos.pop(chave, None)
        while len(self.lidos) > MAX_LIDOS:
            del self.lidos[next(iter(self.lidos))]
        self.mudou_lidos = True

    def salvar_lidos(self):
        if self.mudou_lidos:
            gravar_json(os.path.join(self.pasta, 'lidos.json'), list(self.lidos))
            self.mudou_lidos = False

    def salvo(self, chave):
        return any(s['id'] == chave for s in self.salvos)

    def alternar_salvo(self, item, artigo=None):
        """Salva (com o texto extraído, para ler sem internet) ou tira dos salvos. Devolve se ficou salvo."""
        if self.salvo(item['id']):
            self.salvos = [s for s in self.salvos if s['id'] != item['id']]
            ficou = False
        else:
            self.salvos.insert(0, {**item, 'salvo_em': time.time(), 'artigo': artigo})
            ficou = True
        gravar_json(os.path.join(self.pasta, 'salvos.json'), self.salvos)
        return ficou

    def guardar_artigo(self, chave, artigo):
        for s in self.salvos:
            if s['id'] == chave and not s.get('artigo'):
                s['artigo'] = artigo
                gravar_json(os.path.join(self.pasta, 'salvos.json'), self.salvos)

    def artigo_salvo(self, chave):
        return next((s.get('artigo') for s in self.salvos if s['id'] == chave), None)

    def arquivo_topico(self, chave):
        return os.path.join(self.cache, 'topicos', f'{chave}.json')

    def ler_topico(self, chave):
        dados = ler_json(self.arquivo_topico(chave), {})
        return (dados.get('itens', []), dados.get('quando', 0)) if isinstance(dados, dict) else ([], 0)

    def gravar_topico(self, chave, itens):
        gravar_json(self.arquivo_topico(chave), {'quando': time.time(), 'itens': itens})

    def limpar_cache(self, topicos_validos, limite_imagens=40 * 1024 * 1024):
        """Apaga o cache de tópicos que não existem mais e as imagens mais velhas passando de 40 MiB."""
        pasta = os.path.join(self.cache, 'topicos')
        if os.path.isdir(pasta):
            for nome in os.listdir(pasta):
                if nome.endswith('.json') and nome[:-5] not in topicos_validos:
                    os.remove(os.path.join(pasta, nome))
        pasta = os.path.join(self.cache, 'imagens')
        if os.path.isdir(pasta):
            arquivos = sorted((e for e in os.scandir(pasta) if e.is_file()), key=lambda e: e.stat().st_atime)
            total = sum(e.stat().st_size for e in arquivos)
            for e in arquivos:
                if total <= limite_imagens:
                    break
                total -= e.stat().st_size
                os.remove(e.path)

    # ----- semana, histórico e posição de leitura
    def ler_extras(self):
        semana = ler_json(os.path.join(self.pasta, 'semana.json'), {})
        self.semana = semana if isinstance(semana, dict) else {}
        historico = ler_json(os.path.join(self.pasta, 'historico.json'), [])
        self.historico = [h for h in historico if isinstance(h, dict) and h.get('id')] if isinstance(historico, list) else []
        posicoes = ler_json(os.path.join(self.pasta, 'posicoes.json'), {})
        self.posicoes = posicoes if isinstance(posicoes, dict) else {}
        self.mudou_semana = self.mudou_posicoes = False

    def guardar_semana(self, itens, agora=None):
        """Arquivo das notícias dos últimos 7 dias: é dele que sai a aba Impacto da semana."""
        agora = agora or time.time()
        for i in itens:
            if agora - i['data'] < SEMANA and i['id'] not in self.semana:
                self.semana[i['id']] = {k: i[k] for k in ('id', 'titulo', 'link', 'fonte', 'resumo', 'data', 'imagem',
                                                          'topico', 'externo') if k in i}
                self.mudou_semana = True
        velhos = [k for k, v in self.semana.items() if agora - v.get('data', 0) > SEMANA]
        for k in velhos:
            del self.semana[k]
        self.mudou_semana |= bool(velhos)
        if len(self.semana) > MAX_SEMANA:   # fica com as mais novas
            for k, _ in sorted(self.semana.items(), key=lambda kv: kv[1]['data'])[:len(self.semana) - MAX_SEMANA]:
                del self.semana[k]

    def abriu(self, item):
        self.historico = [h for h in self.historico if h['id'] != item['id']]
        self.historico.insert(0, {**{k: v for k, v in item.items() if k not in ('cobertura', 'fontes')},
                                  'aberta': time.time()})
        del self.historico[MAX_HISTORICO:]
        gravar_json(os.path.join(self.pasta, 'historico.json'), self.historico)

    def limpar_historico(self):
        self.historico = []
        gravar_json(os.path.join(self.pasta, 'historico.json'), [])

    def posicao(self, chave):
        return self.posicoes.get(chave, 0)

    def guardar_posicao(self, chave, fracao):
        fracao = round(fracao, 3)
        if fracao >= 0.97:   # leu até o fim: a próxima abertura começa do topo
            fracao = 0
        if self.posicoes.get(chave, 0) != fracao:
            self.posicoes.pop(chave, None)
            if fracao:
                self.posicoes[chave] = fracao
            while len(self.posicoes) > MAX_POSICOES:
                del self.posicoes[next(iter(self.posicoes))]
            self.mudou_posicoes = True

    def salvar_extras(self):
        if self.mudou_semana:
            gravar_json(os.path.join(self.pasta, 'semana.json'), self.semana)
            self.mudou_semana = False
        if self.mudou_posicoes:
            gravar_json(os.path.join(self.pasta, 'posicoes.json'), self.posicoes)
            self.mudou_posicoes = False

# endregion


# region Impacto da semana e relacionadas

SEMANA = 7 * 86400
MAX_SEMANA = 4000
MAX_HISTORICO = 300
MAX_POSICOES = 200
VAZIAS = set('''
a o as os um uma uns umas de do da dos das no na nos nas em por para pra com sem sob sobre entre ate até e ou
que se mais menos muito muita muitos muitas ja já nao não sim seu sua seus suas ele ela eles elas isso esse essa
este esta aquele aquela como quando onde qual quais quem ao aos à às pelo pela pelos pelas foi são sao ser está
esta estão tem têm ter há ha vai vão diz dizem após apos antes depois novo nova novos novas veja video vídeo
the of and to in for on with from at by is are was be as an it its this that new says
2024 2025 2026 2027 hoje ontem agora ano anos dia dias semana mês mes brasil
'''.split())


def palavras(titulo):
    """As palavras que dizem do que a manchete trata: sem acento, sem as vazias, raiz das 5 primeiras letras."""
    import unicodedata
    t = unicodedata.normalize('NFKD', titulo.lower()).encode('ascii', 'ignore').decode()
    return {p[:5] for p in re.findall(r'[a-z0-9]{3,}', t) if p not in VAZIAS and not p.isdigit()} | \
        {p for p in re.findall(r'\d{2,}', t) if len(p) != 4}   # números (exceto anos) ajudam: "14%", "R$ 240"


def parecidas(a, b):
    comum = len(a & b)
    return comum >= 3 and comum / max(1, min(len(a), len(b))) >= 0.5


def agrupar(itens):
    """Junta as manchetes da mesma história (fontes diferentes falando da mesma coisa).
    Índice invertido por palavra: compara cada manchete só com grupos que dividem alguma palavra."""
    grupos, indice = [], collections.defaultdict(set)
    for item in sorted(itens, key=lambda i: i['data']):
        p = palavras(item['titulo'])
        if len(p) < 3:
            continue
        candidatos = set()
        for w in p:
            candidatos |= indice[w]
        alvo = next((g for g in sorted(candidatos) if parecidas(p, grupos[g]['palavras'])), None)
        if alvo is None:
            grupos.append({'itens': [], 'palavras': set(p), 'fontes': set()})
            alvo = len(grupos) - 1
        g = grupos[alvo]
        g['itens'].append(item)
        g['fontes'].add(item['fonte'].lower())
        for w in p:
            indice[w].add(alvo)
    return grupos


def impactantes(itens, agora=None, limite=40):
    """As histórias que mais fontes cobriram na semana: cada fonte a mais pesa, e as recentes ganham um pouco."""
    agora = agora or time.time()
    saida = []
    for g in agrupar(itens):
        fontes = len(g['fontes'])
        if fontes < 2:
            continue
        mais_nova = max(i['data'] for i in g['itens'])
        nota = fontes * 3 + len(g['itens']) + 4 * max(0, 1 - (agora - mais_nova) / SEMANA)
        principal = max(g['itens'], key=lambda i: (bool(i.get('imagem')), not i.get('externo'), len(i['resumo'])))
        saida.append((nota, {**principal, 'cobertura': fontes, 'data': mais_nova,
                             'fontes': sorted({i['fonte'] for i in g['itens']})}))
    saida.sort(key=lambda x: -x[0])
    return [i for _, i in saida[:limite]]


def relacionadas(item, itens, limite=6):
    """Outras fontes contando a mesma história."""
    p = palavras(item['titulo'])
    if len(p) < 3:
        return []
    vistas, saida = {item['fonte'].lower()}, []
    for i in sorted(itens, key=lambda i: -i['data']):
        if i['id'] != item['id'] and i['fonte'].lower() not in vistas and parecidas(p, palavras(i['titulo'])):
            vistas.add(i['fonte'].lower())
            saida.append(i)
            if len(saida) >= limite:
                break
    return saida

# endregion


# region Exportar (Markdown e OPML)

def para_markdown(artigo, item):
    """A matéria em Markdown, para guardar ou abrir no WriteSome."""
    def md(texto):
        texto = re.sub(r'<a href="([^"]+)">(.*?)</a>', lambda m: f'[{m.group(2)}]({html.unescape(m.group(1))})', texto)
        texto = re.sub(r'</?b>', '**', texto)
        texto = re.sub(r'</?i>', '*', texto)
        return html.unescape(re.sub(r'<[^>]+>', '', texto))
    linhas = [f'# {artigo.get("titulo") or item["titulo"]}', '']
    meta = [artigo.get('site') or item['fonte']]
    if artigo.get('autor'):
        meta.append(f'por {artigo["autor"]}')
    meta.append(time.strftime('%d/%m/%Y %H:%M', time.localtime(artigo.get('data') or item['data'])))
    linhas += [f'*{" · ".join(meta)}*', '', f'Fonte: <{artigo.get("original") or item["link"]}>', '']
    if artigo.get('imagem'):
        linhas += [f'![]({artigo["imagem"]})', '']
    for b in artigo.get('blocos', []):
        if b[0] == 'p':
            linhas += [md(b[1]), '']
        elif b[0] == 'h':
            linhas += [f'## {b[1]}', '']
        elif b[0] == 'citacao':
            linhas += [f'> {b[1]}', '']
        elif b[0] == 'item':
            linhas.append(f'- {md(b[1])}')
        elif b[0] == 'img':
            linhas += [f'![{b[2]}]({b[1]})', '']
        elif b[0] == 'pre':
            linhas += ['```', b[1], '```', '']
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(linhas)).strip() + '\n'


def nome_arquivo(titulo):
    base = re.sub(r'[^\w\s-]', '', titulo, flags=re.U).strip()
    return re.sub(r'\s+', ' ', base)[:80] or 'materia'


def ler_opml(dados):
    """[(categoria, título, url)] de um OPML (o formato que os leitores de RSS usam para trocar feeds)."""
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError:
        return []
    saida = []

    def visita(no, categoria):
        for f in no:
            if local(f.tag) != 'outline':
                continue
            url = f.get('xmlUrl') or f.get('xmlurl')
            titulo = f.get('title') or f.get('text') or ''
            if url:
                saida.append((categoria, titulo, url))
            else:
                visita(f, titulo or categoria)
    corpo = next((e for e in raiz.iter() if local(e.tag) == 'body'), raiz)
    visita(corpo, '')
    return saida


def gerar_opml(topicos):
    linhas = ['<?xml version="1.0" encoding="UTF-8"?>', '<opml version="2.0">',
              '  <head><title>Tópicos do NONews</title></head>', '  <body>']
    for t in topicos:
        if not t['feeds']:
            continue
        linhas.append(f'    <outline text="{html.escape(t["nome"])}">')
        for f in t['feeds']:
            linhas.append(f'      <outline type="rss" text="{html.escape(f)}" xmlUrl="{html.escape(f)}"/>')
        linhas.append('    </outline>')
    linhas += ['  </body>', '</opml>']
    return '\n'.join(linhas) + '\n'

# endregion


def ha_quanto(t, agora=None):
    s = (agora or time.time()) - t
    if s < 90:
        return 'agora'
    if s < 3600:
        return f'há {int(s // 60)} min'
    if s < 86400:
        return f'há {int(s // 3600)} h'
    if s < 7 * 86400:
        return f'há {int(s // 86400)} d'
    return time.strftime('%d/%m', time.localtime(t))


def grupo_de(t, agora=None):
    """Cabeçalho da lista: Última hora, Hoje, Ontem, Esta semana, Mais antigas."""
    agora = agora or time.time()
    hoje = datetime.date.fromtimestamp(agora)
    dia = datetime.date.fromtimestamp(t)
    if agora - t < 3600:
        return 'Última hora'
    if dia == hoje:
        return 'Hoje'
    if dia == hoje - datetime.timedelta(days=1):
        return 'Ontem'
    if (hoje - dia).days < 7:
        return 'Esta semana'
    return 'Mais antigas'


def atualizar_sem_janela(chave='destaques', config=None, estado=None):
    """Baixa um tópico e grava no cache, sem abrir a janela (a extensão da barra do GNOME usa isso).
    Se a rede falhar, o cache antigo fica como estava. Devolve quantas notícias gravou."""
    cfg = config or ler_config()
    topico = next((t for t in cfg['topicos'] if t['id'] == chave), None)
    if not topico or not (topico['termos'] or topico['feeds']):
        return 0
    itens, _ = buscar_topico(topico, cfg['regiao'])
    if itens:
        (estado or Estado()).gravar_topico(chave, itens)
    return len(itens)


if __name__ == '__main__':
    import sys
    if len(sys.argv) >= 2 and sys.argv[1] == '--atualizar':
        print(atualizar_sem_janela(sys.argv[2] if len(sys.argv) > 2 else 'destaques'))
