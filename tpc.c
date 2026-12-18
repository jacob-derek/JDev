/* TooPrettyComposer (TPC) - prototipo minimo
 * Sem sombra, sem blur. So: redireciona as janelas (XComposite), desenha tudo
 * na janela overlay com XRender aplicando semitransparencia.
 * Uso: ./tpc [opacidade 0.0-1.0]   (padrao 0.88)
 */
#include <X11/Xlib.h>
#include <X11/Xatom.h>
#include <X11/extensions/Xrender.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/select.h>

/* libXcomposite sem header de desenvolvimento: declaramos o que usamos */
#define CompositeRedirectManual 1
extern void XCompositeRedirectSubwindows(Display *, Window, int);
extern Window XCompositeGetOverlayWindow(Display *, Window);
extern void XCompositeReleaseOverlayWindow(Display *, Window);
extern Pixmap XCompositeNameWindowPixmap(Display *, Window);
/* libXfixes: regiao de entrada vazia no overlay, pra clique atravessar */
typedef unsigned long XserverRegion;
extern XserverRegion XFixesCreateRegion(Display *, void *, int);
extern void XFixesSetWindowShapeRegion(Display *, Window, int, int, int, XserverRegion);
extern void XFixesDestroyRegion(Display *, XserverRegion);
/* libXext Shape: respeitar o recorte da janela (cortina/passarinhos do jbirds) */
extern XRectangle *XShapeGetRectangles(Display *, Window, int, int *, int *);
#define ShapeInput 2
/* libXdamage: avisa quando o conteudo de uma janela muda (digitar, rolar, video) */
typedef unsigned long Damage;
extern int XDamageQueryExtension(Display *, int *, int *);
extern Damage XDamageCreate(Display *, Window, int);
extern void XDamageSubtract(Display *, Damage, unsigned long, unsigned long);
#define DamageReportNonEmpty 1
typedef struct {
    int type; unsigned long serial; int send_event; Display *display;
    Damage damage; Window drawable; XRectangle area; XRectangle geometry;
} XDamageNotifyEvent;

static Display *d;
static int ignorar_erro(Display *disp, XErrorEvent *e) { (void)disp; (void)e; return 0; }
static Window raiz, overlay;
static Picture pic_overlay, pic_fundo;
static Pixmap fundo_pm;
static int dano_evento = -1;
static struct { Window w; struct timespec nasceu; } nascimentos[256];
static int n_nasc = 0;
static double idade_janela(Window w) {
    struct timespec agora; clock_gettime(CLOCK_MONOTONIC, &agora);
    for (int k = 0; k < n_nasc; k++) if (nascimentos[k].w == w)
        return (agora.tv_sec - nascimentos[k].nasceu.tv_sec) +
               (agora.tv_nsec - nascimentos[k].nasceu.tv_nsec) / 1e9;
    if (n_nasc < 256) { nascimentos[n_nasc].w = w; nascimentos[n_nasc].nasceu = agora; n_nasc++; }
    return 0;
}
static Window vigiadas[1024]; static int n_vigiadas = 0;
static struct { int w, h; Pixmap pm; Picture pic; } mascaras[16];
static int n_mascaras = 0;
static double opacidade = 0.88;

static Picture formato_alpha(void) {
    XWindowAttributes at;
    XGetWindowAttributes(d, overlay, &at);
    return XRenderCreatePicture(d, overlay, XRenderFindVisualFormat(d, at.visual), 0, NULL);
}

static Picture mascara_redonda(int W, int H) {
    for (int k = 0; k < n_mascaras; k++)
        if (mascaras[k].w == W && mascaras[k].h == H) return mascaras[k].pic;
    int R = 25; if (R > W / 2) R = W / 2; if (R > H / 2) R = H / 2;
    Pixmap mp = XCreatePixmap(d, overlay, W, H, 8);
    GC gc = XCreateGC(d, mp, 0, NULL);
    XSetForeground(d, gc, 0); XFillRectangle(d, mp, gc, 0, 0, W, H);
    XSetForeground(d, gc, (unsigned long)(opacidade * 255));
    XFillRectangle(d, mp, gc, R, 0, W - 2 * R, H);
    XFillRectangle(d, mp, gc, 0, R, W, H - 2 * R);
    int cantos[4][2] = {{0,0},{W-2*R,0},{0,H-2*R},{W-2*R,H-2*R}};
    for (int c = 0; c < 4; c++)
        XFillArc(d, mp, gc, cantos[c][0], cantos[c][1], 2 * R, 2 * R, 0, 360 * 64);
    XFreeGC(d, gc);
    XRenderPictFormat tpl; memset(&tpl, 0, sizeof tpl);
    tpl.type = PictTypeDirect; tpl.depth = 8; tpl.direct.alphaMask = 0xff;
    Picture pic = XRenderCreatePicture(d, mp,
        XRenderFindFormat(d, PictFormatType|PictFormatDepth|PictFormatAlphaMask, &tpl, 0), 0, NULL);
    if (n_mascaras < 16) {
        mascaras[n_mascaras].w = W; mascaras[n_mascaras].h = H;
        mascaras[n_mascaras].pm = mp; mascaras[n_mascaras].pic = pic;
        n_mascaras++;
    }
    return pic;
}

static void vigiar(Window w) {
    int conhecida = 0;
    for (int k = 0; k < n_vigiadas; k++) if (vigiadas[k] == w) conhecida = 1;
    if (!conhecida && n_vigiadas < 1024) {
        vigiadas[n_vigiadas++] = w;
        XDamageCreate(d, w, DamageReportNonEmpty);
        /* avisa quando nascer janela filha nova aqui dentro (aba do Firefox!) */
        XSelectInput(d, w, SubstructureNotifyMask);
    }
    /* desce sempre: filha nova de janela conhecida tambem precisa de vigia */
    Window r, pai, *filhos; unsigned n;
    if (XQueryTree(d, w, &r, &pai, &filhos, &n)) {
        for (unsigned i = 0; i < n; i++) vigiar(filhos[i]);
        XFree(filhos);
    }
}

static void pintar(void) {
    int sw = DisplayWidth(d, DefaultScreen(d)), sh = DisplayHeight(d, DefaultScreen(d));
    Atom tipo; int formato; unsigned long n_itens, resto; unsigned char *dados = NULL;
    Atom papel = XInternAtom(d, "_XROOTPMAP_ID", True);
    Pixmap pm_papel = 0;
    if (papel && XGetWindowProperty(d, raiz, papel, 0, 1, False, XA_PIXMAP,
                                    &tipo, &formato, &n_itens, &resto, &dados) == Success && dados) {
        pm_papel = *(Pixmap *)dados; XFree(dados);
    }
    if (pm_papel) {
        XWindowAttributes rat; XGetWindowAttributes(d, raiz, &rat);
        Picture pic_papel = XRenderCreatePicture(d, pm_papel,
            XRenderFindVisualFormat(d, rat.visual), 0, NULL);
        XRenderComposite(d, PictOpSrc, pic_papel, None, pic_fundo, 0, 0, 0, 0, 0, 0, sw, sh);
        XRenderFreePicture(d, pic_papel);
    } else {
        XRenderColor fundo = {0x1a1a, 0x1b1b, 0x2626, 0xffff};
        XRenderFillRectangle(d, PictOpSrc, pic_fundo, &fundo, 0, 0, sw, sh);
    }
    Window r, pai, *filhos; unsigned n;
    if (!XQueryTree(d, raiz, &r, &pai, &filhos, &n)) return;
    for (unsigned i = 0; i < n; i++) {
        Window w = filhos[i];
        if (w == overlay) continue;
        XWindowAttributes at;
        if (!XGetWindowAttributes(d, w, &at) || at.map_state != IsViewable) continue;
        vigiar(w);   /* janela e filhas: o Tk desenha nas filhas */
        Pixmap pm = XCompositeNameWindowPixmap(d, w);
        if (!pm) continue;
        XRenderPictFormat *fmt = XRenderFindVisualFormat(d, at.visual);
        Picture src = XRenderCreatePicture(d, pm, fmt, 0, NULL);
        int bw = at.border_width;
        int W = at.width + 2 * bw, H = at.height + 2 * bw;
        int n_rects = 0, ordem = 0;
        XRectangle *rects = XShapeGetRectangles(d, w, 0, &n_rects, &ordem);
        /* a forma vem sem a borda: compara com o tamanho interno */
        int forma_cheia = (n_rects == 1 && rects[0].x <= 0 && rects[0].y <= 0 &&
                           rects[0].width >= at.width && rects[0].height >= at.height);
        int tela_cheia = (W >= DisplayWidth(d, DefaultScreen(d)) &&
                          H >= DisplayHeight(d, DefaultScreen(d)));
        int eh_dock = 0;
        {
            Atom tipo_atom = XInternAtom(d, "_NET_WM_WINDOW_TYPE", True);
            Atom dock_atom = XInternAtom(d, "_NET_WM_WINDOW_TYPE_DOCK", True);
            Atom desk_atom = XInternAtom(d, "_NET_WM_WINDOW_TYPE_DESKTOP", True);
            Atom notif_atom = XInternAtom(d, "_NET_WM_WINDOW_TYPE_NOTIFICATION", True);
            Atom rt; int rf; unsigned long rn, rr; unsigned char *rd = NULL;
            if (tipo_atom && XGetWindowProperty(d, w, tipo_atom, 0, 4, False, XA_ATOM,
                                                &rt, &rf, &rn, &rr, &rd) == Success && rd) {
                Atom *tipos = (Atom *)rd;
                for (unsigned long k = 0; k < rn; k++)
                    if (tipos[k] == dock_atom || tipos[k] == desk_atom || tipos[k] == notif_atom) eh_dock = 1;
                XFree(rd);
            }
        }
        double alfa_janela = 1.0;
        {
            Atom op_atom = XInternAtom(d, "_NET_WM_WINDOW_OPACITY", True);
            Atom rt; int rf; unsigned long rn, rr; unsigned char *rd = NULL;
            if (op_atom && XGetWindowProperty(d, w, op_atom, 0, 1, False, XA_CARDINAL,
                                              &rt, &rf, &rn, &rr, &rd) == Success && rd) {
                alfa_janela = *(unsigned long *)rd / 4294967295.0;
                XFree(rd);
            }
        }
        Picture mascara;
        Pixmap mp_forma = 0;
        if (!forma_cheia || tela_cheia || eh_dock) {
            /* cortina/passarinhos/pontinhos: opaco, sem canto, so onde a forma manda */
            mp_forma = XCreatePixmap(d, overlay, W, H, 8);
            GC gc = XCreateGC(d, mp_forma, 0, NULL);
            XSetForeground(d, gc, 0); XFillRectangle(d, mp_forma, gc, 0, 0, W, H);
            /* cortina do revelar (muitos blocos): vidrinho suave; passarinhos/pontinhos: opaco */
            XSetForeground(d, gc, (unsigned long)((n_rects > 50 ? 210 : 255) * alfa_janela));
            if (rects) for (int k = 0; k < n_rects; k++)
                XFillRectangle(d, mp_forma, gc, rects[k].x, rects[k].y,
                               rects[k].width, rects[k].height);
            XFreeGC(d, gc);
            XRenderPictFormat tpl; memset(&tpl, 0, sizeof tpl);
            tpl.type = PictTypeDirect; tpl.depth = 8; tpl.direct.alphaMask = 0xff;
            mascara = XRenderCreatePicture(d, mp_forma,
                XRenderFindFormat(d, PictFormatType|PictFormatDepth|PictFormatAlphaMask, &tpl, 0), 0, NULL);
        } else {
            mascara = mascara_redonda(W, H);
        }
        if (rects) XFree(rects);
        double idade = idade_janela(w);
        double escala = 1.0;
        if (idade < 0.09 && !tela_cheia && forma_cheia && !eh_dock) {
            double t = idade / 0.09, ease = 1 - (1 - t) * (1 - t);
            escala = 0.97 + 0.03 * ease;
        }
        int dw = (int)(W * escala), dh = (int)(H * escala);
        int dx = at.x - bw + (W - dw) / 2, dy = at.y - bw + (H - dh) / 2;
        {
            Window pr; int px, py; unsigned pw, ph, pbw, pdep;
            double sx = 1.0 / escala, sy = 1.0 / escala;
            if (XGetGeometry(d, pm, &pr, &px, &py, &pw, &ph, &pbw, &pdep) &&
                (int)pw != W && pw > 0) {
                sx = (double)pw / dw; sy = (double)ph / dh;   /* conteudo acompanha o arrastar */
            }
            if (sx != 1.0 || sy != 1.0) {
                XTransform tr = {{{XDoubleToFixed(sx), 0, 0},
                                  {0, XDoubleToFixed(sy), 0}, {0, 0, XDoubleToFixed(1)}}};
                XRenderSetPictureTransform(d, src, &tr);
                if (escala < 1.0) XRenderSetPictureTransform(d, mascara, &tr);
            }
        }
        XRenderComposite(d, PictOpOver, src, mascara, pic_fundo,
                         0, 0, 0, 0, dx, dy, dw, dh);
        if (escala < 1.0) {
            XTransform idt = {{{XDoubleToFixed(1), 0, 0}, {0, XDoubleToFixed(1), 0},
                               {0, 0, XDoubleToFixed(1)}}};
            XRenderSetPictureTransform(d, mascara, &idt);
        }
        unsigned long cor_borda = 0;
        if (bw > 0) {   /* amostra a cor real da borda no meio do topo */
            XImage *img = XGetImage(d, pm, W / 2, bw / 2, 1, 1, AllPlanes, ZPixmap);
            if (img) { cor_borda = XGetPixel(img, 0, 0); XDestroyImage(img); }
        }
        XRenderFreePicture(d, src); XFreePixmap(d, pm);
        if (mp_forma) { XRenderFreePicture(d, mascara); XFreePixmap(d, mp_forma); }
        if (bw > 0 && !tela_cheia && forma_cheia && !eh_dock) {
            int R = 25; if (R > W / 2) R = W / 2; if (R > H / 2) R = H / 2;
            GC gc = XCreateGC(d, fundo_pm, 0, NULL);
            XSetForeground(d, gc, cor_borda);
            XSetLineAttributes(d, gc, bw, LineSolid, CapRound, JoinRound);
            int x0 = dx + bw / 2, y0 = dy + bw / 2;
            int w2 = dw - bw, h2 = dh - bw, r2 = (int)(R * escala) - bw / 2;
            XDrawLine(d, fundo_pm, gc, x0 + r2, y0, x0 + w2 - r2, y0);
            XDrawLine(d, fundo_pm, gc, x0 + r2, y0 + h2, x0 + w2 - r2, y0 + h2);
            XDrawLine(d, fundo_pm, gc, x0, y0 + r2, x0, y0 + h2 - r2);
            XDrawLine(d, fundo_pm, gc, x0 + w2, y0 + r2, x0 + w2, y0 + h2 - r2);
            XDrawArc(d, fundo_pm, gc, x0, y0, 2 * r2, 2 * r2, 90 * 64, 90 * 64);
            XDrawArc(d, fundo_pm, gc, x0 + w2 - 2 * r2, y0, 2 * r2, 2 * r2, 0, 90 * 64);
            XDrawArc(d, fundo_pm, gc, x0, y0 + h2 - 2 * r2, 2 * r2, 2 * r2, 180 * 64, 90 * 64);
            XDrawArc(d, fundo_pm, gc, x0 + w2 - 2 * r2, y0 + h2 - 2 * r2, 2 * r2, 2 * r2, 270 * 64, 90 * 64);
            XFreeGC(d, gc);
        }
    }
    XFree(filhos);
    /* copia o quadro pronto de uma vez: sem piscar no meio do desenho */
    XRenderComposite(d, PictOpSrc, pic_fundo, None, pic_overlay, 0, 0, 0, 0, 0, 0, sw, sh);
    XFlush(d);
}

int main(int argc, char **argv) {
    if (argc > 1) opacidade = atof(argv[1]);
    if (opacidade < 0.05 || opacidade > 1.0) opacidade = 0.88;
    d = XOpenDisplay(NULL);
    if (!d) { fprintf(stderr, "tpc: sem display X\n"); return 1; }
    XSetErrorHandler(ignorar_erro);   /* janela que morre no meio do desenho nao mata o TPC */
    raiz = DefaultRootWindow(d);
    int ev, err;
    if (!XRenderQueryExtension(d, &ev, &err)) { fprintf(stderr, "tpc: sem XRender\n"); return 1; }
    XCompositeRedirectSubwindows(d, raiz, CompositeRedirectManual);
    overlay = XCompositeGetOverlayWindow(d, raiz);
    XserverRegion vazia = XFixesCreateRegion(d, NULL, 0);
    XFixesSetWindowShapeRegion(d, overlay, ShapeInput, 0, 0, vazia);
    XFixesDestroyRegion(d, vazia);
    pic_overlay = formato_alpha();
    int sw = DisplayWidth(d, DefaultScreen(d)), sh = DisplayHeight(d, DefaultScreen(d));
    XWindowAttributes oat; XGetWindowAttributes(d, overlay, &oat);
    fundo_pm = XCreatePixmap(d, overlay, sw, sh, oat.depth);
    pic_fundo = XRenderCreatePicture(d, fundo_pm, XRenderFindVisualFormat(d, oat.visual), 0, NULL);
    int dano_erro;
    if (!XDamageQueryExtension(d, &dano_evento, &dano_erro)) dano_evento = -1;
    XSelectInput(d, raiz, SubstructureNotifyMask | ExposureMask);
    printf("TooPrettyComposer no ar: opacidade %.2f, sem sombra, sem blur, so bonito.\n", opacidade);
    fflush(stdout);
    pintar();
    /* laco com relogio: repinta a ~30 quadros/s mesmo sem aviso de dano.
       O Firefox desenha por caminhos que nem sempre geram dano na janela,
       entao o relogio garante que nada fique esperando algo de fora. */
    int fd = XConnectionNumber(d);
    for (;;) {
        while (XPending(d)) {
            XEvent e; XNextEvent(d, &e);
            if (dano_evento >= 0 && e.type == dano_evento)
                XDamageSubtract(d, ((XDamageNotifyEvent *)&e)->damage, 0, 0);
        }
        pintar();
        fd_set rf; FD_ZERO(&rf); FD_SET(fd, &rf);
        struct timeval tv = {0, 33000};
        select(fd + 1, &rf, NULL, NULL, &tv);
    }
    return 0;
}
