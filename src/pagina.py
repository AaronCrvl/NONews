#!/usr/bin/env python3
"""Página original de uma notícia, dentro do NONews: WebKit numa janela simples, com bloqueio de anúncios.
É um processo separado (o WebKit para GTK 4 não está no Debian 12) e só existe enquanto tem janela aberta."""
import os
import sys

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('WebKit2', '4.1')
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, WebKit2  # noqa: E402

APP_ID = 'io.github.aaroncrvl.NONews.Pagina'
GLib.set_prgname('io.github.aaroncrvl.NONews')   # agrupa com o NONews na dock
CACHE = os.path.expanduser('~/.cache/nonews/web')
FILTROS = os.path.expanduser('~/.cache/nonews/filtros')
# domínios de anúncio e rastreio mais comuns nos portais brasileiros
BLOQUEADOS = ['doubleclick.net', 'googlesyndication.com', 'googleadservices.com', 'adservice.google.com',
              'google-analytics.com', 'googletagmanager.com', 'googletagservices.com', 'amazon-adsystem.com',
              'taboola.com', 'outbrain.com', 'criteo.com', 'criteo.net', 'adnxs.com', 'rubiconproject.com',
              'pubmatic.com', 'scorecardresearch.com', 'facebook.net', 'hotjar.com', 'smartadserver.com',
              'teads.tv', 'navdmp.com', 'chartbeat.com', 'onesignal.com', 'pushnews.com.br', 'spotx.tv',
              'moatads.com', 'quantserve.com', 'adsrvr.org', 'openx.net', 'yieldmo.com', 'ads-twitter.com']
REGRAS = '[' + ','.join(
    '{"trigger":{"url-filter":"^[^:]+://([^/]+\\\\.)?%s[:/]"},"action":{"type":"block"}}' % d.replace('.', '\\\\.')
    for d in BLOQUEADOS) + ',{"trigger":{"url-filter":".*","if-domain":["*msn.com"]},' \
    '"action":{"type":"css-display-none","selector":".consent-banner,#onetrust-banner-sdk"}}]'
ZOOM_PASSO = 0.1


class Janela(Gtk.ApplicationWindow):
    def __init__(self, app, contexto, filtro):
        super().__init__(application=app, title='NONews')
        self.set_default_size(1100, 800)
        self.set_icon_name('io.github.aaroncrvl.NONews')
        cab = Gtk.HeaderBar(show_close_button=True)
        self.titulo = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=60)
        self.titulo.get_style_context().add_class('title')
        self.endereco = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=70)
        self.endereco.get_style_context().add_class('subtitle')
        self.endereco.get_style_context().add_class('dim-label')
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        caixa.add(self.titulo)
        caixa.add(self.endereco)
        cab.set_custom_title(caixa)
        navegacao = Gtk.Box()
        navegacao.get_style_context().add_class('linked')
        self.voltar = self.botao('go-previous-symbolic', 'Voltar (Alt+←)', lambda *_: self.web.go_back())
        self.avancar = self.botao('go-next-symbolic', 'Avançar (Alt+→)', lambda *_: self.web.go_forward())
        navegacao.add(self.voltar)
        navegacao.add(self.avancar)
        cab.pack_start(navegacao)
        self.recarregar = self.botao('view-refresh-symbolic', 'Recarregar (F5)', self.ao_recarregar)
        cab.pack_start(self.recarregar)
        cab.pack_end(self.botao('web-browser-symbolic', 'Abrir no navegador', self.no_navegador))
        cab.pack_end(self.botao('edit-copy-symbolic', 'Copiar o link (Ctrl+L)', self.copiar))
        self.set_titlebar(cab)

        self.web = WebKit2.WebView(web_context=contexto, user_content_manager=WebKit2.UserContentManager())
        if filtro:
            self.web.get_user_content_manager().add_filter(filtro)
        ajustes = self.web.get_settings()
        ajustes.set_enable_developer_extras(False)
        ajustes.set_enable_back_forward_navigation_gestures(True)
        ajustes.set_enable_smooth_scrolling(True)
        ajustes.set_javascript_can_open_windows_automatically(False)   # nada de pop-up
        ajustes.set_media_playback_requires_user_gesture(True)         # nada de vídeo tocando sozinho
        ajustes.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.NEVER)
        self.web.connect('notify::title', lambda w, _p: self.titulo.set_label(w.get_title() or 'Carregando…'))
        self.web.connect('notify::uri', lambda w, _p: self.endereco.set_label(w.get_uri() or ''))
        self.web.connect('load-changed', self.ao_carregar)
        self.web.connect('create', self.ao_criar)   # link para nova aba abre aqui mesmo
        self.web.connect('decide-policy', self.ao_decidir)
        self.progresso = Gtk.ProgressBar(valign=Gtk.Align.START)
        self.progresso.get_style_context().add_class('osd')
        self.web.connect('notify::estimated-load-progress', self.ao_progresso)
        sobre = Gtk.Overlay()
        sobre.add(self.web)
        sobre.add_overlay(self.progresso)
        self.add(sobre)

        teclas = Gtk.AccelGroup()
        for tecla, funcao in (('F5', self.ao_recarregar), ('<Control>r', self.ao_recarregar),
                              ('<Control>l', self.copiar), ('<Control>w', lambda *_: self.close()),
                              ('Escape', lambda *_: self.web.stop_loading()),
                              ('<Alt>Left', lambda *_: self.web.go_back()),
                              ('<Alt>Right', lambda *_: self.web.go_forward()),
                              ('<Control>plus', lambda *_: self.zoom(ZOOM_PASSO)),
                              ('<Control>equal', lambda *_: self.zoom(ZOOM_PASSO)),
                              ('<Control>minus', lambda *_: self.zoom(-ZOOM_PASSO)),
                              ('<Control>0', lambda *_: self.web.set_zoom_level(1))):
            chave, mod = Gtk.accelerator_parse(tecla)
            teclas.connect(chave, mod, 0, lambda *_a, f=funcao: f() or True)
        self.add_accel_group(teclas)
        self.show_all()

    def botao(self, icone, dica, funcao):
        b = Gtk.Button.new_from_icon_name(icone, Gtk.IconSize.BUTTON)
        b.set_tooltip_text(dica)
        b.connect('clicked', funcao)
        return b

    def abrir(self, url):
        self.endereco.set_label(url)
        self.titulo.set_label('Carregando…')
        self.web.load_uri(url)

    def zoom(self, passo):
        self.web.set_zoom_level(max(0.5, min(2.5, self.web.get_zoom_level() + passo)))

    def ao_carregar(self, web, evento):
        self.voltar.set_sensitive(web.can_go_back())
        self.avancar.set_sensitive(web.can_go_forward())
        carregando = evento != WebKit2.LoadEvent.FINISHED
        self.recarregar.get_child().set_from_icon_name(
            'process-stop-symbolic' if carregando else 'view-refresh-symbolic', Gtk.IconSize.BUTTON)

    def ao_progresso(self, web, _p):
        valor = web.get_estimated_load_progress()
        self.progresso.set_fraction(valor)
        self.progresso.set_visible(valor < 1)

    def ao_recarregar(self, *_):
        if self.web.is_loading():
            self.web.stop_loading()
        else:
            self.web.reload()

    def ao_criar(self, web, acao):
        pedido = acao.get_request()
        if pedido and pedido.get_uri():
            web.load_uri(pedido.get_uri())
        return None

    def ao_decidir(self, web, decisao, tipo):
        """Arquivo para baixar ou link que não é da web (mailto, whatsapp…): passa para o sistema."""
        if tipo == WebKit2.PolicyDecisionType.RESPONSE and not decisao.is_mime_type_supported():
            uri = decisao.get_request().get_uri()
            decisao.ignore()
            Gtk.show_uri_on_window(self, uri, Gdk.CURRENT_TIME)
            return True
        if tipo == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decisao.get_navigation_action().get_request().get_uri() or ''
            if not uri.startswith(('http:', 'https:', 'about:', 'data:', 'blob:')):
                decisao.ignore()
                try:
                    Gtk.show_uri_on_window(self, uri, Gdk.CURRENT_TIME)
                except GLib.Error:
                    pass
                return True
        return False

    def no_navegador(self, *_):
        Gtk.show_uri_on_window(self, self.web.get_uri(), Gdk.CURRENT_TIME)

    def copiar(self, *_):
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(self.web.get_uri() or '', -1)


class App(Gtk.Application):
    """Uma instância só: abrir outra página cria outra janela no mesmo processo (e no mesmo WebKit)."""

    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.contexto = None
        self.filtro = None
        self.pendentes = []

    def do_startup(self):
        Gtk.Application.do_startup(self)
        Gtk.Settings.get_default().set_property('gtk-application-prefer-dark-theme', escuro())
        dados = WebKit2.WebsiteDataManager(base_cache_directory=CACHE, base_data_directory=CACHE)
        self.contexto = WebKit2.WebContext.new_with_website_data_manager(dados)
        self.contexto.set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)   # cache pequeno: é só para ler
        self.contexto.get_cookie_manager().set_accept_policy(WebKit2.CookieAcceptPolicy.NO_THIRD_PARTY)
        os.makedirs(FILTROS, exist_ok=True)
        self.hold()   # espera o filtro compilar antes de abrir as janelas
        loja = WebKit2.UserContentFilterStore.new(FILTROS)
        loja.save('anuncios', GLib.Bytes.new(REGRAS.encode()), None, self.ao_filtro, loja)

    def ao_filtro(self, loja, resultado, _dados):
        try:
            self.filtro = loja.save_finish(resultado)
        except GLib.Error as e:   # sem filtro a página abre do mesmo jeito
            print('NONews: filtro de anúncios não compilou:', e.message, file=sys.stderr)
        for url in self.pendentes:
            Janela(self, self.contexto, self.filtro).abrir(url)
        self.pendentes = None
        self.release()

    def abrir(self, url):
        if self.pendentes is not None:
            self.pendentes.append(url)
        else:
            janela = Janela(self, self.contexto, self.filtro)
            janela.abrir(url)
            janela.present()

    def do_open(self, arquivos, _n, _dica):
        for f in arquivos:
            self.abrir(f.get_uri())

    def do_activate(self):
        if not self.get_windows() and self.pendentes is not None and not self.pendentes:
            self.abrir('about:blank')


def escuro():
    """Segue o tema escuro do GNOME, como o NONews."""
    try:
        return Gio.Settings.new('org.gnome.desktop.interface').get_string('color-scheme') == 'prefer-dark'
    except GLib.Error:
        return False


if __name__ == '__main__':
    sys.exit(App().run(sys.argv))
