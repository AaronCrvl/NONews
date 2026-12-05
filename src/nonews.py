#!/usr/bin/env python3
"""NONews: leitor de notícias leve, com tópicos configuráveis e as matérias abertas dentro do próprio app."""
import collections
import concurrent.futures
import hashlib
import html
import os
import re
import signal
import subprocess
import sys
import time

os.environ.setdefault('GSK_RENDERER', 'cairo')
try:   # glibc: cada thread ganharia uma arena própria e a memória das imagens decodificadas não voltaria (medido: +90 MiB)
    import ctypes
    LIBC = ctypes.CDLL('libc.so.6')
    LIBC.mallopt(-8, 2)   # M_ARENA_MAX
except (OSError, AttributeError):
    LIBC = None   # medido no Sense8: ~1/3 da CPU e ~20 MiB a menos que o GL
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nucleo  # noqa: E402

APP_ID = 'io.github.aaroncrvl.NONews'
GLib.set_prgname(APP_ID)              # WM_CLASS igual ao .desktop: um ícone só na dock
GLib.set_application_name('NONews')
VERSAO = '1.1'
PAGINA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pagina.py')
MEMORIA_IMAGENS = 16 * 1024 * 1024   # orçamento das miniaturas e capas na memória (medido: capas sem teto passavam de 130 MiB)
MAX_ARTIGOS = 20         # matérias já extraídas, para voltar sem baixar de novo
MAX_TUDO = 200
LIMITE_IMAGEM = 4_000_000
MINIATURA = (88, 66)
TEMAS = {'sistema': ('Seguir o sistema', Adw.ColorScheme.DEFAULT), 'claro': ('Claro', Adw.ColorScheme.FORCE_LIGHT),
         'escuro': ('Escuro', Adw.ColorScheme.FORCE_DARK), 'grafite': ('Grafite', Adw.ColorScheme.FORCE_DARK),
         'meia_noite': ('Meia-noite', Adw.ColorScheme.FORCE_DARK), 'papel': ('Papel', Adw.ColorScheme.FORCE_LIGHT)}
TEMAS_CSS = {   # os mesmos do Sense8 e do WriteSome
    'grafite': """
@define-color window_bg_color #232528; @define-color headerbar_bg_color #232528; @define-color view_bg_color #1c1e21;
@define-color popover_bg_color #2c2f33; @define-color dialog_bg_color #2c2f33; @define-color card_bg_color alpha(white, 0.05);
window.background { background-color: #232528; }""",
    'meia_noite': """
@define-color window_bg_color #000000; @define-color headerbar_bg_color #000000; @define-color view_bg_color #0b0b0b;
@define-color popover_bg_color #161616; @define-color dialog_bg_color #161616; @define-color card_bg_color alpha(white, 0.06);
window.background { background-color: #000000; }""",
    'papel': """
@define-color window_bg_color #f5efe4; @define-color headerbar_bg_color #f5efe4; @define-color view_bg_color #fbf7f0;
@define-color popover_bg_color #fbf7f0; @define-color dialog_bg_color #fbf7f0;
@define-color window_fg_color #3a3127; @define-color view_fg_color #3a3127; @define-color headerbar_fg_color #3a3127;
@define-color popover_fg_color #3a3127;
window.background { background-color: #f5efe4; }""",
}
AMOSTRAS_TEMA = {'sistema': 'linear-gradient(135deg, #fafafa 50%, #303030 50%)', 'claro': '#fafafa', 'escuro': '#303030',
                 'grafite': '#232528', 'meia_noite': '#000000', 'papel': '#f5efe4'}
DESTAQUES = {'ceu': ('Céu', '#4c9bd6'), 'pessego': ('Pêssego', '#e38c59'), 'salvia': ('Sálvia', '#4fae8a'),
             'lavanda': ('Lavanda', '#9a7fd1'), 'rosa': ('Rosa', '#d96c9a'), 'ambar': ('Âmbar', '#d4a03a'),
             'menta': ('Menta', '#3fb0a9'), 'ardosia': ('Ardósia', '#7d8ca3')}   # as mesmas do Sense8 e do WriteSome
AUTOSTART = os.path.expanduser(f'~/.config/autostart/{APP_ID}.desktop')
LEITURAS = {'padrao': ('Padrão', None, None), 'sepia': ('Sépia', '#f4ecd8', '#433422'),
            'noite': ('Noite', '#16181d', '#c9ccd3')}   # (nome, fundo, texto); padrão segue o tema do app
FONTES = {'serifa': ('Serifa', '"Noto Serif", "DejaVu Serif", Georgia, serif'),
          'sem': ('Sem serifa', '"Cantarell", "Noto Sans", sans-serif')}
LARGURAS = {'estreita': ('Estreita', 600), 'media': ('Média', 720), 'larga': ('Larga', 880)}
INTERVALOS = [(0, 'Só manual'), (15, 'A cada 15 min'), (30, 'A cada 30 min'), (60, 'A cada hora')]
TUDO, SALVOS, BUSCA, SEMANA, HISTORICO = 'tudo', 'salvos', 'busca', 'semana', 'historico'
CAPA = (360, 150)        # imagem grande da prévia no modo cartões (o tamanho em que ela aparece)
GALERIA = 1600           # largura das imagens na galeria
MAX_ALERTAS = 3          # notificações por atualização
VISUAIS = {'cartoes': 'Cartões com imagem', 'lista': 'Lista compacta'}

CSS = b"""
.cabecalho-lista { font-weight: 700; font-size: 12px; opacity: 0.6; padding: 14px 14px 4px 14px; }
.noticia { padding: 10px 12px; }
.fonte { font-size: 11px; font-weight: 700; color: @accent_color; }
.quando { font-size: 11px; opacity: 0.6; }
.manchete { font-weight: 700; font-size: 14px; }
.resumo { font-size: 12px; opacity: 0.68; }
.lida .manchete, .lida .resumo, .lida .fonte { opacity: 0.45; }
.miniatura { border-radius: 8px; }
.marca-salvo { color: @accent_color; }
.contador { font-size: 11px; font-weight: 700; padding: 0 7px; border-radius: 9px;
            background: alpha(currentColor, 0.1); min-width: 14px; }
.leitor-meta { font-size: 13px; opacity: 0.65; }
.leitor-titulo { font-weight: 800; font-size: 1.75em; }
.leitor-autor { font-size: 13px; font-weight: 600; opacity: 0.75; }
.leitor-h { font-weight: 700; font-size: 1.22em; margin-top: 10px; }
.leitor-citacao { border-left: 3px solid @accent_color; padding-left: 14px; font-style: italic; }
.leitor-legenda { font-size: 0.78em; opacity: 0.6; }
.leitor-pre { font-family: monospace; font-size: 0.85em; background: alpha(currentColor, 0.06);
              padding: 10px; border-radius: 6px; }
.leitor-imagem { border-radius: 10px; }
.aviso-parcial { padding: 14px; }
.leitor-texto button, .leitor-texto .aviso-parcial { font-family: "Cantarell", "Noto Sans", sans-serif; font-size: 14px; }
.capa { border-radius: 10px; margin-bottom: 4px; }
.cobertura { font-size: 11px; font-weight: 700; color: @accent_color; }
.posicao { font-size: 11px; opacity: 0.6; }
.progresso-leitura trough, .progresso-leitura progress { min-height: 3px; border-radius: 0; }
.progresso-leitura trough { background: transparent; }
.relacionadas-titulo { font-weight: 700; font-size: 0.85em; opacity: 0.7; margin-top: 18px; }
.relacionada { padding: 8px 10px; }
.relacionada-fonte { font-size: 0.72em; font-weight: 700; color: @accent_color; }
.relacionada-titulo { font-size: 0.85em; }
.galeria { background: black; }
.galeria-legenda { color: white; background: alpha(black, 0.6); padding: 8px 14px; border-radius: 8px; }
.barra-busca-web { padding: 6px 10px; }
.amostra { min-width: 28px; min-height: 28px; border-radius: 999px; box-shadow: inset 0 0 0 1px alpha(currentColor, 0.3); }
button.escolha { padding: 4px; border-radius: 999px; background: none; box-shadow: none; }
button.escolha:checked .amostra { box-shadow: 0 0 0 2px @popover_bg_color, 0 0 0 4px @accent_color; }
button.escolha label { font-size: 10px; opacity: 0.75; }
.aparencia .titulo-aparencia { font-weight: 700; font-size: 13px; opacity: 0.7; margin-top: 4px; }
"""


# region Imagens

def com_icone(titulo_, tamanho=22):
    """O ícone do app ao lado do título no cabeçalho: cada app com a sua cara."""
    caixa = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
    caixa.append(Gtk.Image(icon_name=APP_ID, pixel_size=tamanho))
    caixa.append(titulo_)
    return caixa


class Imagens:
    """Baixa e reduz as imagens numa thread; guarda no disco (~/.cache/nonews/imagens) e as miniaturas na memória."""

    def __init__(self, pasta):
        self.pasta = pasta
        self.memoria = collections.OrderedDict()
        self.bytes = 0
        self.aparar = 0
        self.pedidos = {}   # chave -> [callbacks] enquanto baixa
        self.executor = concurrent.futures.ThreadPoolExecutor(4, thread_name_prefix='imagem')

    def arquivo(self, url):
        return os.path.join(self.pasta, hashlib.sha1(url.encode()).hexdigest())

    def pedir(self, url, largura, altura, pronto):
        """Chama pronto(textura) na thread da interface; nada, se não deu."""
        chave = (url, largura, altura)
        if chave in self.memoria:
            self.memoria.move_to_end(chave)
            pronto(self.memoria[chave])
            return
        if chave in self.pedidos:
            self.pedidos[chave].append(pronto)
            return
        self.pedidos[chave] = [pronto]
        self.executor.submit(self._carregar, url, largura, altura, chave)

    def _carregar(self, url, largura, altura, chave):
        pixbuf = None
        try:
            caminho = self.arquivo(url)
            if os.path.exists(caminho):
                with open(caminho, 'rb') as f:
                    dados = f.read()
                os.utime(caminho)   # o limpador apaga as menos usadas
            else:
                dados, _, _ = nucleo.baixar(url, LIMITE_IMAGEM)
                os.makedirs(self.pasta, exist_ok=True)
                with open(caminho + '.tmp', 'wb') as f:
                    f.write(dados)
                os.replace(caminho + '.tmp', caminho)
            pixbuf = reduzir(dados, largura, altura)
        except Exception:   # rede, formato desconhecido, imagem quebrada
            pass
        GLib.idle_add(self._entregar, chave, pixbuf)

    def _entregar(self, chave, pixbuf):
        textura = Gdk.Texture.new_for_pixbuf(pixbuf) if pixbuf else None
        if textura and chave[2]:   # só as miniaturas ficam na memória; as do leitor vão embora com a matéria
            self.memoria[chave] = textura
            self.bytes += textura.get_width() * textura.get_height() * 4
            while self.bytes > MEMORIA_IMAGENS and len(self.memoria) > 1:
                _, velha = self.memoria.popitem(last=False)
                self.bytes -= velha.get_width() * velha.get_height() * 4
        for pronto in self.pedidos.pop(chave, []):
            pronto(textura)
        if not self.pedidos and LIBC and not self.aparar:   # leva de imagens acabou: devolve a sobra ao sistema
            self.aparar = GLib.timeout_add(1500, self._aparar)
        return False

    def _aparar(self):
        self.aparar = 0
        LIBC.malloc_trim(0)
        return False


def reduzir(dados, largura, altura):
    """Decodifica já no tamanho de uso: uma foto de 4000 px não vira 64 MB na memória.
    Com altura, corta para preencher (miniatura); sem, só limita a largura."""
    carregador = GdkPixbuf.PixbufLoader()

    def tamanho(c, w, h):
        if altura:
            escala = max(largura / w, altura / h)
        else:
            escala = min(1, largura / w)
        if escala < 1:
            c.set_size(max(1, round(w * escala)), max(1, round(h * escala)))
    carregador.connect('size-prepared', tamanho)
    carregador.write(dados)
    carregador.close()
    pixbuf = carregador.get_pixbuf()
    if pixbuf and altura and (pixbuf.get_width() > largura or pixbuf.get_height() > altura):
        x = max(0, (pixbuf.get_width() - largura) // 2)
        y = max(0, (pixbuf.get_height() - altura) // 2)
        pixbuf = pixbuf.new_subpixbuf(x, y, min(largura, pixbuf.get_width()), min(altura, pixbuf.get_height())).copy()
    return pixbuf

# endregion


# region Lista

class Noticia(GObject.Object):
    """Um item da lista: a notícia (dict do núcleo) ou um cabeçalho ('Hoje', 'Ontem'...)."""

    def __init__(self, dados=None, cabecalho=None):
        super().__init__()
        self.d, self.cabecalho, self.linha = dados, cabecalho, None


class LinhaNoticia(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add_css_class('noticia')
        self.capa = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.COVER, css_classes=['capa'],
                                overflow=Gtk.Overflow.HIDDEN, height_request=150)
        self.append(self.capa)
        self.corpo = Gtk.Box(spacing=12)
        self.append(self.corpo)
        textos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
        topo = Gtk.Box(spacing=6)
        self.fonte = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=['fonte'])
        self.quando = Gtk.Label(xalign=0, css_classes=['quando'])
        self.cobertura = Gtk.Label(xalign=0, css_classes=['cobertura'])
        self.posicao = Gtk.Label(xalign=0, css_classes=['posicao'])
        self.salvo = Gtk.Image(icon_name='user-bookmarks-symbolic', pixel_size=12, css_classes=['marca-salvo'])
        topo.append(self.fonte)
        topo.append(self.quando)
        topo.append(self.cobertura)
        topo.append(self.posicao)
        topo.append(self.salvo)
        self.manchete = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=3,
                                  ellipsize=Pango.EllipsizeMode.END, css_classes=['manchete'])
        self.resumo = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=2,
                                ellipsize=Pango.EllipsizeMode.END, css_classes=['resumo'])
        for w in (topo, self.manchete, self.resumo):
            textos.append(w)
        self.figura = Gtk.Picture(can_shrink=True, valign=Gtk.Align.START, css_classes=['miniatura'],
                                  overflow=Gtk.Overflow.HIDDEN, content_fit=Gtk.ContentFit.COVER)
        self.figura.set_size_request(*MINIATURA)
        self.corpo.append(textos)
        self.corpo.append(self.figura)
        self.titulo_cab = Gtk.Label(xalign=0, css_classes=['cabecalho-lista'], hexpand=True)
        self.append(self.titulo_cab)
        self.item = None


def mostrar_linha(linha, item, lida, salva, imagens_ligadas, cartoes=False, posicao=0):
    cab = item.cabecalho is not None
    linha.titulo_cab.set_visible(cab)
    linha.corpo.set_visible(not cab)
    linha.capa.set_visible(False)
    linha.set_css_classes(['cabecalho'] if cab else ['noticia'] + (['lida'] if lida else []))
    if cab:
        linha.titulo_cab.set_label(item.cabecalho)
        return
    d = item.d
    linha.fonte.set_label(d['fonte'])
    linha.quando.set_label(nucleo.ha_quanto(d['data']))
    cobertura = d.get('cobertura')
    linha.cobertura.set_visible(bool(cobertura))
    if cobertura:
        linha.cobertura.set_label(f'· {cobertura} fontes')
        linha.cobertura.set_tooltip_text(', '.join(d.get('fontes', [])))
    linha.posicao.set_visible(0 < posicao)
    linha.posicao.set_label(f'· {round(posicao * 100)}% lida')
    linha.salvo.set_visible(salva)
    linha.manchete.set_label(d['titulo'])
    linha.resumo.set_label(d['resumo'] if d['resumo'] != d['titulo'] else '')
    linha.resumo.set_visible(bool(linha.resumo.get_label()))
    linha.figura.set_paintable(None)
    linha.capa.set_paintable(None)
    tem = bool(d['imagem']) and imagens_ligadas
    linha.figura.set_visible(tem and not cartoes)
    linha.capa.set_visible(tem and cartoes)

# endregion


# region Leitor

def texto_markup(markup):
    """Confere o markup antes de pôr no rótulo: markup inválido deixaria o parágrafo em branco."""
    try:
        Pango.parse_markup(markup, -1, '\0')
        return markup, True
    except GLib.Error:
        return html.unescape(re.sub(r'<[^>]+>', '', markup)), False


class Leitor(Gtk.Box):
    """A matéria em modo leitura: só o texto, as imagens e os links, com o tema de leitura escolhido."""

    def __init__(self, janela):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.janela = janela
        self.pilha = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.append(self.pilha)

        vazio = Adw.StatusPage(icon_name='io.github.aaroncrvl.NONews-symbolic', title='Escolha uma notícia',
                               description='Ela abre aqui, sem anúncios e sem precisar do navegador')
        self.pilha.add_named(vazio, 'vazio')
        carregando = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, valign=Gtk.Align.CENTER)
        self.giro = Gtk.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER)
        carregando.append(self.giro)
        carregando.append(Gtk.Label(label='Abrindo a matéria…', css_classes=['dim-label']))
        self.pilha.add_named(carregando, 'carregando')
        self.erro = Adw.StatusPage(icon_name='network-offline-symbolic', title='Não deu para abrir a matéria')
        botoes = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        for rotulo, acao, estilo in (('Abrir a página aqui', 'win.pagina', 'suggested-action'),
                                     ('Tentar de novo', 'win.recarregar-materia', None)):
            b = Gtk.Button(label=rotulo, action_name=acao, css_classes=['pill'] + ([estilo] if estilo else []))
            botoes.append(b)
        self.erro.set_child(botoes)
        self.pilha.add_named(self.erro, 'erro')

        self.rolagem = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['leitor'])
        self.progresso = Gtk.ProgressBar(valign=Gtk.Align.START, css_classes=['progresso-leitura'], can_target=False)
        self.rolagem.get_vadjustment().connect('value-changed', self.ao_rolar)
        self.fotos = []
        self.item = None
        self.clamp = Adw.Clamp(maximum_size=720, tightening_threshold=560)
        self.coluna = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=28, margin_bottom=48,
                              margin_start=20, margin_end=20, css_classes=['leitor-texto'])
        self.clamp.set_child(self.coluna)
        self.rolagem.set_child(self.clamp)
        camada = Gtk.Overlay(child=self.rolagem, css_classes=['fundo-leitor'])
        camada.add_overlay(self.progresso)
        self.pilha.add_named(camada, 'artigo')
        self.pilha.set_visible_child_name('vazio')

    def limpar(self):
        while (f := self.coluna.get_first_child()) is not None:
            self.coluna.remove(f)

    def carregando(self):
        self.giro.start()
        self.pilha.set_visible_child_name('carregando')

    def falhou(self, motivo):
        self.giro.stop()
        self.erro.set_description(motivo)
        self.pilha.set_visible_child_name('erro')

    def rotulo(self, texto, classes=(), markup=False, selecionavel=True):
        r = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=selecionavel,
                      css_classes=list(classes))
        if markup:
            texto, ok = texto_markup(texto)
            r.set_markup(texto) if ok else r.set_label(texto)
            r.connect('activate-link', lambda _r, uri: self.janela.abrir_web(uri) or True)
        else:
            r.set_label(texto)
        r.set_focusable(False)   # rótulo selecionável rouba o foco e as setas da lista
        return r

    def imagem(self, url, legenda=''):
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, visible=False)
        figura = Gtk.Picture(can_shrink=True, halign=Gtk.Align.CENTER, css_classes=['leitor-imagem'],
                             overflow=Gtk.Overflow.HIDDEN, alternative_text=legenda)
        caixa.append(figura)
        if legenda:
            caixa.append(self.rotulo(legenda, ['leitor-legenda']))

        indice = len(self.fotos)
        self.fotos.append((url, legenda))
        clique = Gtk.GestureClick()
        clique.connect('released', lambda *_: self.janela.galeria(self.fotos, indice))
        figura.add_controller(clique)
        figura.set_cursor_from_name('zoom-in')
        figura.set_tooltip_text('Ver a imagem inteira')

        def pronto(textura):
            if textura and textura.get_width() >= 120:   # ícones e pixels de rastreio ficam de fora
                figura.set_paintable(textura)
                # o GTK 4.8 deixa a Picture sem altura numa caixa vertical: o tamanho vai pela proporção
                coluna = self.coluna.get_width() or LARGURAS[self.janela.cfg['largura']][1]
                escala = self.get_scale_factor()
                largura = min(textura.get_width() / escala, coluna)
                figura.set_size_request(int(largura), int(largura * textura.get_height() / textura.get_width()))
                caixa.set_visible(True)
        largura = LARGURAS[self.janela.cfg['largura']][1] * self.get_scale_factor()
        self.janela.imagens.pedir(url, largura, 0, pronto)
        return caixa

    def mostrar(self, artigo, item, relacionadas=()):
        self.giro.stop()
        self.limpar()
        self.fotos = []
        self.item = None   # não grava posição enquanto monta
        c = self.coluna
        partes = [artigo.get('site') or item['fonte']]
        quando = artigo.get('data') or item['data']
        partes.append(time.strftime('%d/%m/%Y, %H:%M', time.localtime(quando)))
        partes.append(f'{artigo["minutos"]} min de leitura')
        c.append(self.rotulo(' · '.join(partes), ['leitor-meta'], selecionavel=False))
        c.append(self.rotulo(artigo.get('titulo') or item['titulo'], ['leitor-titulo']))
        if artigo.get('autor'):
            c.append(self.rotulo(f'Por {artigo["autor"]}', ['leitor-autor']))
        if artigo.get('parcial'):
            c.append(self.aviso_parcial())
        if artigo.get('imagem') and self.janela.cfg['imagens']:
            c.append(self.imagem(artigo['imagem']))
        for b in artigo.get('blocos', []):
            tipo = b[0]
            if tipo == 'p':
                c.append(self.rotulo(b[1], markup=True))
            elif tipo == 'h':
                c.append(self.rotulo(b[1], ['leitor-h']))
            elif tipo == 'citacao':
                c.append(self.rotulo(b[1], ['leitor-citacao']))
            elif tipo == 'item':
                linha = Gtk.Box(spacing=10, margin_start=8)
                linha.append(Gtk.Label(label='•', valign=Gtk.Align.START, css_classes=['accent']))
                r = self.rotulo(b[1], markup=True)
                r.set_hexpand(True)
                linha.append(r)
                c.append(linha)
            elif tipo == 'img' and self.janela.cfg['imagens']:
                c.append(self.imagem(b[1], b[2]))
            elif tipo == 'pre':
                c.append(self.rotulo(b[1], ['leitor-pre']))
        if relacionadas:
            c.append(self.rotulo('A mesma história em outras fontes', ['relacionadas-titulo'], selecionavel=False))
            lista = Gtk.ListBox(css_classes=['boxed-list'], selection_mode=Gtk.SelectionMode.NONE)
            for r in relacionadas:
                linha = Gtk.ListBoxRow(activatable=True)
                caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, css_classes=['relacionada'])
                caixa.append(Gtk.Label(label=r['fonte'], xalign=0, css_classes=['relacionada-fonte']))
                caixa.append(Gtk.Label(label=r['titulo'], xalign=0, wrap=True, css_classes=['relacionada-titulo']))
                linha.set_child(caixa)
                linha.noticia = r
                lista.append(linha)
            lista.connect('row-activated', lambda _l, linha: self.janela.abrir(linha.noticia))
            c.append(lista)
        rodape = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=24)
        rodape.append(Gtk.Button(label='Ver a página original', action_name='win.pagina', css_classes=['pill']))
        rodape.append(Gtk.Button(label='Abrir no navegador', action_name='win.navegador', css_classes=['pill', 'flat']))
        c.append(rodape)
        aj = self.rolagem.get_vadjustment()
        aj.set_value(0)
        self.progresso.set_fraction(0)
        self.pilha.set_visible_child_name('artigo')
        self.item = item
        fracao = self.janela.estado.posicao(item['id'])
        if fracao:   # volta de onde parou, quando a página já tiver altura
            GLib.timeout_add(120, self.retomar, item, fracao)

    def retomar(self, item, fracao):
        aj = self.rolagem.get_vadjustment()
        if self.item is item and aj.get_upper() > aj.get_page_size():
            aj.set_value(fracao * (aj.get_upper() - aj.get_page_size()))
            self.janela.avisar(f'Continuando de onde parou ({round(fracao * 100)}%)')
        return False

    def ao_rolar(self, aj):
        espaco = aj.get_upper() - aj.get_page_size()
        fracao = aj.get_value() / espaco if espaco > 0 else 0
        self.progresso.set_fraction(fracao)
        if self.item is not None and espaco > 0:
            self.janela.estado.guardar_posicao(self.item['id'], fracao)

    def aviso_parcial(self):
        caixa = Gtk.Box(spacing=12, css_classes=['card', 'aviso-parcial'])
        caixa.append(Gtk.Image(icon_name='dialog-information-symbolic', valign=Gtk.Align.START))
        texto = Gtk.Label(label='O modo leitura só pegou parte desta matéria: o site monta o texto com '
                                'JavaScript ou fecha para assinantes.', xalign=0, wrap=True, hexpand=True)
        caixa.append(texto)
        caixa.append(Gtk.Button(label='Ver a página', action_name='win.pagina', valign=Gtk.Align.CENTER))
        return caixa

    def rolar(self, paginas):
        aj = self.rolagem.get_vadjustment()
        aj.set_value(aj.get_value() + paginas * aj.get_page_increment())

class Galeria(Adw.Window):
    """As imagens da matéria em tela cheia: setas passam, Esc fecha."""

    def __init__(self, janela, fotos, indice):
        super().__init__(transient_for=janela, modal=True, css_classes=['galeria'], title='Imagens')
        self.janela, self.fotos, self.indice = janela, fotos, indice
        largura, altura = janela.get_width(), janela.get_height()
        self.set_default_size(largura, altura)
        camada = Gtk.Overlay()
        self.figura = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN, hexpand=True, vexpand=True)
        camada.set_child(self.figura)
        self.giro = Gtk.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, width_request=32, height_request=32)
        camada.add_overlay(self.giro)
        self.legenda = Gtk.Label(wrap=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=24,
                                 css_classes=['galeria-legenda'], max_width_chars=90)
        camada.add_overlay(self.legenda)
        for icone, lado, passo in (('go-previous-symbolic', Gtk.Align.START, -1), ('go-next-symbolic', Gtk.Align.END, 1)):
            b = Gtk.Button(icon_name=icone, halign=lado, valign=Gtk.Align.CENTER, margin_start=16, margin_end=16,
                           css_classes=['osd', 'circular'], visible=len(fotos) > 1)
            b.connect('clicked', lambda _b, p=passo: self.passar(p))
            camada.add_overlay(b)
        fechar = Gtk.Button(icon_name='window-close-symbolic', halign=Gtk.Align.END, valign=Gtk.Align.START,
                            margin_top=16, margin_end=16, css_classes=['osd', 'circular'], tooltip_text='Fechar (Esc)')
        fechar.connect('clicked', lambda *_: self.close())
        camada.add_overlay(fechar)
        self.set_content(camada)
        teclas = Gtk.EventControllerKey()
        teclas.connect('key-pressed', self.ao_tecla)
        self.add_controller(teclas)
        self.mostrar()

    def ao_tecla(self, _c, tecla, _cod, _mod):
        if tecla == Gdk.KEY_Escape:
            self.close()
        elif tecla in (Gdk.KEY_Right, Gdk.KEY_l, Gdk.KEY_space):
            self.passar(1)
        elif tecla in (Gdk.KEY_Left, Gdk.KEY_h, Gdk.KEY_BackSpace):
            self.passar(-1)
        else:
            return False
        return True

    def passar(self, passo):
        self.indice = (self.indice + passo) % len(self.fotos)
        self.mostrar()

    def mostrar(self):
        url, legenda = self.fotos[self.indice]
        contagem = f'{self.indice + 1} de {len(self.fotos)}' if len(self.fotos) > 1 else ''
        texto = ' · '.join(filter(None, (legenda, contagem)))
        self.legenda.set_label(texto)
        self.legenda.set_visible(bool(texto))
        self.giro.start()
        indice = self.indice

        def pronto(textura):
            if indice == self.indice:
                self.giro.stop()
                self.figura.set_paintable(textura)
        self.janela.imagens.pedir(url, GALERIA, 0, pronto)

# endregion


# region Janela

class Janela(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='NONews')
        self.cfg = nucleo.ler_config()
        self.estado = nucleo.Estado()
        self.imagens = Imagens(os.path.join(nucleo.CACHE, 'imagens'))
        self.executor = concurrent.futures.ThreadPoolExecutor(6, thread_name_prefix='feed')
        self.itens = {}          # tópico -> [notícias]
        self.atualizado = {}     # tópico -> quando
        self.baixando = set()
        self.artigos = collections.OrderedDict()   # id -> matéria extraída
        self.atual = None        # notícia aberta no leitor
        self.vez = 0             # descarta a matéria que chegou depois de o usuário ir para outra
        self.topico = self.cfg.get('ultimo') or TUDO
        self.busca_web = ''
        self.so_nao_lidas = False
        self.relogio = None
        self.impacto = None      # cache da aba Impacto da semana; None = recalcular
        self.foco = False
        self.estilo = Adw.StyleManager.get_default()
        self.set_default_size(*self.cfg['janela'])

        self.provedor_destaque = Gtk.CssProvider()
        self.provedor_leitura = Gtk.CssProvider()
        self.provedor_tema = Gtk.CssProvider()   # temas Grafite, Meia-noite e Papel, e as bolinhas da Aparência
        for p in (self.provedor_tema, self.provedor_destaque, self.provedor_leitura):
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), p,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        self.montar()
        self.acoes()
        self.aplicar_tema()
        self.aplicar_leitura()
        for t in self.cfg['topicos']:
            self.itens[t['id']], self.atualizado[t['id']] = self.estado.ler_topico(t['id'])
            self.estado.guardar_semana(self.itens[t['id']])
        self.montar_lateral()
        self.escolher_topico(self.topico if self.existe(self.topico) else TUDO)
        self.connect('close-request', self.ao_fechar)
        GLib.idle_add(self.atualizar_velhos)
        self.programar()

    # ----- montagem
    def montar(self):
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.flap = Adw.Flap(reveal_flap=self.cfg['lateral'], swipe_to_open=True, swipe_to_close=True)
        self.toasts.set_child(self.flap)

        # lateral: tópicos
        lateral = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=230, css_classes=['background'])
        cab = Adw.HeaderBar(show_end_title_buttons=False, title_widget=com_icone(Adw.WindowTitle(title='NONews')))
        menu = Gio.Menu()
        aparencia = Gio.Menu()
        aparencia.append('Aparência…', 'win.aparencia')
        aparencia.append('Iniciar com o sistema', 'win.iniciar')
        menu.append_section(None, aparencia)
        geral = Gio.Menu()
        geral.append('Preferências', 'win.preferencias')
        geral.append('Atalhos do teclado', 'win.show-help-overlay')
        geral.append('Sobre o NONews', 'win.sobre')
        menu.append_section(None, geral)
        cab.pack_end(Gtk.MenuButton(icon_name='open-menu-symbolic', menu_model=menu, tooltip_text='Menu'))
        self.btn_aparencia = Gtk.MenuButton(icon_name='color-select-symbolic', tooltip_text='Aparência (Ctrl+Shift+A)',
                                            popover=self.popover_aparencia())
        cab.pack_end(self.btn_aparencia)
        cab.pack_start(Gtk.Button(icon_name='list-add-symbolic', action_name='win.novo-topico',
                                  tooltip_text='Novo tópico'))
        lateral.append(cab)
        rolagem = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.lista_topicos = Gtk.ListBox(css_classes=['navigation-sidebar'])
        self.lista_topicos.connect('row-activated', lambda _l, r: self.escolher_topico(r.chave))
        rolagem.set_child(self.lista_topicos)
        lateral.append(rolagem)
        self.flap.set_flap(lateral)
        self.flap.set_separator(Gtk.Separator())

        # conteúdo: lista | leitor
        self.folha = Adw.Leaflet(can_navigate_back=True, can_unfold=True)
        self.flap.set_content(self.folha)
        self.folha.connect('notify::folded', lambda *_: self.ajustar_botoes())

        painel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=340)
        self.painel = painel
        painel.set_size_request(340, -1)
        self.cab_lista = Adw.HeaderBar(show_end_title_buttons=False)
        self.titulo_lista = Adw.WindowTitle(title='Tudo')
        self.cab_lista.set_title_widget(self.titulo_lista)
        self.botao_lateral = Gtk.ToggleButton(icon_name='sidebar-show-symbolic', active=self.cfg['lateral'],
                                              tooltip_text='Tópicos (F9)')
        self.botao_lateral.bind_property('active', self.flap, 'reveal-flap',
                                         GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.cab_lista.pack_start(self.botao_lateral)
        self.botao_atualizar = Gtk.Button(icon_name='view-refresh-symbolic', action_name='win.atualizar',
                                          tooltip_text='Atualizar (F5)')
        self.cab_lista.pack_end(self.botao_atualizar)
        self.botao_busca = Gtk.ToggleButton(icon_name='system-search-symbolic', tooltip_text='Buscar (Ctrl+F)')
        self.cab_lista.pack_end(self.botao_busca)
        filtro = Gio.Menu()
        visual = Gio.Menu()
        for chave, nome in VISUAIS.items():
            visual.append(nome, f'win.visual::{chave}')
        filtro.append_section(None, visual)
        opcoes = Gio.Menu()
        opcoes.append('Só as não lidas', 'win.nao-lidas')
        opcoes.append('Marcar todas como lidas', 'win.marcar-todas')
        opcoes.append('Limpar o histórico', 'win.limpar-historico')
        filtro.append_section(None, opcoes)
        self.cab_lista.pack_end(Gtk.MenuButton(icon_name='view-more-symbolic', menu_model=filtro,
                                               tooltip_text='Mais opções'))
        painel.append(self.cab_lista)

        self.barra_busca = Gtk.SearchBar(show_close_button=False)
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.campo_busca = Gtk.SearchEntry(placeholder_text='Filtrar ou buscar na web', hexpand=True)
        self.campo_busca.connect('search-changed', lambda *_: self.preencher())
        self.campo_busca.connect('activate', lambda *_: self.buscar_na_web())
        self.campo_busca.connect('stop-search', lambda *_: self.botao_busca.set_active(False))
        caixa.append(self.campo_busca)
        self.botao_web = Gtk.Button(css_classes=['flat'], visible=False, action_name='win.buscar-web')
        caixa.append(self.botao_web)
        self.barra_busca.set_child(caixa)
        self.barra_busca.connect_entry(self.campo_busca)
        self.barra_busca.set_key_capture_widget(self)
        self.botao_busca.bind_property('active', self.barra_busca, 'search-mode-enabled',
                                       GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
        self.barra_busca.connect('notify::search-mode-enabled', self.ao_busca)
        painel.append(self.barra_busca)

        self.modelo = Gio.ListStore(item_type=Noticia)
        fabrica = Gtk.SignalListItemFactory()
        fabrica.connect('setup', lambda _f, li: li.set_child(LinhaNoticia()))
        fabrica.connect('bind', self.ligar_linha)
        fabrica.connect('unbind', self.soltar_linha)
        self.selecao = Gtk.SingleSelection(model=self.modelo, autoselect=False, can_unselect=True)
        self.lista = Gtk.ListView(model=self.selecao, factory=fabrica, single_click_activate=True,
                                  css_classes=['navigation-sidebar'])
        self.lista.connect('activate', lambda _l, pos: self.abrir_posicao(pos))
        self.rolagem_lista = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                child=self.lista)
        self.pilha_lista = Gtk.Stack(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.pilha_lista.add_named(self.rolagem_lista, 'lista')
        self.vazio_lista = Adw.StatusPage(icon_name='io.github.aaroncrvl.NONews-symbolic')
        self.pilha_lista.add_named(self.vazio_lista, 'vazio')
        carregando = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, valign=Gtk.Align.CENTER)
        self.giro_lista = Gtk.Spinner(width_request=32, height_request=32, halign=Gtk.Align.CENTER)
        carregando.append(self.giro_lista)
        carregando.append(Gtk.Label(label='Buscando notícias…', css_classes=['dim-label']))
        self.pilha_lista.add_named(carregando, 'carregando')
        painel.append(self.pilha_lista)
        self.folha.append(painel)
        self.folha.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.folha.get_page(self.folha.get_last_child()).set_navigatable(False)

        lado = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, width_request=360)
        self.cab_leitor = Adw.HeaderBar(title_widget=Adw.WindowTitle())
        self.voltar = Gtk.Button(icon_name='go-previous-symbolic', tooltip_text='Voltar (Esc)', visible=False)
        self.voltar.connect('clicked', lambda *_: self.folha.navigate(Adw.NavigationDirection.BACK))
        self.cab_leitor.pack_start(self.voltar)
        self.botao_salvar = Gtk.ToggleButton(icon_name='bookmark-new-symbolic', tooltip_text='Salvar para depois (S)')
        self.botao_salvar.connect('toggled', self.ao_botao_salvar)
        self.cab_leitor.pack_start(self.botao_salvar)
        self.cab_leitor.pack_end(Gtk.MenuButton(icon_name='font-x-generic-symbolic', popover=self.popover_leitura(),
                                                tooltip_text='Aparência da leitura'))
        self.cab_leitor.pack_end(Gtk.Button(icon_name='web-browser-symbolic', action_name='win.pagina',
                                            tooltip_text='Ver a página original (O)'))
        mais = Gio.Menu()
        mais.append('Copiar o link', 'win.copiar-link')
        mais.append('Exportar para Markdown', 'win.exportar')
        mais.append('Abrir no navegador', 'win.navegador')
        mais.append('Modo foco', 'win.foco')
        self.cab_leitor.pack_end(Gtk.MenuButton(icon_name='view-more-symbolic', menu_model=mais,
                                                tooltip_text='Mais opções'))
        self.cab_leitor.pack_start(Gtk.Button(icon_name='view-fullscreen-symbolic', action_name='win.foco',
                                              tooltip_text='Modo foco (F11)'))
        lado.append(self.cab_leitor)
        self.leitor = Leitor(self)
        lado.append(self.leitor)
        self.lado_leitor = lado
        self.folha.append(lado)
        self.ajustar_botoes()

    def popover_leitura(self):
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=6, margin_bottom=6,
                        margin_start=6, margin_end=6)

        def grupo(titulo, opcoes, chave):
            caixa.append(Gtk.Label(label=titulo, xalign=0, css_classes=['caption-heading']))
            linha = Gtk.Box(css_classes=['linked'], homogeneous=True)
            for valor, nome in opcoes:
                b = Gtk.ToggleButton(label=nome, action_name=f'win.{chave}', action_target=GLib.Variant('s', valor))
                linha.append(b)
            caixa.append(linha)
        grupo('Fundo', [(k, v[0]) for k, v in LEITURAS.items()], 'leitura')
        grupo('Letra', [(k, v[0]) for k, v in FONTES.items()], 'fonte-leitura')
        grupo('Largura', [(k, v[0]) for k, v in LARGURAS.items()], 'largura')
        caixa.append(Gtk.Label(label='Tamanho', xalign=0, css_classes=['caption-heading']))
        linha = Gtk.Box(spacing=6)
        linha.append(Gtk.Button(icon_name='zoom-out-symbolic', action_name='win.letra-menor',
                                tooltip_text='Diminuir (Ctrl+−)'))
        self.rotulo_tamanho = Gtk.Label(hexpand=True)
        linha.append(self.rotulo_tamanho)
        linha.append(Gtk.Button(icon_name='zoom-in-symbolic', action_name='win.letra-maior',
                                tooltip_text='Aumentar (Ctrl++)'))
        caixa.append(linha)
        return Gtk.Popover(child=caixa)

    def ajustar_botoes(self):
        """Com a janela larga, os botões de fechar ficam só no leitor; dobrada, cada tela tem os seus."""
        dobrada = self.folha.get_folded()
        self.cab_lista.set_show_end_title_buttons(dobrada)
        self.voltar.set_visible(dobrada)

    # ----- ações e atalhos
    def acoes(self):
        def acao(nome, funcao, atalhos=(), tipo=None):
            a = Gio.SimpleAction.new(nome, GLib.VariantType(tipo) if tipo else None)
            a.connect('activate', lambda _a, v: funcao(v) if tipo else funcao())
            self.add_action(a)
            if atalhos:
                self.get_application().set_accels_for_action(f'win.{nome}', list(atalhos))
            return a

        def estado(nome, valor, funcao):
            a = Gio.SimpleAction.new_stateful(nome, GLib.VariantType('s'), GLib.Variant('s', valor))
            a.connect('activate', funcao)
            self.add_action(a)

        acao('atualizar', lambda: self.atualizar(forcar=True), ('F5', '<Control>r'))
        acao('preferencias', self.preferencias, ('<Control>comma',))
        acao('novo-topico', lambda: self.preferencias(novo=True), ('<Control>n',))
        acao('sobre', self.sobre)
        acao('pagina', lambda: self.atual and self.abrir_web(self.atual['link']))
        acao('navegador', lambda: self.atual and Gtk.show_uri(self, self.atual['link'], Gdk.CURRENT_TIME))
        acao('copiar-link', self.copiar_link, ('<Control>l',))
        acao('recarregar-materia', lambda: self.atual and self.abrir(self.atual, recarregar=True))
        acao('buscar-web', self.buscar_na_web)
        acao('marcar-todas', self.marcar_todas)
        acao('desfazer-lidas', self.desfazer)
        acao('desbloquear-ultima', self.desbloquear_ultima)
        acao('letra-maior', lambda: self.mudar_tamanho(1), ('<Control>plus', '<Control>equal'))
        acao('letra-menor', lambda: self.mudar_tamanho(-1), ('<Control>minus',))
        acao('buscar', lambda: self.botao_busca.set_active(True), ('<Control>f',))
        acao('lateral', lambda: self.botao_lateral.set_active(not self.botao_lateral.get_active()), ('F9',))
        acao('bloquear', self.bloquear, tipo='s')
        acao('alternar-lida', self.alternar_lida, tipo='s')
        acao('alternar-salvo', self.alternar_salvo_id, tipo='s')
        acao('fechar', self.close, ('<Control>w',))
        acao('exportar', self.exportar, ('<Control>e',))
        acao('foco', self.alternar_foco, ('F11',))
        acao('limpar-historico', self.limpar_historico)
        acao('abrir-pasta', lambda: Gtk.show_uri(self, GLib.filename_to_uri(pasta_exportar()), Gdk.CURRENT_TIME))
        acao('sair', lambda: self.get_application().quit(), ('<Control>q',))
        acao('aparencia', lambda: self.btn_aparencia.popup(), ('<Control><Shift>a',))
        iniciar = Gio.SimpleAction.new_stateful('iniciar', None, GLib.Variant('b', os.path.exists(AUTOSTART)))
        iniciar.connect('activate', self.ao_iniciar)
        self.add_action(iniciar)
        nao_lidas = Gio.SimpleAction.new_stateful('nao-lidas', None, GLib.Variant('b', False))
        nao_lidas.connect('activate', self.ao_nao_lidas)
        self.add_action(nao_lidas)
        estado('tema', self.cfg['tema'], self.ao_aparencia)
        estado('destaque', self.cfg['destaque'], self.ao_aparencia)
        estado('leitura', self.cfg['leitura'], self.ao_leitura)
        estado('fonte-leitura', self.cfg['fonte_leitura'], self.ao_leitura)
        estado('largura', self.cfg['largura'], self.ao_leitura)
        estado('visual', self.cfg['visual'], self.ao_visual)

        # letras soltas: na fase de bolha, então não atrapalham quem digita na busca
        teclas = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.BUBBLE)
        for tecla, funcao in (('j', lambda: self.vizinha(1)), ('k', lambda: self.vizinha(-1)),
                              ('s', self.alternar_salvo), ('m', lambda: self.atual and self.alternar_lida(
                                  GLib.Variant('s', self.atual['id']))),
                              ('o', lambda: self.atual and self.abrir_web(self.atual['link'])),
                              ('v', lambda: self.activate_action('win.navegador')),
                              ('space', lambda: self.leitor.rolar(0.9)),
                              ('<Shift>space', lambda: self.leitor.rolar(-0.9)),
                              ('Escape', self.esc)):
            teclas.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(tecla),
                                             action=Gtk.CallbackAction.new(lambda *_a, f=funcao: f() or True)))
        self.add_controller(teclas)
        self.set_help_overlay(janela_atalhos())
        self.get_application().set_accels_for_action('win.show-help-overlay', ['<Control>question'])

    # ----- tema e leitura
    def aplicar_tema(self):
        cor = DESTAQUES.get(self.cfg['destaque'], DESTAQUES['ceu'])[1]
        self.provedor_destaque.load_from_data(
            f'@define-color accent_color {cor}; @define-color accent_bg_color {cor}; '
            f'@define-color accent_fg_color #ffffff;'.encode())
        self.provedor_tema.load_from_data((css_amostras() + TEMAS_CSS.get(self.cfg['tema'], '')).encode())
        self.estilo.set_color_scheme(TEMAS.get(self.cfg['tema'], TEMAS['sistema'])[1])

    def popover_aparencia(self):
        """Tema e cor de destaque em bolinhas clicáveis (como no Sense8)."""
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, margin_bottom=10,
                        margin_start=10, margin_end=10)
        caixa.add_css_class('aparencia')

        def grade(titulo, opcoes, acao, colunas):
            caixa.append(Gtk.Label(label=titulo, xalign=0, css_classes=['titulo-aparencia']))
            g = Gtk.Grid(column_spacing=2, row_spacing=2, column_homogeneous=True)
            for i, (chave, (nome, _)) in enumerate(opcoes.items()):
                bolinha = Gtk.Box(halign=Gtk.Align.CENTER)
                bolinha.add_css_class('amostra')
                bolinha.add_css_class(f'amostra-{"tema" if acao == "tema" else "cor"}-{chave}')
                dentro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                dentro.append(bolinha)
                dentro.append(Gtk.Label(label='Sistema' if chave == 'sistema' else nome,
                                        ellipsize=Pango.EllipsizeMode.END, max_width_chars=9))
                b = Gtk.ToggleButton(child=dentro, tooltip_text=nome, action_name=f'win.{acao}',
                                     action_target=GLib.Variant('s', chave))
                b.add_css_class('escolha')
                g.attach(b, i % colunas, i // colunas, 1, 1)
            caixa.append(g)

        grade('Tema', TEMAS, 'tema', 3)
        grade('Cor de destaque', DESTAQUES, 'destaque', 4)
        return Gtk.Popover(child=caixa)

    def ao_iniciar(self, acao, _valor):
        ligar = not acao.get_state().get_boolean()
        try:
            iniciar_com_sistema(ligar)
        except OSError as e:
            self.avisar(f'Não foi possível mudar o início com o sistema: {e.strerror}')
            return
        acao.set_state(GLib.Variant('b', ligar))
        self.avisar('Abre junto com o sistema' if ligar else 'Não abre mais com o sistema')

    def aplicar_leitura(self):
        _, fundo, texto = LEITURAS.get(self.cfg['leitura'], LEITURAS['padrao'])
        familia = FONTES.get(self.cfg['fonte_leitura'], FONTES['serifa'])[1]
        css = f'.leitor-texto {{ font-family: {familia}; font-size: {self.cfg["tamanho"]}px; }}'
        css += ' .leitor-texto label { line-height: 1.5; }' if Gtk.get_minor_version() >= 10 else ''
        if fundo:
            css += (f' .fundo-leitor, .leitor, .leitor > viewport {{ background-color: {fundo}; color: {texto}; }}'
                    f' .leitor label {{ color: {texto}; }}'
                    f' .leitor .card {{ background: alpha({texto}, 0.07); color: {texto}; }}')
        self.provedor_leitura.load_from_data(css.encode())
        self.leitor.clamp.set_maximum_size(LARGURAS.get(self.cfg['largura'], LARGURAS['media'])[1])
        self.rotulo_tamanho.set_label(f'{self.cfg["tamanho"]} px')

    def ao_aparencia(self, acao, valor):
        acao.set_state(valor)
        self.cfg[acao.get_name()] = valor.get_string()
        self.aplicar_tema()
        nucleo.salvar_config(self.cfg)

    def ao_leitura(self, acao, valor):
        acao.set_state(valor)
        self.cfg[acao.get_name().replace('-', '_')] = valor.get_string()
        self.aplicar_leitura()
        nucleo.salvar_config(self.cfg)

    def ao_visual(self, acao, valor):
        acao.set_state(valor)
        self.cfg['visual'] = valor.get_string()
        nucleo.salvar_config(self.cfg)
        self.preencher()

    def mudar_tamanho(self, passo):
        self.cfg['tamanho'] = max(13, min(26, self.cfg['tamanho'] + passo))
        self.aplicar_leitura()
        nucleo.salvar_config(self.cfg)

    # ----- tópicos (lateral)
    def existe(self, chave):
        return chave in (TUDO, SALVOS, SEMANA, HISTORICO) or (chave == BUSCA and self.busca_web) or \
            any(t['id'] == chave for t in self.cfg['topicos'])

    def montar_lateral(self):
        while (r := self.lista_topicos.get_row_at_index(0)) is not None:
            self.lista_topicos.remove(r)
        self.linhas_topicos = {}
        especiais = [(TUDO, 'Tudo', 'view-continuous-symbolic'),
                     (SEMANA, 'Impacto da semana', 'emblem-important-symbolic'),
                     (SALVOS, 'Salvos', 'user-bookmarks-symbolic'),
                     (HISTORICO, 'Histórico', 'document-open-recent-symbolic')]
        if self.busca_web:
            especiais.append((BUSCA, f'“{self.busca_web}”', 'system-search-symbolic'))
        for i, (chave, nome, icone) in enumerate(especiais + [(t['id'], t['nome'], t['icone'])
                                                              for t in self.cfg['topicos']]):
            linha = Gtk.ListBoxRow()
            linha.chave = chave
            caixa = Gtk.Box(spacing=10, margin_top=6, margin_bottom=6, margin_start=4, margin_end=4)
            caixa.append(Gtk.Image(icon_name=icone))
            caixa.append(Gtk.Label(label=nome, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            linha.contador = Gtk.Label(css_classes=['contador'], visible=False, valign=Gtk.Align.CENTER)
            caixa.append(linha.contador)
            linha.set_child(caixa)
            self.lista_topicos.append(linha)
            if i == len(especiais) - 1 and self.cfg['topicos']:
                linha.set_margin_bottom(10)   # separa os fixos dos tópicos
            self.linhas_topicos[chave] = linha
        self.contar()
        if self.topico in self.linhas_topicos:
            self.lista_topicos.select_row(self.linhas_topicos[self.topico])

    def contar(self):
        """Quantas não lidas em cada tópico (e no Tudo)."""
        total = set()
        for t in self.cfg['topicos']:
            novas = [i['id'] for i in self.visiveis(self.itens.get(t['id'], [])) if not self.estado.lido(i['id'])]
            total.update(novas)
            self.mostrar_contador(t['id'], len(novas))
        self.mostrar_contador(TUDO, len(total))
        self.mostrar_contador(SALVOS, len(self.estado.salvos))

    def mostrar_contador(self, chave, n):
        linha = self.linhas_topicos.get(chave)
        if linha:
            linha.contador.set_label(str(n) if n < 1000 else '999+')
            linha.contador.set_visible(n > 0)

    def visiveis(self, itens):
        bloqueados = {b.lower() for b in self.cfg['bloqueados']}
        return [i for i in itens if i['fonte'].lower() not in bloqueados]

    def itens_de(self, chave):
        if chave == TUDO:
            return nucleo.juntar([self.itens.get(t['id'], []) for t in self.cfg['topicos']], MAX_TUDO)
        if chave == SALVOS:
            return [{k: v for k, v in s.items() if k != 'artigo'} for s in self.estado.salvos]
        if chave == HISTORICO:
            return self.estado.historico
        if chave == SEMANA:
            if self.impacto is None:
                regiao = self.cfg['regiao']
                pool = [i for i in self.estado.semana.values() if nucleo.no_idioma(i['titulo'], regiao)]
                self.impacto = nucleo.impactantes(self.visiveis(pool))
            return self.impacto
        return self.itens.get(chave, [])

    def nome_de(self, chave):
        if chave == TUDO:
            return 'Tudo'
        if chave == SALVOS:
            return 'Salvos'
        if chave == SEMANA:
            return 'Impacto da semana'
        if chave == HISTORICO:
            return 'Histórico'
        if chave == BUSCA:
            return f'Busca: {self.busca_web}'
        return next((t['nome'] for t in self.cfg['topicos'] if t['id'] == chave), '')

    def escolher_topico(self, chave):
        self.topico = chave
        self.cfg['ultimo'] = chave if chave != BUSCA else TUDO
        if chave in self.linhas_topicos and self.lista_topicos.get_selected_row() is not self.linhas_topicos[chave]:
            self.lista_topicos.select_row(self.linhas_topicos[chave])
        self.preencher(rolar=True)
        if self.flap.get_folded():
            self.flap.set_reveal_flap(False)
        if self.folha.get_folded():
            self.folha.set_visible_child(self.pilha_lista.get_parent())
        if chave not in (TUDO, SALVOS, SEMANA, HISTORICO) and not self.itens.get(chave) and chave not in self.baixando:
            self.atualizar([chave])

    # ----- lista de notícias
    def preencher(self, rolar=False):
        """Monta a lista do tópico atual com os cabeçalhos de dia e o filtro da busca."""
        chave = self.topico
        itens = self.visiveis(self.itens_de(chave))
        filtro = self.campo_busca.get_text().strip().lower() if self.barra_busca.get_search_mode() else ''
        if filtro:
            itens = [i for i in itens if filtro in f'{i["titulo"]} {i["resumo"]} {i["fonte"]}'.lower()]
        if self.so_nao_lidas and chave not in (SALVOS, HISTORICO):
            itens = [i for i in itens if not self.estado.lido(i['id']) or (self.atual and i['id'] == self.atual['id'])]
        self.botao_web.set_visible(bool(filtro))
        if filtro:
            self.botao_web.set_label(f'Buscar “{self.campo_busca.get_text().strip()}” na web')
        novos, grupo = [], None
        agora = time.time()
        for i in itens:
            g = nucleo.grupo_de(i['data'], agora) if chave not in (SALVOS, SEMANA, HISTORICO) else None
            if g != grupo and g:
                novos.append(Noticia(cabecalho=g))
                grupo = g
            novos.append(Noticia(i))
        self.modelo.splice(0, self.modelo.get_n_items(), novos)
        self.titulo_lista.set_title(self.nome_de(chave))
        self.legenda()
        if novos:
            self.pilha_lista.set_visible_child_name('lista')
            if rolar:
                self.rolagem_lista.get_vadjustment().set_value(0)
            self.marcar_atual()
        elif chave in self.baixando:
            self.giro_lista.start()
            self.pilha_lista.set_visible_child_name('carregando')
        else:
            self.mostrar_vazio(chave, filtro)

    def mostrar_vazio(self, chave, filtro):
        v = self.vazio_lista
        topico = next((t for t in self.cfg['topicos'] if t['id'] == chave), None)
        if filtro:
            v.set_title('Nada por aqui')
            v.set_description('Aperte Enter para buscar na web')
        elif chave == SEMANA:
            v.set_title('Ainda sem histórias em comum')
            v.set_description('Esta aba junta a mesma notícia contada por várias fontes nos últimos 7 dias. '
                              'Ela enche conforme o NONews atualiza os tópicos.')
        elif chave == HISTORICO:
            v.set_title('Nada lido ainda')
            v.set_description('As notícias que você abrir aparecem aqui')
        elif chave == SALVOS:
            v.set_title('Nenhuma notícia salva')
            v.set_description('Salve com o marcador do leitor ou a tecla S: fica disponível até sem internet')
        elif self.so_nao_lidas:
            v.set_title('Tudo lido')
            v.set_description('Nenhuma notícia nova neste tópico')
        elif topico and not topico['termos'] and not topico['feeds']:
            v.set_title('Tópico sem fontes')
            v.set_description('Adicione palavras-chave ou feeds nas Preferências (Ctrl+,)')
        else:
            v.set_title('Sem notícias')
            v.set_description('Confira a conexão e atualize com F5')
        self.giro_lista.stop()
        self.pilha_lista.set_visible_child_name('vazio')

    def legenda(self):
        chave = self.topico
        if chave in self.baixando or (chave == TUDO and self.baixando):
            texto = 'Atualizando…'
        elif chave == SALVOS:
            texto = f'{len(self.estado.salvos)} salvas'
        elif chave == SEMANA:
            texto = 'Mais cobertas em 7 dias'
        elif chave == HISTORICO:
            texto = f'{len(self.estado.historico)} lidas recentemente'
        else:
            quando = self.atualizado.get(chave) if chave != TUDO else max(self.atualizado.values(), default=0)
            texto = f'Atualizado {nucleo.ha_quanto(quando)}' if quando else ''
        self.titulo_lista.set_subtitle(texto)

    def ligar_linha(self, _fabrica, li):
        linha, item = li.get_child(), li.get_item()
        linha.item = item
        li.set_activatable(item.cabecalho is None)
        li.set_selectable(item.cabecalho is None)
        if item.cabecalho is not None:
            mostrar_linha(linha, item, False, False, False)
            return
        item.linha = linha
        d = item.d
        self.mostrar_noticia(linha, item)
        gesto = getattr(linha, 'gesto', None)
        if gesto is None:   # botão direito: menu da notícia
            linha.gesto = Gtk.GestureClick(button=3)
            linha.gesto.connect('pressed', lambda g, _n, x, y: self.menu_noticia(g.get_widget(), x, y))
            linha.add_controller(linha.gesto)

    def mostrar_noticia(self, linha, item):
        """Textos, marcas e a imagem (miniatura ou capa, conforme o visual escolhido)."""
        d = item.d
        cartoes = self.cfg['visual'] == 'cartoes'
        mostrar_linha(linha, item, self.estado.lido(d['id']), self.estado.salvo(d['id']), self.cfg['imagens'],
                      cartoes, self.estado.posicao(d['id']))
        if not (d['imagem'] and self.cfg['imagens']):
            return
        escala = self.get_scale_factor()
        alvo = linha.capa if cartoes else linha.figura
        largura, altura = CAPA if cartoes else MINIATURA

        def pronto(textura, it=item):
            if linha.item is it:   # a linha pode já ter sido reaproveitada para outra notícia
                if textura:
                    alvo.set_paintable(textura)
                else:
                    alvo.set_visible(False)
        self.imagens.pedir(d['imagem'], largura * escala, altura * escala, pronto)

    def soltar_linha(self, _fabrica, li):
        linha, item = li.get_child(), li.get_item()
        if item is not None and item.linha is linha:
            item.linha = None
        linha.item = None

    def menu_noticia(self, linha, x, y):
        item = linha.item
        if item is None or item.d is None:
            return
        d = item.d
        menu = Gio.Menu()
        menu.append('Marcar como não lida' if self.estado.lido(d['id']) else 'Marcar como lida',
                    f'win.alternar-lida::{d["id"]}')
        menu.append('Tirar dos salvos' if self.estado.salvo(d['id']) else 'Salvar para depois',
                    f'win.alternar-salvo::{d["id"]}')
        fonte = Gio.MenuItem.new(f'Esconder notícias de {d["fonte"]}', None)
        fonte.set_action_and_target_value('win.bloquear', GLib.Variant('s', d['fonte']))
        menu.append_item(fonte)
        pop = Gtk.PopoverMenu(menu_model=menu, has_arrow=False, halign=Gtk.Align.START)
        pop.set_parent(linha)
        pop.set_pointing_to(Gdk.Rectangle(x=int(x), y=int(y), width=1, height=1))
        pop.connect('closed', lambda p: GLib.idle_add(p.unparent))
        pop.popup()

    def posicao_de(self, chave):
        for n in range(self.modelo.get_n_items()):
            it = self.modelo.get_item(n)
            if it.d and it.d['id'] == chave:
                return n
        return None

    def marcar_atual(self):
        pos = self.posicao_de(self.atual['id']) if self.atual else None
        if pos is None:
            self.selecao.set_selected(Gtk.INVALID_LIST_POSITION)
        else:
            self.selecao.set_selected(pos)

    def abrir_posicao(self, pos):
        item = self.modelo.get_item(pos)
        if item and item.d:
            self.abrir(item.d)

    def vizinha(self, passo):
        """j/k: a próxima ou a anterior da lista, pulando os cabeçalhos."""
        n = self.modelo.get_n_items()
        atual = self.selecao.get_selected()
        pos = -1 if atual == Gtk.INVALID_LIST_POSITION and passo > 0 else (n if atual == Gtk.INVALID_LIST_POSITION
                                                                          else atual)
        while 0 <= pos + passo < n:
            pos += passo
            if self.modelo.get_item(pos).d:
                self.selecao.set_selected(pos)
                self.lista.scroll_to(pos, Gtk.ListScrollFlags.NONE, None) if hasattr(self.lista, 'scroll_to') \
                    else self.rolar_ate(pos)
                self.abrir_posicao(pos)
                return

    def rolar_ate(self, pos):
        """GTK 4.8 não tem ListView.scroll_to: rola pela altura média das linhas."""
        aj = self.rolagem_lista.get_vadjustment()
        n = max(1, self.modelo.get_n_items())
        alvo = aj.get_upper() * pos / n
        if not aj.get_value() <= alvo <= aj.get_value() + aj.get_page_size() * 0.8:
            aj.set_value(max(0, alvo - aj.get_page_size() / 3))

    def redesenhar(self, chave):
        """Atualiza a linha de uma notícia (lida, salva) sem refazer a lista."""
        pos = self.posicao_de(chave)
        if pos is not None:
            item = self.modelo.get_item(pos)
            if item.linha is not None:
                self.mostrar_noticia(item.linha, item)

    # ----- leitor
    def abrir(self, item, recarregar=False):
        self.atual = item
        self.vez += 1
        vez = self.vez
        anterior = self.leitor.item
        self.estado.marcar([item['id']])
        self.estado.abriu(item)
        if anterior is not None:
            self.redesenhar(anterior['id'])   # mostra o "% lida" de onde parou
        self.redesenhar(item['id'])
        self.contar()
        self.cab_leitor.get_title_widget().set_title(item['fonte'])
        self.mexendo_salvo = True
        self.botao_salvar.set_active(self.estado.salvo(item['id']))
        self.mexendo_salvo = False
        self.folha.set_visible_child(self.lado_leitor)
        artigo = None if recarregar else (self.artigos.get(item['id']) or self.estado.artigo_salvo(item['id']))
        if artigo:
            self.artigos[item['id']] = artigo
            self.artigos.move_to_end(item['id'])
            self.leitor.mostrar(artigo, item, self.relacionadas(item))
            return
        if item.get('externo'):   # link do Google News: só abre com JavaScript
            self.leitor.falhou('Esta notícia veio do Google News, que só abre a matéria pelo site dele.')
            return
        self.leitor.carregando()

        def baixar():
            try:
                artigo = nucleo.ler_materia(item['link'])
                erro = None
            except Exception as e:
                artigo, erro = None, e
            GLib.idle_add(self.ao_artigo, vez, item, artigo, erro)
        self.executor.submit(baixar)

    def ao_artigo(self, vez, item, artigo, erro):
        if artigo:
            self.artigos[item['id']] = artigo
            while len(self.artigos) > MAX_ARTIGOS:
                self.artigos.popitem(last=False)
            if self.estado.salvo(item['id']):
                self.estado.guardar_artigo(item['id'], artigo)
        if vez != self.vez:
            return False
        if artigo and artigo['blocos']:
            self.leitor.mostrar(artigo, item, self.relacionadas(item))
        elif artigo:
            self.leitor.falhou('O site não deixou o texto à vista do modo leitura. Dá para ver a página aqui mesmo.')
        else:
            self.leitor.falhou(motivo_erro(erro))
        return False

    def relacionadas(self, item):
        todas = {i['id']: i for t in self.cfg['topicos'] for i in self.itens.get(t['id'], [])}
        todas.update(self.estado.semana)
        return nucleo.relacionadas(item, self.visiveis(list(todas.values())))

    def galeria(self, fotos, indice):
        if fotos:
            Galeria(self, fotos, indice).present()

    def exportar(self):
        """A matéria aberta vira um .md em Documentos/NONews (dá para abrir no WriteSome)."""
        artigo = self.artigos.get(self.atual['id']) if self.atual else None
        if not artigo:
            self.avisar('Abra uma matéria no modo leitura para exportar')
            return
        pasta = pasta_exportar()
        os.makedirs(pasta, exist_ok=True)
        caminho = os.path.join(pasta, nucleo.nome_arquivo(artigo.get('titulo') or self.atual['titulo']) + '.md')
        with open(caminho, 'w', encoding='utf-8') as f:
            f.write(nucleo.para_markdown(artigo, self.atual))
        self.avisar(f'Exportada para {os.path.basename(os.path.dirname(pasta))}/NONews', 'Abrir pasta',
                    'win.abrir-pasta')

    def alternar_foco(self):
        """Só o texto: esconde os tópicos e a lista, em tela cheia. F11 ou Esc volta."""
        self.foco = not self.foco
        if self.foco:
            self.lateral_antes = self.flap.get_reveal_flap()
            self.flap.set_reveal_flap(False)
            self.folha.set_visible_child(self.lado_leitor)
            self.fullscreen()
        else:
            self.flap.set_reveal_flap(self.lateral_antes)
            self.unfullscreen()
        self.painel.set_visible(not self.foco)
        self.painel.get_next_sibling().set_visible(not self.foco)   # o separador
        self.cab_leitor.set_show_end_title_buttons(not self.foco)

    def limpar_historico(self):
        self.estado.limpar_historico()
        if self.topico == HISTORICO:
            self.preencher()

    def ao_botao_salvar(self, botao):
        if getattr(self, 'mexendo_salvo', False) or not self.atual:
            return
        if botao.get_active() != self.estado.salvo(self.atual['id']):
            self.alternar_salvo()

    def alternar_salvo(self, item=None):
        item = item or self.atual
        if not item:
            return
        ficou = self.estado.alternar_salvo(item, self.artigos.get(item['id']))
        if item is self.atual:
            self.mexendo_salvo = True
            self.botao_salvar.set_active(ficou)
            self.mexendo_salvo = False
        self.redesenhar(item['id'])
        self.contar()
        self.avisar('Salva para ler depois' if ficou else 'Tirada dos salvos')
        if self.topico == SALVOS:
            self.preencher()

    def alternar_salvo_id(self, valor):
        chave = valor.get_string()
        item = next((i for i in self.itens_de(self.topico) if i['id'] == chave), None)
        if item:
            self.alternar_salvo(item)

    def alternar_lida(self, valor):
        chave = valor.get_string()
        self.estado.marcar([chave], not self.estado.lido(chave))
        self.redesenhar(chave)
        self.contar()

    def marcar_todas(self):
        chaves = [i['id'] for i in self.visiveis(self.itens_de(self.topico))]
        antes = [c for c in chaves if not self.estado.lido(c)]
        if not antes:
            return
        self.estado.marcar(antes)
        self.preencher()
        self.contar()
        self.desfazer_lidas = antes
        self.avisar(f'{len(antes)} marcadas como lidas', 'Desfazer', 'win.desfazer-lidas')

    def desfazer(self):
        self.estado.marcar(getattr(self, 'desfazer_lidas', []), False)
        self.preencher()
        self.contar()

    def bloquear(self, valor):
        fonte = valor.get_string()
        if fonte.lower() not in {b.lower() for b in self.cfg['bloqueados']}:
            self.cfg['bloqueados'].append(fonte)
            nucleo.salvar_config(self.cfg)
        self.preencher()
        self.contar()
        self.avisar(f'Notícias de {fonte} escondidas', 'Desfazer', 'win.desbloquear-ultima')

    def desbloquear_ultima(self):
        if self.cfg['bloqueados']:
            self.cfg['bloqueados'].pop()
            nucleo.salvar_config(self.cfg)
            self.preencher()
            self.contar()

    def copiar_link(self):
        if self.atual:
            artigo = self.artigos.get(self.atual['id']) or {}
            self.get_clipboard().set(artigo.get('original') or self.atual['link'])
            self.avisar('Link copiado')

    def abrir_web(self, url):
        """A página original numa janela própria (WebKit), para não depender do navegador."""
        try:
            subprocess.Popen([sys.executable, PAGINA, url], start_new_session=True)
        except OSError:
            Gtk.show_uri(self, url, Gdk.CURRENT_TIME)

    def esc(self):
        if self.foco:
            self.alternar_foco()
        elif self.barra_busca.get_search_mode():
            self.botao_busca.set_active(False)
        elif self.folha.get_folded() and self.folha.get_visible_child() is self.lado_leitor:
            self.folha.navigate(Adw.NavigationDirection.BACK)
        elif self.flap.get_folded() and self.flap.get_reveal_flap():
            self.flap.set_reveal_flap(False)

    # ----- busca
    def ao_busca(self, barra, _p):
        if not barra.get_search_mode():
            self.campo_busca.set_text('')
            self.preencher()

    def buscar_na_web(self):
        termo = self.campo_busca.get_text().strip()
        if not termo:
            return
        self.busca_web = termo
        self.itens[BUSCA] = []
        self.botao_busca.set_active(False)
        self.montar_lateral()
        self.escolher_topico(BUSCA)

    def ao_nao_lidas(self, acao, _v):
        self.so_nao_lidas = not acao.get_state().get_boolean()
        acao.set_state(GLib.Variant('b', self.so_nao_lidas))
        self.preencher(rolar=True)

    # ----- atualização
    def topico_cfg(self, chave):
        if chave == BUSCA:
            return {'id': BUSCA, 'nome': self.busca_web, 'termos': [self.busca_web], 'feeds': []}
        return next((t for t in self.cfg['topicos'] if t['id'] == chave), None)

    def atualizar(self, chaves=None, forcar=False):
        """Baixa os tópicos em paralelo; cada um aparece assim que chega."""
        if chaves is None:
            if self.topico in (TUDO, SALVOS):
                chaves = [t['id'] for t in self.cfg['topicos']]
            else:
                chaves = [self.topico]
        regiao = self.cfg['regiao']
        for chave in chaves:
            topico = self.topico_cfg(chave)
            if not topico or chave in self.baixando or not (topico['termos'] or topico['feeds']):
                continue
            self.baixando.add(chave)
            self.executor.submit(self.baixar_topico, dict(topico), regiao)
        self.botao_atualizar.set_sensitive(not self.baixando)
        if self.topico in chaves and not self.itens_de(self.topico):
            self.preencher()
        self.legenda()

    def baixar_topico(self, topico, regiao):
        try:
            itens, erros = nucleo.buscar_topico(topico, regiao)
        except Exception:   # nunca deixa o tópico preso em "Atualizando…"
            itens, erros = [], 1
        GLib.idle_add(self.ao_topico, topico['id'], itens, erros)

    def ao_topico(self, chave, itens, erros):
        self.baixando.discard(chave)
        if itens or chave not in self.itens:
            antes = {i['id'] for i in self.itens.get(chave, [])}
            if antes:
                self.alertar([i for i in itens if i['id'] not in antes])
            self.itens[chave] = itens
            self.estado.guardar_semana(itens)
            self.impacto = None
            self.atualizado[chave] = time.time()
            if chave != BUSCA:
                self.executor.submit(self.estado.gravar_topico, chave, itens)
        elif erros:
            self.avisar('Sem conexão: mostrando as notícias guardadas')
        if self.topico == chave or (self.topico == TUDO and chave != BUSCA):
            self.preencher()
        self.contar()
        self.botao_atualizar.set_sensitive(not self.baixando)
        if not self.baixando:
            self.legenda()
            self.estado.salvar_extras()
        return False

    def alertar(self, novas):
        """Notificação quando chega manchete com uma das palavras de alerta (só com o app aberto)."""
        palavras = [(p, nucleo.palavras(p) or {p.lower()}) for p in self.cfg.get('alertas', [])]
        if not palavras:
            return
        enviadas = 0
        for item in novas:
            titulo = nucleo.palavras(item['titulo'])
            for p, raiz in palavras:
                if raiz <= titulo or p.lower() in item['titulo'].lower():
                    n = Gio.Notification.new(f'{p} · {item["fonte"]}')
                    n.set_body(item['titulo'])
                    n.set_default_action_and_target_value('app.abrir-noticia', GLib.Variant('s', item['id']))
                    self.get_application().send_notification(f'alerta-{item["id"]}', n)
                    enviadas += 1
                    break
            if enviadas >= MAX_ALERTAS:
                break

    def abrir_por_id(self, chave):
        todas = {i['id']: i for t in self.cfg['topicos'] for i in self.itens.get(t['id'], [])}
        if chave in todas:
            self.abrir(todas[chave])
        self.present()

    def atualizar_velhos(self):
        """Ao abrir: só baixa de novo o que passou do intervalo (ou tudo, se for manual e nunca baixou)."""
        intervalo = (self.cfg['intervalo'] or 30) * 60
        agora = time.time()
        velhos = [t['id'] for t in self.cfg['topicos'] if agora - self.atualizado.get(t['id'], 0) > intervalo]
        if velhos and (self.cfg['intervalo'] or not any(self.itens.values())):
            self.atualizar(velhos)
        return False

    def programar(self):
        """Atualiza sozinho só enquanto a janela está aberta: fechou, acabou."""
        if self.relogio:
            GLib.source_remove(self.relogio)
            self.relogio = None
        if self.cfg['intervalo']:
            self.relogio = GLib.timeout_add_seconds(self.cfg['intervalo'] * 60, self.ao_relogio)

    def ao_relogio(self):
        self.atualizar([t['id'] for t in self.cfg['topicos']])
        return True

    # ----- preferências, sobre, avisos
    def preferencias(self, novo=False):
        janela = Preferencias(self, novo)
        janela.present()

    def aplicar_preferencias(self, mudados):
        nucleo.salvar_config(self.cfg)
        self.estado.limpar_cache({t['id'] for t in self.cfg['topicos']})
        for t in self.cfg['topicos']:
            if t['id'] not in self.itens:
                self.itens[t['id']], self.atualizado[t['id']] = self.estado.ler_topico(t['id'])
        if not self.existe(self.topico):
            self.topico = TUDO
        self.montar_lateral()
        self.preencher()
        self.programar()
        if mudados:
            self.atualizar(list(mudados))

    def sobre(self):
        Adw.AboutWindow(transient_for=self, modal=True, application_name='NONews', version=VERSAO,
                        application_icon=APP_ID, developer_name='Aaron & Claude',
                        comments='Notícias dos tópicos que você escolhe, lidas dentro do app, sem anúncios.',
                        license_type=Gtk.License.MIT_X11,
                        website='https://github.com/aaroncrvl/NONews').present()

    def avisar(self, texto, botao=None, acao=None):
        toast = Adw.Toast(title=texto, timeout=3)
        if botao:
            toast.set_button_label(botao)
            toast.set_action_name(acao)
        self.toasts.add_toast(toast)

    def ao_fechar(self, *_):
        largura, altura = self.get_default_size()
        self.cfg['janela'] = [largura, altura]
        self.cfg['lateral'] = self.botao_lateral.get_active()
        nucleo.salvar_config(self.cfg)
        self.estado.salvar_lidos()
        self.estado.salvar_extras()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.imagens.executor.shutdown(wait=False, cancel_futures=True)
        return False

    def salvar_e_sair(self):
        self.ao_fechar()
        self.get_application().quit()
        return False


def motivo_erro(erro):
    texto = str(erro)
    if '403' in texto or '401' in texto:
        return 'O site recusou o acesso do modo leitura. Dá para ver a página aqui mesmo.'
    if 'timed out' in texto or 'urlopen' in texto or 'Name or service' in texto:
        return 'Sem resposta do site. Confira a conexão e tente de novo.'
    return 'O site respondeu de um jeito que o modo leitura não entendeu.'


def pasta_exportar():
    documentos = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS) or os.path.expanduser('~')
    return os.path.join(documentos, 'NONews')


def css_amostras():
    """Bolinhas do popover de Aparência, uma classe por tema e por cor."""
    linhas = [f'.amostra-tema-{k} {{ background: {v}; }}' for k, v in AMOSTRAS_TEMA.items()]
    linhas += [f'.amostra-cor-{k} {{ background: {v}; }}' for k, (_, v) in DESTAQUES.items()]
    return '\n'.join(linhas)


def iniciar_com_sistema(ligar, arquivo=AUTOSTART):
    if ligar:
        os.makedirs(os.path.dirname(arquivo), exist_ok=True)
        with open(arquivo, 'w') as f:
            f.write(f'[Desktop Entry]\nType=Application\nName=NONews\n'
                    f'Exec=python3 {os.path.abspath(__file__)}\n'
                    f'Icon={APP_ID}\nX-GNOME-Autostart-enabled=true\nNoDisplay=true\n')
    elif os.path.exists(arquivo):
        os.remove(arquivo)


def janela_atalhos():
    grupos = [('Notícias', [('j', 'Próxima'), ('k', 'Anterior'), ('s', 'Salvar ou tirar dos salvos'),
                            ('m', 'Marcar como lida ou não lida'), ('o', 'Ver a página original'),
                            ('v', 'Abrir no navegador'), ('&lt;Control&gt;l', 'Copiar o link'),
                            ('&lt;Control&gt;e', 'Exportar para Markdown')]),
              ('Leitura', [('space', 'Descer a página'), ('&lt;Shift&gt;space', 'Subir a página'),
                           ('&lt;Control&gt;plus', 'Aumentar a letra'), ('&lt;Control&gt;minus', 'Diminuir a letra'),
                           ('F11', 'Modo foco')]),
              ('Geral', [('F5', 'Atualizar'), ('&lt;Control&gt;f', 'Buscar'), ('F9', 'Mostrar os tópicos'),
                         ('&lt;Control&gt;n', 'Novo tópico'), ('&lt;Control&gt;comma', 'Preferências'),
                         ('&lt;Control&gt;&lt;Shift&gt;a', 'Aparência'),
                         ('Escape', 'Voltar'), ('&lt;Control&gt;q', 'Sair')])]
    xml = ['<interface><object class="GtkShortcutsWindow" id="atalhos"><property name="modal">1</property>'
           '<child><object class="GtkShortcutsSection"><property name="section-name">nonews</property>']
    for titulo, itens in grupos:
        xml.append(f'<child><object class="GtkShortcutsGroup"><property name="title">{titulo}</property>')
        for tecla, nome in itens:
            xml.append(f'<child><object class="GtkShortcutsShortcut"><property name="accelerator">{tecla}</property>'
                       f'<property name="title">{nome}</property></object></child>')
        xml.append('</object></child>')
    xml.append('</object></child></object></interface>')
    return Gtk.Builder.new_from_string(''.join(xml), -1).get_object('atalhos')

# endregion


# region Preferências

def separar(texto):
    return [p.strip() for p in texto.replace('\n', ',').split(',') if p.strip()]


class Preferencias(Adw.PreferencesWindow):
    """Tópicos (nome, palavras-chave, feeds) e o geral. Aplica tudo ao fechar."""

    def __init__(self, janela, novo=False):
        super().__init__(transient_for=janela, modal=True, title='Preferências', search_enabled=False,
                         default_width=620, default_height=680)
        self.janela = janela
        self.cfg = janela.cfg
        self.antes = {t['id']: (tuple(t['termos']), tuple(t['feeds'])) for t in self.cfg['topicos']}
        self.regiao_antes = self.cfg['regiao']
        self.linhas = []

        pagina = Adw.PreferencesPage(title='Tópicos', icon_name='view-list-bullet-symbolic')
        self.grupo = Adw.PreferencesGroup(
            title='Seus tópicos',
            description='Cada palavra-chave vira uma busca de notícias recentes; os feeds RSS entram direto. '
                        'Separe vários por vírgula.')
        botao = Gtk.Button(icon_name='list-add-symbolic', css_classes=['flat'], tooltip_text='Novo tópico')
        botao.connect('clicked', lambda *_: self.novo())
        self.grupo.set_header_suffix(botao)
        pagina.add(self.grupo)
        for t in self.cfg['topicos']:
            self.linha_topico(dict(t))
        g = Adw.PreferencesGroup(title='Importar e exportar feeds',
                                 description='OPML é o formato que os leitores de RSS usam para trocar listas de feeds')
        for titulo, rotulo, funcao in (('Importar OPML', 'Importar', self.importar_opml),
                                       ('Exportar OPML', 'Exportar', self.exportar_opml)):
            linha = Adw.ActionRow(title=titulo)
            b = Gtk.Button(label=rotulo, valign=Gtk.Align.CENTER)
            b.connect('clicked', lambda *_a, f=funcao: f())
            linha.add_suffix(b)
            g.add(linha)
        pagina.add(g)
        self.add(pagina)

        geral = Adw.PreferencesPage(title='Geral', icon_name='emblem-system-symbolic')
        g = Adw.PreferencesGroup(title='Notícias')
        self.regiao = Adw.ComboRow(title='Região das buscas', subtitle='Idioma e país das palavras-chave',
                                   model=Gtk.StringList.new([v[0] for v in nucleo.REGIOES.values()]))
        self.regiao.set_selected(list(nucleo.REGIOES).index(self.cfg['regiao']))
        g.add(self.regiao)
        self.intervalo = Adw.ComboRow(title='Atualizar sozinho', subtitle='Só enquanto o NONews está aberto',
                                      model=Gtk.StringList.new([n for _, n in INTERVALOS]))
        self.intervalo.set_selected(next((i for i, (m, _) in enumerate(INTERVALOS) if m == self.cfg['intervalo']), 2))
        g.add(self.intervalo)
        linha = Adw.ActionRow(title='Mostrar imagens', subtitle='Desligado, gasta menos internet e memória')
        self.imagens = Gtk.Switch(active=self.cfg['imagens'], valign=Gtk.Align.CENTER)
        linha.add_suffix(self.imagens)
        linha.set_activatable_widget(self.imagens)
        g.add(linha)
        geral.add(g)

        g = Adw.PreferencesGroup(title='Alertas',
                                 description='Avisa com uma notificação quando chega manchete com uma destas palavras '
                                             '(enquanto o NONews está aberto)')
        self.alertas = Adw.EntryRow(title='Palavras de alerta, separadas por vírgula',
                                    text=', '.join(self.cfg.get('alertas', [])))
        g.add(self.alertas)
        geral.add(g)

        self.grupo_bloqueados = Adw.PreferencesGroup(
            title='Fontes escondidas',
            description='Esconda uma fonte pelo menu do botão direito numa notícia')
        geral.add(self.grupo_bloqueados)
        self.montar_bloqueados()

        g = Adw.PreferencesGroup(title='Armazenamento')
        linha = Adw.ActionRow(title='Limpar o cache', subtitle=self.tamanho_cache())
        limpar = Gtk.Button(label='Limpar', valign=Gtk.Align.CENTER)
        limpar.connect('clicked', lambda b: self.limpar_cache(linha))
        linha.add_suffix(limpar)
        g.add(linha)
        geral.add(g)
        self.add(geral)
        self.connect('close-request', self.ao_fechar)
        if novo:
            GLib.idle_add(self.novo)

    def linha_topico(self, t, expandida=False):
        e = Adw.ExpanderRow(title=GLib.markup_escape_text(t['nome']), subtitle=self.resumo(t), expanded=expandida)
        e.prefix = Gtk.Image(icon_name=t.get('icone', 'view-list-bullet-symbolic'))
        e.add_prefix(e.prefix)
        e.topico = t
        e.nome = Adw.EntryRow(title='Nome', text=t['nome'])
        e.termos = Adw.EntryRow(title='Palavras-chave', text=', '.join(t['termos']))
        e.feeds = Adw.EntryRow(title='Feeds RSS', text=', '.join(t['feeds']))
        for campo in (e.nome, e.termos, e.feeds):
            campo.connect('changed', lambda *_a, x=e: self.ao_editar(x))
            e.add_row(campo)
        acoes = Adw.ActionRow()
        for icone, dica, funcao in (('go-up-symbolic', 'Subir', lambda *_: self.mover(e, -1)),
                                    ('go-down-symbolic', 'Descer', lambda *_: self.mover(e, 1))):
            b = Gtk.Button(icon_name=icone, tooltip_text=dica, valign=Gtk.Align.CENTER, css_classes=['flat'])
            b.connect('clicked', funcao)
            acoes.add_prefix(b)
        apagar = Gtk.Button(label='Apagar tópico', valign=Gtk.Align.CENTER, css_classes=['destructive-action'])
        apagar.connect('clicked', lambda *_: self.apagar(e))
        acoes.add_suffix(apagar)
        e.add_row(acoes)
        self.grupo.add(e)
        self.linhas.append(e)
        return e

    def resumo(self, t):
        partes = []
        if t['termos']:
            partes.append(f'{len(t["termos"])} palavra{"s" if len(t["termos"]) > 1 else ""}-chave')
        if t['feeds']:
            partes.append(f'{len(t["feeds"])} feed{"s" if len(t["feeds"]) > 1 else ""}')
        return ' · '.join(partes) or 'Sem fontes ainda'

    def ao_editar(self, e):
        t = e.topico
        t['nome'] = e.nome.get_text().strip() or 'Sem nome'
        t['termos'] = separar(e.termos.get_text())
        t['feeds'] = [f for f in separar(e.feeds.get_text().replace(' ', ',')) if f.startswith('http')]
        e.set_title(GLib.markup_escape_text(t['nome']))
        e.set_subtitle(self.resumo(t))

    def novo(self):
        t = {'id': nucleo.novo_id('novo', {x.topico['id'] for x in self.linhas}), 'nome': 'Novo tópico',
             'icone': 'view-list-bullet-symbolic', 'termos': [], 'feeds': []}
        e = self.linha_topico(t, expandida=True)
        e.nome.grab_focus()
        return False

    def mover(self, e, passo):
        i = self.linhas.index(e)
        j = i + passo
        if not 0 <= j < len(self.linhas):
            return
        self.linhas[i], self.linhas[j] = self.linhas[j], self.linhas[i]
        for x in self.linhas:   # o PreferencesGroup não reordena: tira e põe na ordem nova
            self.grupo.remove(x)
        for x in self.linhas:
            self.grupo.add(x)

    def apagar(self, e):
        self.linhas.remove(e)
        self.grupo.remove(e)
        toast = Adw.Toast(title=f'“{e.topico["nome"]}” apagado', button_label='Desfazer', timeout=5)
        toast.connect('button-clicked', lambda *_: (self.linhas.append(e), self.grupo.add(e)))
        self.add_toast(toast)

    def escolher_arquivo(self, titulo, salvar, pronto, nome=''):
        dialogo = Gtk.FileChooserNative(title=titulo, transient_for=self, modal=True,
                                        action=Gtk.FileChooserAction.SAVE if salvar else Gtk.FileChooserAction.OPEN)
        filtro = Gtk.FileFilter(name='OPML')
        filtro.add_pattern('*.opml')
        filtro.add_pattern('*.xml')
        dialogo.add_filter(filtro)
        if nome:
            dialogo.set_current_name(nome)

        def resposta(d, r):
            if r == Gtk.ResponseType.ACCEPT and d.get_file():
                pronto(d.get_file().get_path())
            d.destroy()
        dialogo.connect('response', resposta)
        dialogo.show()
        self.dialogo = dialogo   # segura a referência até a resposta

    def importar_opml(self):
        def pronto(caminho):
            try:
                with open(caminho, 'rb') as f:
                    feeds = nucleo.ler_opml(f.read())
            except OSError:
                feeds = []
            if not feeds:
                self.add_toast(Adw.Toast(title='Nenhum feed encontrado nesse arquivo'))
                return
            por_categoria = collections.defaultdict(list)
            for categoria, _titulo, url in feeds:
                por_categoria[categoria or 'Importados'].append(url)
            ids = {x.topico['id'] for x in self.linhas}
            for nome, urls in por_categoria.items():
                chave = nucleo.novo_id(nome, ids)
                ids.add(chave)
                self.linha_topico({'id': chave, 'nome': nome, 'icone': 'view-list-bullet-symbolic', 'termos': [],
                                   'feeds': urls})
            self.add_toast(Adw.Toast(title=f'{len(feeds)} feeds em {len(por_categoria)} tópicos'))
        self.escolher_arquivo('Importar OPML', False, pronto)

    def exportar_opml(self):
        def pronto(caminho):
            topicos = [x.topico for x in self.linhas]
            with open(caminho, 'w', encoding='utf-8') as f:
                f.write(nucleo.gerar_opml(topicos))
            self.add_toast(Adw.Toast(title=f'Feeds exportados para {os.path.basename(caminho)}'))
        self.escolher_arquivo('Exportar OPML', True, pronto, 'nonews.opml')

    def montar_bloqueados(self):
        if hasattr(self, 'linhas_bloqueados'):
            for linha in self.linhas_bloqueados:
                self.grupo_bloqueados.remove(linha)
        self.linhas_bloqueados = []
        for fonte in self.cfg['bloqueados']:
            linha = Adw.ActionRow(title=GLib.markup_escape_text(fonte))
            b = Gtk.Button(icon_name='edit-delete-symbolic', valign=Gtk.Align.CENTER, css_classes=['flat'],
                           tooltip_text='Voltar a mostrar')
            b.connect('clicked', lambda _b, f=fonte: self.desbloquear(f))
            linha.add_suffix(b)
            self.grupo_bloqueados.add(linha)
            self.linhas_bloqueados.append(linha)
        if not self.cfg['bloqueados']:
            linha = Adw.ActionRow(title='Nenhuma', css_classes=['dim-label'])
            self.grupo_bloqueados.add(linha)
            self.linhas_bloqueados.append(linha)

    def desbloquear(self, fonte):
        self.cfg['bloqueados'].remove(fonte)
        self.montar_bloqueados()

    def tamanho_cache(self):
        total = 0
        for raiz, _, arquivos in os.walk(nucleo.CACHE):
            total += sum(os.path.getsize(os.path.join(raiz, a)) for a in arquivos)
        return f'{total / 1048576:.1f} MB em imagens e notícias guardadas'.replace('.', ',')

    def limpar_cache(self, linha):
        self.janela.estado.limpar_cache(set(), limite_imagens=0)
        linha.set_subtitle(self.tamanho_cache())

    def ao_fechar(self, *_):
        topicos, ids = [], set()
        for e in self.linhas:
            t = e.topico
            if t['id'] in ids or (not t['termos'] and not t['feeds'] and t['nome'] in ('Novo tópico', 'Sem nome')):
                continue   # tópico novo que ficou em branco não vira tópico
            ids.add(t['id'])
            topicos.append(t)
        self.cfg['topicos'] = topicos
        self.cfg['regiao'] = list(nucleo.REGIOES)[self.regiao.get_selected()]
        self.cfg['intervalo'] = INTERVALOS[self.intervalo.get_selected()][0]
        imagens_mudou = self.cfg['imagens'] != self.imagens.get_active()
        self.cfg['imagens'] = self.imagens.get_active()
        self.cfg['alertas'] = separar(self.alertas.get_text())
        mudados = {t['id'] for t in topicos if self.antes.get(t['id']) != (tuple(t['termos']), tuple(t['feeds']))}
        if self.cfg['regiao'] != self.regiao_antes:
            mudados |= {t['id'] for t in topicos if t['termos']}
        for chave in mudados:   # fontes novas: o que estava guardado não vale mais
            self.janela.itens[chave] = []
        self.janela.aplicar_preferencias(mudados)
        if imagens_mudou:
            self.janela.preencher()
        return False

# endregion


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        acao = Gio.SimpleAction.new('abrir-noticia', GLib.VariantType('s'))
        acao.connect('activate', lambda _a, v: self.get_active_window() and
                     self.get_active_window().abrir_por_id(v.get_string()))
        self.add_action(acao)

    def do_activate(self):
        janela = self.get_active_window()
        if janela is None:
            provedor = Gtk.CssProvider()
            provedor.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), provedor, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            janela = Janela(self)
            for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, janela.salvar_e_sair)
        janela.present()

    def do_command_line(self, linha):
        """nonews.py --abrir <id>: abre direto a notícia (é o que a extensão da barra do GNOME chama)."""
        args = linha.get_arguments()[1:]
        self.activate()
        if len(args) >= 2 and args[0] == '--abrir':
            self.get_active_window().abrir_por_id(args[1])
        return 0


if __name__ == '__main__':
    sys.exit(App().run(sys.argv))
