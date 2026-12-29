/* TooPrettyComposer (TPC) - prototipo minimo
 * Sem sombra, sem blur. So: redireciona as janelas (XComposite), desenha tudo
 * na janela overlay com XRender aplicando semitransparencia.
 * Uso: ./tpc [opacidade 0.0-1.0]   (padrao 0.88)
 * Variaveis: TPC_ANIM=0|1, TPC_ABRIR_MS, TPC_SLIDE_MS, TPC_MOUSE_BLUR=0|1 (rastro suave do mouse),
 *            TPC_MOUSE_BLUR_INTENSIDADE=0..1, TPC_MOUSE_BLUR_MS, TPC_CURSOR_PROPRIO=1 (opt-in: oculta o
 *            cursor do X e desenha o nosso; padrao desligado), TPC_CURSOR_COR=rrggbb, TPC_CURSOR_HZ,
 *            TPC_CURSOR_FORMAS=0 (so a seta), TPC_CURSOR_ANIM=0 (sem inclinacao/esmagar/pop),
 *            TPC_CURSOR_DESCONHECIDO=nativo (padrao: cursor sem nome conhecido vira a nossa seta,
 *            nunca some -- app que poe cursor invisivel, tipo o Lichess, nao apaga o mouse),
 *            TPC_DEBUG=1|2 (medicao), TPC_HZ,
 *            TPC_RELOGIO_MS, TPC_SETTLE_MS, TPC_COR_MS, TPC_RENOMEAR, TPC_BP, TPC_VERIFICAR (ver "cena local")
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
#include <signal.h>
#include <dlfcn.h>
#include <math.h>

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
extern void XFixesSetRegion(Display *, XserverRegion, XRectangle *, int);
extern int XFixesQueryExtension(Display *, int *, int *);
extern int XFixesQueryVersion(Display *, int *, int *);
extern void XFixesHideCursor(Display *, Window);   /* XFixes >= 4: oculta por cliente; se o cliente cai, o servidor desfaz */
extern void XFixesShowCursor(Display *, Window);
/* nome do cursor atual (hand2, xterm, ew-resize...): e assim que sabemos a forma por contexto.
   O aviso chega por evento (XFixesCursorNotify = base+1); a consulta inicial e o GetCursorImage,
   que continua respondendo o nome mesmo com o cursor oculto pelo HideCursor. */
#define XFixesDisplayCursorNotifyMask (1L << 0)
typedef struct {
    int type; unsigned long serial; int send_event; Display *display;
    Window window; int subtype; unsigned long cursor_serial; Time timestamp; Atom cursor_name;
} XFixesCursorNotifyEvent;
typedef struct {
    short x, y; unsigned short width, height, xhot, yhot;
    unsigned long cursor_serial; unsigned long *pixels; Atom atom; const char *name;
} XFixesCursorImage;
extern void XFixesSelectCursorInput(Display *, Window, unsigned long);
extern XFixesCursorImage *XFixesGetCursorImage(Display *);
/* libXext Shape: respeitar o recorte da janela (cortina/passarinhos do jbirds) */
extern XRectangle *XShapeGetRectangles(Display *, Window, int, int *, int *);
#define ShapeInput 2
/* libXdamage: avisa quando o conteudo de uma janela muda (digitar, rolar, video) */
typedef unsigned long Damage;
extern int XDamageQueryExtension(Display *, int *, int *);
extern Damage XDamageCreate(Display *, Window, int);
extern void XDamageSubtract(Display *, Damage, unsigned long, unsigned long);
#define DamageReportDeltaRectangles 1   /* 0 raw, 1 delta, 2 bbox, 3 nonempty */
typedef struct {
    int type; unsigned long serial; int send_event; Display *display;
    Drawable drawable; Damage damage; int level; int more; Time timestamp;   /* ordem real do Xdamage.h: drawable ANTES de damage */
    XRectangle area; XRectangle geometry;
} XDamageNotifyEvent;
/* dano parcial: recortar o desenho, avisar quando a forma muda */
extern void XFixesSetPictureClipRegion(Display *, Picture, int, int, XserverRegion);
extern int XShapeQueryExtension(Display *, int *, int *);
extern void XShapeSelectInput(Display *, Window, unsigned long);
#define ShapeNotifyMask (1L << 0)
#define ShapeNotify 0
typedef struct {
    int type; unsigned long serial; int send_event; Display *display;
    Window window; int kind; int x, y; unsigned width, height; Time time; int shaped;
} XShapeEvent;

static Display *d;
static Window raiz, overlay;
static Picture pic_overlay, pic_fundo;
static Pixmap fundo_pm;
static int depurar = 0; static long st_danos = 0, st_quadros = 0; static int causa_tela = 5;

/* ── medicao (TPC_DEBUG) ───────────────────────────────────────────────────
 * TPC_DEBUG=1  a cada 5 s no stderr: quadros, tempo de pintar() por fase, consultas que esperam o servidor
 *              (por tipo, dentro e fora de pintar()), ritmo entre quadros, latencia dano->quadro e QUEM danifica.
 * TPC_DEBUG=2  igual, mais um XSync no fim de cada fase: mede quanto o SERVIDOR leva (wallpaper / janelas / copia).
 *              Perturba o ritmo: so pra diagnostico. As chamadas do Xlib sao assincronas, entao sem o 2 o tempo
 *              "de emissao" mostra so o custo do cliente, nao o do servidor. */
#include <X11/Xutil.h>
typedef struct { long n; double soma, max; } Est;
static void est_add(Est *e, double v) { e->n++; e->soma += v; if (v > e->max) e->max = v; }
enum { RT_ATTR, RT_ARVORE, RT_PROP, RT_GEOM, RT_IMAGEM, RT_COORD, RT_FORMA, RT_REGIAO, RT_SYNC, RT_N };
static const char *rt_nome[RT_N] = { "GetWindowAttributes", "QueryTree", "GetWindowProperty", "GetGeometry",
                                     "GetImage", "TranslateCoordinates", "ShapeGetRectangles", "FixesFetchRegion", "Sync" };
static Est rt_est[2][RT_N];                 /* [0] fora de pintar(), [1] dentro de pintar() */
static int fase = 0; static long st_pm_div = 0, st_ordem_ruim = 0, st_geo_div = 0; static int verificar = 0; static long st_ver_incl = 0;                        /* 1 enquanto pintar() roda */
static double rt_q_t = 0; static long rt_q_n = 0;   /* consultas do quadro atual */
static double agora_s(void);
static void rt_reg(int k, double dt) {
    est_add(&rt_est[fase][k], dt * 1000);
    if (fase) { rt_q_t += dt * 1000; rt_q_n++; }
}
#define TIMED(k, expr) ({ double _t0 = depurar ? agora_s() : 0; __typeof__(expr) _r = (expr); \
                          do { if (depurar) rt_reg(k, agora_s() - _t0); } while (0); _r; })
#define XGetWindowAttributes(...)  TIMED(RT_ATTR,   (XGetWindowAttributes)(__VA_ARGS__))
#define XQueryTree(...)            TIMED(RT_ARVORE, (XQueryTree)(__VA_ARGS__))
#define XGetWindowProperty(...)    TIMED(RT_PROP,   (XGetWindowProperty)(__VA_ARGS__))
#define XGetGeometry(...)          TIMED(RT_GEOM,   (XGetGeometry)(__VA_ARGS__))
#define XGetImage(...)             TIMED(RT_IMAGEM, (XGetImage)(__VA_ARGS__))
#define XTranslateCoordinates(...) TIMED(RT_COORD,  (XTranslateCoordinates)(__VA_ARGS__))
#define XShapeGetRectangles(...)   TIMED(RT_FORMA,  (XShapeGetRectangles)(__VA_ARGS__))
#define XSync(...)                 TIMED(RT_SYNC,   (XSync)(__VA_ARGS__))
static Est e_pintar, e_pre, e_jan, e_copia, e_rtq, e_interv, e_lat, e_srv[3], e_evt;
static double interv_v[4096]; static int n_interv = 0;
static long st_lentos = 0, st_rtq_n = 0, st_ciclos = 0, st_tela[6], st_ev[8];
static double t_prev_ini = 0, t_primeiro_dano = 0;
static struct { Window w; long n; double pix; } dmg_por[256]; static int n_dmg_por = 0;
static const char *tela_nome[6] = { "inicio", "expose", "reparent", "circulate", "papel", "outro" };
static const char *ev_nome[8] = { "dano", "configure-raiz", "configure-filha", "shape", "propriedade", "map/unmap/destroy", "expose/reparent/circ", "outro" };
static void contar_dano(Window w, double pix) {
    if (!depurar) return;
    for (int k = 0; k < n_dmg_por; k++) if (dmg_por[k].w == w) { dmg_por[k].n++; dmg_por[k].pix += pix; return; }
    if (n_dmg_por < 256) { dmg_por[n_dmg_por].w = w; dmg_por[n_dmg_por].n = 1; dmg_por[n_dmg_por].pix = pix; n_dmg_por++; }
}
static void marca_srv(int k) {              /* nivel 2: espera o servidor terminar o que foi pedido ate aqui */
    if (depurar < 2) return;
    double a = agora_s(); (XSync)(d, False); est_add(&e_srv[k], (agora_s() - a) * 1000);
}
static void quadro_ini(double t) {
    fase = 1; rt_q_t = 0; rt_q_n = 0;
    if (t_primeiro_dano > 0) { est_add(&e_lat, (t - t_primeiro_dano) * 1000); t_primeiro_dano = 0; }
    if (t_prev_ini > 0 && t - t_prev_ini < 0.25) {
        double ms = (t - t_prev_ini) * 1000; est_add(&e_interv, ms);
        if (n_interv < 4096) interv_v[n_interv++] = ms;
        if (ms > 25.0) st_lentos++;
    }
    t_prev_ini = t;
}
static void quadro_fim(double t0, double t1, double t2, double t3) {
    fase = 0; est_add(&e_pre, (t1 - t0) * 1000); est_add(&e_jan, (t2 - t1) * 1000);
    est_add(&e_copia, (t3 - t2) * 1000); est_add(&e_pintar, (t3 - t0) * 1000);
    est_add(&e_rtq, rt_q_t); st_rtq_n += rt_q_n;
}
static int cmp_d(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return x < y ? -1 : x > y; }
static void relatorio(double seg) {
    long q = e_pintar.n;
    fprintf(stderr, "tpc: ---- %.1f s ----\n", seg);
    fprintf(stderr, "tpc: quadros %ld (%.1f/s) | danos %ld | tela inteira: ", q, q / seg, st_danos);
    for (int k = 0; k < 6; k++) fprintf(stderr, "%s=%ld ", tela_nome[k], st_tela[k]);
    fprintf(stderr, "\ntpc: eventos: ");
    for (int k = 0; k < 8; k++) fprintf(stderr, "%s=%ld ", ev_nome[k], st_ev[k]);
    fprintf(stderr, "| acordadas do laco=%ld\n", st_ciclos);
    if (q) {
        fprintf(stderr, "tpc: pintar() ms med/max: total %.2f/%.2f | preparo %.2f/%.2f | janelas %.2f/%.2f | copia+flush %.2f/%.2f\n",
                e_pintar.soma / q, e_pintar.max, e_pre.soma / q, e_pre.max, e_jan.soma / q, e_jan.max, e_copia.soma / q, e_copia.max);
        if (depurar >= 2)
            fprintf(stderr, "tpc: servidor (nivel 2, XSync no fim de cada fase) ms med/max: apos wallpaper %.2f/%.2f | apos janelas %.2f/%.2f | apos copia %.2f/%.2f\n",
                    e_srv[0].n ? e_srv[0].soma / e_srv[0].n : 0, e_srv[0].max, e_srv[1].n ? e_srv[1].soma / e_srv[1].n : 0, e_srv[1].max,
                    e_srv[2].n ? e_srv[2].soma / e_srv[2].n : 0, e_srv[2].max);
        fprintf(stderr, "tpc: consultas que esperam o servidor DENTRO de pintar(): %.1f/quadro, %.3f ms/quadro (max %.2f) |",
                (double)st_rtq_n / q, e_rtq.soma / q, e_rtq.max);
        for (int k = 0; k < RT_N; k++) if (rt_est[1][k].n) fprintf(stderr, " %s %.1f", rt_nome[k], (double)rt_est[1][k].n / q);
        fprintf(stderr, "\n");
    } else fprintf(stderr, "tpc: nenhum quadro nesta janela\n");
    if (verificar) fprintf(stderr, "tpc: verificacao (TPC_VERIFICAR=1): ordem de pilha divergente %ld (%ld comparacoes puladas por evento pendente), pixmap com tamanho diferente do esperado %ld, geometry do dano != posicao local %ld\n", st_ordem_ruim, st_ver_incl, st_pm_div, st_geo_div);
    long fora = 0; double fora_t = 0;
    for (int k = 0; k < RT_N; k++) { fora += rt_est[0][k].n; fora_t += rt_est[0][k].soma; }
    fprintf(stderr, "tpc: consultas FORA de pintar() (tratando eventos/laco): %ld em 5 s, %.2f ms no total |", fora, fora_t);
    for (int k = 0; k < RT_N; k++) if (rt_est[0][k].n) fprintf(stderr, " %s %ld", rt_nome[k], rt_est[0][k].n);
    fprintf(stderr, "\n");
    if (n_interv > 1) {
        qsort(interv_v, n_interv, sizeof(double), cmp_d);
        fprintf(stderr, "tpc: ritmo (so rajadas, intervalo entre inicios de quadro) ms: med %.2f p50 %.2f p95 %.2f p99 %.2f max %.2f | >25 ms: %ld de %d\n",
                e_interv.soma / e_interv.n, interv_v[n_interv / 2], interv_v[(int)(n_interv * 0.95)], interv_v[(int)(n_interv * 0.99)], interv_v[n_interv - 1], st_lentos, n_interv);
    }
    if (e_lat.n) fprintf(stderr, "tpc: latencia do 1o dano ate comecar a pintar ms: med %.2f max %.2f\n", e_lat.soma / e_lat.n, e_lat.max);
    /* quem danifica: ordena por eventos */
    for (int i = 0; i < n_dmg_por && i < 6; i++) {
        int b = i; for (int k = i + 1; k < n_dmg_por; k++) if (dmg_por[k].n > dmg_por[b].n) b = k;
        if (b != i) { typeof(dmg_por[0]) t = dmg_por[i]; dmg_por[i] = dmg_por[b]; dmg_por[b] = t; }
        char *nome = NULL; XClassHint ch = {0, 0}; Window w = dmg_por[i].w;
        XWindowAttributes at; int ok = (XGetWindowAttributes)(d, w, &at);
        (XFetchName)(d, w, &nome);
        if ((XGetClassHint)(d, w, &ch)) { }
        fprintf(stderr, "tpc:   danifica #%d: 0x%lx classe=%s nome=%s %s%dx%d | %ld eventos (%.0f/s), area media %.0f px, total %.2f Mpx\n",
                i + 1, w, ch.res_class ? ch.res_class : "-", nome ? nome : "-", ok ? "" : "(janela sumiu) ", ok ? at.width : 0, ok ? at.height : 0,
                dmg_por[i].n, dmg_por[i].n / seg, dmg_por[i].pix / dmg_por[i].n, dmg_por[i].pix / 1e6);
        if (nome) XFree(nome);
        if (ch.res_name) XFree(ch.res_name);
        if (ch.res_class) XFree(ch.res_class);
    }
    memset(rt_est, 0, sizeof rt_est); memset(&e_pintar, 0, sizeof e_pintar); memset(&e_pre, 0, sizeof e_pre);
    memset(&e_jan, 0, sizeof e_jan); memset(&e_copia, 0, sizeof e_copia); memset(&e_rtq, 0, sizeof e_rtq);
    memset(&e_interv, 0, sizeof e_interv); memset(&e_lat, 0, sizeof e_lat); memset(e_srv, 0, sizeof e_srv);
    memset(st_tela, 0, sizeof st_tela); memset(st_ev, 0, sizeof st_ev);
    st_danos = 0; n_interv = 0; st_lentos = 0; st_rtq_n = 0; st_ciclos = 0; n_dmg_por = 0;
}

/* ── cena local ────────────────────────────────────────────────────────────
 * O pintar() nao pergunta mais nada ao servidor: a lista de janelas de topo (ordem de pilha, geometria,
 * mapeada ou nao), o pixmap nomeado, tipo, opacidade, forma e cor da borda ficam aqui e sao invalidados
 * POR EVENTO (Map/Unmap/Configure/Destroy/Shape/Property/foco). As poucas consultas que sobram rodam so
 * quando algo mudou, antes de emitir o quadro (resolver()).
 * TPC_RENOMEAR=1   volta a nomear o pixmap da janela a cada quadro (tira-teima se algo congelar)
 * TPC_COR_MS=n     rede de seguranca: re-amostra a cor da borda a cada n ms (padrao 0 = so por evento)
 * TPC_HZ=n         ritmo dos quadros (padrao 60)    TPC_SETTLE_MS=n  espera de coalescencia ao sair do ocioso (padrao 2)
 * TPC_BP=0         desliga a espera do quadro anterior (contrapressao)
 * TPC_VERIFICAR=1  confere a ordem de pilha local com o servidor a cada quadro (diagnostico)
 * kill -USR1 <pid> descarta as cores de borda em cache (ex.: apos trocar o tema do JWM) */
#ifndef TPC_LEGADO_DESLOC
#define TPC_LEGADO_DESLOC 0    /* 1 = desenha em at.x - bw como a versao anterior (deslocava a janela bw px p/ cima/esquerda) */
#endif
#define DESLOC(bw) (TPC_LEGADO_DESLOC ? (bw) : 0)
#define MAX_JAN 512
typedef struct {
    Window w; int x, y, W, H, bw;                 /* canto externo (como o X informa), tamanho externo (com borda) */
    int mapeada, eh_overlay, attr_ok;
    XRenderPictFormat *fmt;
    Pixmap pm; Picture src; int src_transf;       /* pixmap nomeado + Picture, ate a janela mudar de tamanho */
    int props_ok, eh_dock, fs; double alfa;       /* tipo, tela cheia (_NET_WM_STATE) e opacidade */
    int forma_ok, forma_cheia, forma_vazia, n_rects; XRectangle *rects;
    Pixmap mp; Picture masc; int mp_W, mp_H; double mp_a;   /* mascara propria (dock/toast/tela cheia/forma) */
    unsigned long cor; int cor_ok; double cor_t;  /* cor da borda amostrada */
    Picture cor_pic; unsigned long cor_pic_v; int cor_pic_ok;
    double nasceu, mov_t, slide_t0; int ax, ay;   /* slide (TPC_SLIDE_MS): de onde veio, relativo ao destino */
} Jan;
static Jan *cena[MAX_JAN]; static int n_cena = 0;     /* de baixo para cima, igual ao XQueryTree */
static int ressinc = 0;                                /* algo inesperado: refaz a lista com 1 XQueryTree */
static Window vigiadas[1024], vig_topo[1024]; static int n_vigiadas = 0;
static Atom a_ativa, a_papel, a_tipo, a_dock, a_desk, a_notif, a_opac, a_estado, a_fs;
static double opacidade = 0.88;
static int animar = 1;       /* TPC_ANIM=0 desliga abrir/mover; o resto do compositor nao muda */
static double abrir_s = 0.16; /* TPC_ABRIR_MS: escala ao abrir/mostrar (0 = sem escala); 90 ms/3% era invisivel */
static double slide_s = 0.18; /* TPC_SLIDE_MS: deslize ao mover janela (0 = desligado) */
/* Motion blur falso do mouse: fantasmas suaves atras do cursor real (que continua sendo o do X,
   por cima de tudo, sem atraso nenhum). Quem acorda o TPC e o movimento bruto do XInput2 na raiz
   (chega mesmo com o ponteiro sobre um app que seleciona motion, ao contrario do PointerMotionMask
   na raiz); a posicao exata e consultada uma vez por quadro, so enquanto o mouse mexe. Sem XInput2
   ou sem libXi, o efeito simplesmente nao liga e o compositor segue igual. */
static int mouse_blur = 1;              /* TPC_MOUSE_BLUR=0 desliga */
/* Cursor proprio (opt-in, TPC_CURSOR_PROPRIO=1): oculta o cursor do X (XFixesHideCursor na raiz)
   e desenha o nosso no overlay, com forma por contexto (mao de link, I de texto, pegar/pegando,
   mover, redimensionar, espera...) lida do NOME do cursor via XFixes, e animacao: inclina com a
   velocidade, esmaga no clique e da um pop ao trocar de forma. Cliques/posicao nao mudam: quem
   manda continua sendo o ponteiro do X, so a IMAGEM e nossa. Custo honesto: o cursor anda no
   ritmo dos quadros do TPC (ate 1/TPC_CURSOR_HZ de espera + pintar), nao no ritmo imediato do
   servidor. Cursor sem nome conhecido (bitmap proprio de jogo/app, ou cursor invisivel tipo o do
   Lichess): por padrao desenhamos a nossa seta, porque devolver o do X fazia o mouse SUMIR onde o
   app poe cursor transparente (TPC_CURSOR_DESCONHECIDO=nativo volta ao comportamento antigo).
   Durante grab (mover/redimensionar janela, arrastar peca/texto) o evento bruto pode nao acordar
   o TPC, entao com o botao apertado a posicao e consultada direto, na grade do cursor: a imagem
   acompanha a mao o arrasto inteiro, nao so quando solta. Seguranca: so
   oculta depois do primeiro quadro com a nossa imagem desenhada e com rastreio XInput2 confirmado;
   SIGTERM/SIGINT/SIGHUP mostram de volta antes de sair; se o TPC for morto (ate kill -9), a
   conexao fecha e o servidor desfaz o HideCursor sozinho. */
static int cursor_proprio = 0;          /* padrao DESLIGADO */
static int cursor_oculto = 0;
static unsigned long cursor_cor = 0xb04a67;   /* TPC_CURSOR_COR=rrggbb (padrao: focus do tokyonight) */
static double quadro_cursor_s = 1.0 / 120;    /* TPC_CURSOR_HZ: teto de quadros enquanto o mouse mexe */
static double cursor_mexeu_t = 0;
enum { FORMA_SETA, FORMA_MAO, FORMA_TEXTO, FORMA_PEGAR, FORMA_PEGANDO, FORMA_MOVER,
       FORMA_REDIM_H, FORMA_REDIM_V, FORMA_DIAG1, FORMA_DIAG2, FORMA_ESPERA,
       FORMA_SETA_ESPERA, FORMA_PROIBIDO, FORMA_AJUDA, FORMA_CRUZ, FORMA_N,
       FORMA_DESCONHECIDA = -1 };
static int cursor_formas = 1;           /* TPC_CURSOR_FORMAS=0: so a seta, como a v1 */
static int cursor_anim = 1;             /* TPC_CURSOR_ANIM=0: formas sem animacao */
static int cursor_desconhecido_nativo = 0;   /* padrao: desconhecido vira seta nossa, nunca some */
static int cursor_forma = FORMA_SETA;
static double cursor_forma_t = 0, cursor_forma_check_t = 0;
static double cursor_solta_t = -1, cursor_vel_x = 0;
static int cursor_pressionado = 0, xfixes_evento = -1;
static Picture cursor_pics[FORMA_N]; static Pixmap cursor_pms[FORMA_N];
#define CUR_W 32
#define CUR_H 32
static const int cursor_hot[FORMA_N][2] = {   /* hotspot de cada forma, na tela 32x32 */
    {4, 2}, {13, 4}, {16, 16}, {15, 15}, {16, 16}, {16, 16}, {16, 16}, {16, 16},
    {16, 16}, {16, 16}, {16, 16}, {4, 2}, {16, 16}, {4, 2}, {16, 16}
};
static double mouse_intensidade = 0.35; /* TPC_MOUSE_BLUR_INTENSIDADE=0..1 */
static double mouse_blur_s = 0.11;      /* TPC_MOUSE_BLUR_MS: vida de cada fantasma */
static int xi_opcode = -1, mouse_sujo = 0, mouse_tem_pos = 0, mouse_x = 0, mouse_y = 0;
static double mouse_pos_t = 0, mouse_amostra_t = 0;   /* ultima consulta de posicao (limita a consulta forcada no grab) */
#define MAX_FANTASMA 48
static struct { int x, y, r; double nasceu, forca; } fantasmas[MAX_FANTASMA];
static int n_fantasmas = 0;
static Picture mouse_mascara = 0;       /* disco macio 32x32 (alfa radial), criado uma vez */
static int tela_w, tela_h, dano_evento = -1, shape_evento = -1;
static XserverRegion reg_quadro;
static XRenderPictFormat *fmt_raiz;
static Picture papel_pic = 0; static int papel_sujo = 1;
static GC gc_borda;
static Window ativa_a = 0, ativa_b = 0;
static double borda_ate = 0, relogio_s = 0, quadro_s = 1.0 / 60, settle_s = 0.002, cor_ms = 0;
static int renomear = 0, backpressure = 1, pendente_sync = 0;
static volatile sig_atomic_t sinal_usr1 = 0;
static volatile sig_atomic_t sinal_sair = 0;
static Damage pend_dmg[256]; static int n_pend_dmg = 0;
#define MAX_DANO 64
static XRectangle dano[MAX_DANO]; static int n_dano = 0;
static XRectangle fq[MAX_DANO]; static int nfq = 0;   /* dano do quadro em andamento */
static double ult_ini = 0, libera_em = 0;

static double agora_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static int ignorar_erro(Display *disp, XErrorEvent *e) { (void)disp; (void)e; return 0; }
static void ao_usr1(int s) { (void)s; sinal_usr1 = 1; }
static void ao_sair(int s) { (void)s; sinal_sair = 1; }   /* o laco mostra o cursor do X de volta e sai limpo */

/* dano: junta retangulos so quando o retangulo que cobre os dois custa pouco a mais (<= 25%); senao mantem separados */
static void somar_dano(int x, int y, int w, int h) {
    int x1 = x + w, y1 = y + h;
    if (x < 0) x = 0;
    if (y < 0) y = 0;
    if (x1 > tela_w) x1 = tela_w;
    if (y1 > tela_h) y1 = tela_h;
    if (x1 <= x || y1 <= y) return;
    if (!n_dano) {
        t_primeiro_dano = agora_s();
        libera_em = (t_primeiro_dano - ult_ini > quadro_s) ? t_primeiro_dano + settle_s : 0;   /* saiu do ocioso: espera a rajada fechar */
    }
again:
    for (int k = 0; k < n_dano; k++) {
        int ax1 = dano[k].x + dano[k].width, ay1 = dano[k].y + dano[k].height;
        int nx = x < dano[k].x ? x : dano[k].x, ny = y < dano[k].y ? y : dano[k].y;
        int nx1 = x1 > ax1 ? x1 : ax1, ny1 = y1 > ay1 ? y1 : ay1;
        long uni = (long)(nx1 - nx) * (ny1 - ny);
        long soma = (long)(x1 - x) * (y1 - y) + (long)dano[k].width * dano[k].height;
        if (uni * 4 <= soma * 5) {                    /* funde e revisa o resto da lista */
            x = nx; y = ny; x1 = nx1; y1 = ny1;
            dano[k] = dano[--n_dano];
            goto again;
        }
    }
    if (n_dano == MAX_DANO) {                         /* cheio: vira um retangulo so */
        for (int k = 0; k < n_dano; k++) {
            if (dano[k].x < x) x = dano[k].x;
            if (dano[k].y < y) y = dano[k].y;
            if (dano[k].x + dano[k].width > x1) x1 = dano[k].x + dano[k].width;
            if (dano[k].y + dano[k].height > y1) y1 = dano[k].y + dano[k].height;
        }
        n_dano = 0;
    }
    dano[n_dano].x = x; dano[n_dano].y = y; dano[n_dano].width = x1 - x; dano[n_dano].height = y1 - y;
    n_dano++;
}
static void somar_caixa(int x, int y, int W, int H, int bw) { somar_dano(x - 2 * bw - 2, y - 2 * bw - 2, W + 4 * bw + 4, H + 4 * bw + 4); }
static int interseta(int x, int y, int w, int h) {
    for (int k = 0; k < nfq; k++)
        if (x < fq[k].x + fq[k].width && x + w > fq[k].x && y < fq[k].y + fq[k].height && y + h > fq[k].y) return 1;
    return 0;
}
static int raio_tema = 25;
static int raio(int W, int H) { int R = raio_tema; if (R > W / 2) R = W / 2; if (R > H / 2) R = H / 2; return R; }
/* O JWM grava o raio do tema atual aqui e manda SIGUSR1: trocar de tema muda o canto na hora,
   sem reiniciar o TPC (acme/carbon = 0, os outros arredondam de volta). */
static void ler_raio_cache(void) {
    const char *cache = getenv("XDG_CACHE_HOME");
    char caminho[1024];
    if (cache && cache[0]) snprintf(caminho, sizeof caminho, "%s/jdev/tpc-raio", cache);
    else {
        const char *home = getenv("HOME");
        if (!home || !home[0]) return;
        snprintf(caminho, sizeof caminho, "%s/.cache/jdev/tpc-raio", home);
    }
    FILE *f = fopen(caminho, "r");
    if (!f) return;
    int r;
    if (fscanf(f, "%d", &r) == 1) { if (r < 0) r = 0; if (r > 64) r = 64; raio_tema = r; }
    fclose(f);
}

static Jan *achar(Window w) { for (int k = 0; k < n_cena; k++) if (cena[k]->w == w) return cena[k]; return NULL; }
static void dano_jan(Jan *j) { if (j->mapeada && !j->eh_overlay) somar_caixa(j->x - DESLOC(j->bw), j->y - DESLOC(j->bw), j->W, j->H, 2); }
/* so o anel da borda mudou (fade de foco): 4 faixas + 4 cantos, sem repintar a janela inteira */
static void dano_borda(Jan *j) {
    if (!j->mapeada || j->bw <= 0) return;
    int dx = j->x - DESLOC(j->bw), dy = j->y - DESLOC(j->bw), W = j->W, H = j->H, t = j->bw + 2, R = raio(W, H) + 2;
    somar_dano(dx, dy, W, t); somar_dano(dx, dy + H - t, W, t); somar_dano(dx, dy, t, H); somar_dano(dx + W - t, dy, t, H);
    somar_dano(dx, dy, R, R); somar_dano(dx + W - R, dy, R, R); somar_dano(dx, dy + H - R, R, R); somar_dano(dx + W - R, dy + H - R, R, R);
}
static void tela_toda(void) { st_tela[causa_tela]++; causa_tela = 5; somar_dano(0, 0, tela_w, tela_h); }

static void liberar_conteudo(Jan *j) {
    if (j->src) XRenderFreePicture(d, j->src);
    if (j->pm) XFreePixmap(d, j->pm);
    j->src = 0; j->pm = 0; j->src_transf = 0;
}
static void liberar_mascara(Jan *j) {
    if (j->masc) XRenderFreePicture(d, j->masc);
    if (j->mp) XFreePixmap(d, j->mp);
    j->masc = 0; j->mp = 0;
}
static void liberar_jan(Jan *j) {
    liberar_conteudo(j); liberar_mascara(j);
    if (j->cor_pic) XRenderFreePicture(d, j->cor_pic);
    free(j->rects); free(j);
}
static Jan *novo_jan(Window w, int x, int y, int W, int H, int bw) {
    Jan *j = calloc(1, sizeof *j);
    if (!j) return NULL;
    j->w = w; j->x = x; j->y = y; j->W = W; j->H = H; j->bw = bw; j->alfa = 1.0;
    return j;
}
static void cena_add(Jan *j) { if (n_cena < MAX_JAN) cena[n_cena++] = j; else liberar_jan(j); }
static void cena_tirar(Jan *j) {
    for (int k = 0; k < n_cena; k++) if (cena[k] == j) { memmove(&cena[k], &cena[k + 1], sizeof(Jan *) * (n_cena - k - 1)); n_cena--; break; }
}
/* ConfigureNotify diz sobre qual irma a janela ficou (above); None = fundo da pilha */
static void reordenar(Jan *j, Window acima) {
    int ik = -1, ia = -1;
    for (int k = 0; k < n_cena; k++) { if (cena[k] == j) ik = k; if (acima && cena[k]->w == acima) ia = k; }
    if (ik < 0) return;
    if (acima && ia < 0) { ressinc = 1; return; }
    int destino = acima ? (ia < ik ? ia + 1 : ia) : 0;
    if (destino == ik) return;
    Jan *t = cena[ik];
    if (destino < ik) memmove(&cena[destino + 1], &cena[destino], sizeof(Jan *) * (ik - destino));
    else memmove(&cena[ik], &cena[ik + 1], sizeof(Jan *) * (destino - ik));
    cena[destino] = t;
}
static Window topo_de(Window w) {
    if (achar(w)) return w;
    for (int k = 0; k < n_vigiadas; k++) if (vigiadas[k] == w) return vig_topo[k];
    return 0;
}
static void esquecer_vigia(Window w) {   /* id de janela morta pode voltar a ser usado: precisa de Damage novo */
    for (int k = 0; k < n_vigiadas; k++) if (vigiadas[k] == w) { vigiadas[k] = vigiadas[n_vigiadas - 1]; vig_topo[k] = vig_topo[n_vigiadas - 1]; n_vigiadas--; break; }
}

/* ── mascaras em cache (LRU): redonda (cantos) e anel da borda, por tamanho ─────────────────────────────── */
typedef struct { int tipo, W, H, bw; Pixmap pm; Picture pic; unsigned long uso; } Masc;
static Masc mascs[48]; static int n_mascs = 0; static unsigned long uso_cont = 0;
static XRenderPictFormat *fmt_a8(void) {
    XRenderPictFormat tpl; memset(&tpl, 0, sizeof tpl);
    tpl.type = PictTypeDirect; tpl.depth = 8; tpl.direct.alphaMask = 0xff;
    return XRenderFindFormat(d, PictFormatType | PictFormatDepth | PictFormatAlphaMask, &tpl, 0);
}
static void desenhar_anel(Drawable dr, GC gc, int x0, int y0, int w2, int h2, int r2) {   /* mesmas 8 primitivas da versao anterior */
    XDrawLine(d, dr, gc, x0 + r2, y0, x0 + w2 - r2, y0);
    XDrawLine(d, dr, gc, x0 + r2, y0 + h2, x0 + w2 - r2, y0 + h2);
    XDrawLine(d, dr, gc, x0, y0 + r2, x0, y0 + h2 - r2);
    XDrawLine(d, dr, gc, x0 + w2, y0 + r2, x0 + w2, y0 + h2 - r2);
    XDrawArc(d, dr, gc, x0, y0, 2 * r2, 2 * r2, 90 * 64, 90 * 64);
    XDrawArc(d, dr, gc, x0 + w2 - 2 * r2, y0, 2 * r2, 2 * r2, 0, 90 * 64);
    XDrawArc(d, dr, gc, x0, y0 + h2 - 2 * r2, 2 * r2, 2 * r2, 180 * 64, 90 * 64);
    XDrawArc(d, dr, gc, x0 + w2 - 2 * r2, y0 + h2 - 2 * r2, 2 * r2, 2 * r2, 270 * 64, 90 * 64);
}
static Picture masc_obter(int tipo, int W, int H, int bw) {
    for (int k = 0; k < n_mascs; k++)
        if (mascs[k].tipo == tipo && mascs[k].W == W && mascs[k].H == H && mascs[k].bw == bw) { mascs[k].uso = ++uso_cont; return mascs[k].pic; }
    int ix;
    if (n_mascs < 48) ix = n_mascs++;
    else {                                            /* cheio: descarta a menos usada (a versao anterior vazava aqui) */
        ix = 0; for (int k = 1; k < n_mascs; k++) if (mascs[k].uso < mascs[ix].uso) ix = k;
        XRenderFreePicture(d, mascs[ix].pic); XFreePixmap(d, mascs[ix].pm);
    }
    int R = raio(W, H);
    Pixmap mp = XCreatePixmap(d, overlay, W, H, 8);
    GC gc = XCreateGC(d, mp, 0, NULL);
    XSetForeground(d, gc, 0); XFillRectangle(d, mp, gc, 0, 0, W, H);
    if (tipo == 0) {                                  /* janela de cantos redondos, com a opacidade */
        XSetForeground(d, gc, (unsigned long)(opacidade * 255));
        XFillRectangle(d, mp, gc, R, 0, W - 2 * R, H);
        XFillRectangle(d, mp, gc, 0, R, W, H - 2 * R);
        int cantos[4][2] = {{0,0},{W-2*R,0},{0,H-2*R},{W-2*R,H-2*R}};
        for (int c = 0; c < 4; c++) XFillArc(d, mp, gc, cantos[c][0], cantos[c][1], 2 * R, 2 * R, 0, 360 * 64);
    } else {                                          /* anel da borda: opaco onde a borda vai */
        XSetForeground(d, gc, 255);
        XSetLineAttributes(d, gc, bw, LineSolid, CapRound, JoinRound);
        desenhar_anel(mp, gc, bw / 2, bw / 2, W - bw, H - bw, R - bw / 2);
    }
    XFreeGC(d, gc);
    mascs[ix].tipo = tipo; mascs[ix].W = W; mascs[ix].H = H; mascs[ix].bw = bw; mascs[ix].pm = mp; mascs[ix].uso = ++uso_cont;
    mascs[ix].pic = XRenderCreatePicture(d, mp, fmt_a8(), 0, NULL);
    return mascs[ix].pic;
}
/* mascara de dock/toast/tela cheia/janela com forma: opaca (ou vidrinho p/ cortina) so onde a forma manda */
static Picture mascara_propria(Jan *j) {
    double a = (j->n_rects > 50 ? 210 : 255) * j->alfa;
    if (j->masc && j->mp_W == j->W && j->mp_H == j->H && j->mp_a == a) return j->masc;
    liberar_mascara(j);
    j->mp = XCreatePixmap(d, overlay, j->W, j->H, 8);
    GC gc = XCreateGC(d, j->mp, 0, NULL);
    XSetForeground(d, gc, 0); XFillRectangle(d, j->mp, gc, 0, 0, j->W, j->H);
    XSetForeground(d, gc, (unsigned long)a);
    if (j->forma_cheia || !j->rects) XFillRectangle(d, j->mp, gc, 0, 0, j->W, j->H);   /* sem forma: a caixa toda, em qualquer tamanho */
    else for (int k = 0; k < j->n_rects; k++) XFillRectangle(d, j->mp, gc, j->rects[k].x, j->rects[k].y, j->rects[k].width, j->rects[k].height);
    XFreeGC(d, gc);
    j->masc = XRenderCreatePicture(d, j->mp, fmt_a8(), 0, NULL);
    j->mp_W = j->W; j->mp_H = j->H; j->mp_a = a;
    return j->masc;
}

/* ── vigias de dano ────────────────────────────────────────────────────────
 * DamageReportDeltaRectangles: o evento ja traz a area (area) e a origem da janela na raiz (geometry),
 * sem XFixesFetchRegion nem XTranslateCoordinates por evento. Delta so reporta area nova: o Subtract
 * (assincrono, em lote) tem que sair ANTES de pintar, senao dano que cai entre o evento e o quadro se perde. */
static void vigiar(Window w, Window topo) {
    int conhecida = 0;
    for (int k = 0; k < n_vigiadas; k++) if (vigiadas[k] == w) conhecida = 1;
    if (!conhecida && n_vigiadas < 1024) {
        vigiadas[n_vigiadas] = w; vig_topo[n_vigiadas] = topo; n_vigiadas++;
        XDamageCreate(d, w, DamageReportDeltaRectangles);
        XSelectInput(d, w, SubstructureNotifyMask);   /* filha nova aqui dentro (aba do Firefox) */
    }
    Window r, pai, *filhos; unsigned n;
    if (XQueryTree(d, w, &r, &pai, &filhos, &n)) {
        for (unsigned i = 0; i < n; i++) vigiar(filhos[i], topo);
        XFree(filhos);
    }
}
static void adotar(Window w) {
    vigiar(w, w);
    XSelectInput(d, w, SubstructureNotifyMask | PropertyChangeMask);   /* PropertyChange: tipo/opacidade mudam por evento */
    if (shape_evento >= 0) XShapeSelectInput(d, w, ShapeNotifyMask);
}
static void pend_subtrair(Damage dm) {
    for (int k = 0; k < n_pend_dmg; k++) if (pend_dmg[k] == dm) return;
    if (n_pend_dmg < 256) pend_dmg[n_pend_dmg++] = dm; else XDamageSubtract(d, dm, 0, 0);
}
static void subtrair_danos(void) { for (int k = 0; k < n_pend_dmg; k++) XDamageSubtract(d, pend_dmg[k], 0, 0); n_pend_dmg = 0; }

static void ressincronizar(void) {   /* lista de janelas de topo confere com o servidor; so em evento inesperado */
    Window r, pai, *f; unsigned n;
    if (!XQueryTree(d, raiz, &r, &pai, &f, &n)) return;
    Jan *nova[MAX_JAN]; int nn = 0;
    for (unsigned i = 0; i < n && nn < MAX_JAN; i++) {
        Jan *j = achar(f[i]);
        if (!j) {
            XWindowAttributes at;
            if (!XGetWindowAttributes(d, f[i], &at)) continue;
            j = novo_jan(f[i], at.x, at.y, at.width + 2 * at.border_width, at.height + 2 * at.border_width, at.border_width);
            if (!j) continue;
            j->eh_overlay = (f[i] == overlay);
            if (!j->eh_overlay) { j->fmt = XRenderFindVisualFormat(d, at.visual); j->attr_ok = 1; }
            if (at.map_state == IsViewable && !j->eh_overlay) { j->mapeada = 1; adotar(f[i]); dano_jan(j); }
        }
        nova[nn++] = j;
    }
    for (int k = 0; k < n_cena; k++) {
        int vivo = 0; for (int m = 0; m < nn; m++) if (nova[m] == cena[k]) vivo = 1;
        if (!vivo) { dano_jan(cena[k]); liberar_jan(cena[k]); }
    }
    memcpy(cena, nova, sizeof(Jan *) * nn); n_cena = nn;
    XFree(f);
}

/* ── consultas que sobram: so quando algo mudou, no inicio do quadro (servidor ocioso) ─────────────────── */
static void garantir_pm(Jan *j) {
    if (j->pm && !renomear) return;
    if (j->pm) liberar_conteudo(j);
    j->pm = XCompositeNameWindowPixmap(d, j->w);
    if (j->pm) j->src = XRenderCreatePicture(d, j->pm, j->fmt, 0, NULL);
    if (verificar && j->pm) {
        Window pr; int px, py; unsigned pw, ph, pbw, pdep;
        if (XGetGeometry(d, j->pm, &pr, &px, &py, &pw, &ph, &pbw, &pdep) && ((int)pw != j->W || (int)ph != j->H)) st_pm_div++;
    }
}
static void amostrar_cor(Jan *j) {
    garantir_pm(j);
    if (!j->pm) return;
    XImage *img = XGetImage(d, j->pm, j->W / 2, j->bw / 2, 1, 1, AllPlanes, ZPixmap);
    if (!img) return;
    unsigned long p = XGetPixel(img, 0, 0); unsigned long rm = img->red_mask, gm = img->green_mask, bm = img->blue_mask;
    XDestroyImage(img);
    j->cor = p; j->cor_ok = 1; j->cor_t = agora_s();
    if (j->cor_pic_ok && j->cor_pic_v == p) return;
    unsigned c[3]; unsigned long ms[3] = { rm, gm, bm };
    for (int k = 0; k < 3; k++) {
        if (ms[k]) { int sh = __builtin_ctzl(ms[k]); unsigned long mx = ms[k] >> sh; c[k] = (unsigned)(((p & ms[k]) >> sh) * 65535 / mx); }
        else c[k] = ((p >> (16 - 8 * k)) & 255) * 257;
    }
    XRenderColor col = { c[0], c[1], c[2], 0xffff };
    if (j->cor_pic) XRenderFreePicture(d, j->cor_pic);
    j->cor_pic = XRenderCreateSolidFill(d, &col); j->cor_pic_v = p; j->cor_pic_ok = 1;
}
static void ler_props(Jan *j) {
    Atom rt; int rf; unsigned long rn, rr; unsigned char *rd = NULL;
    j->eh_dock = 0; j->alfa = 1.0;
    if (XGetWindowProperty(d, j->w, a_tipo, 0, 4, False, XA_ATOM, &rt, &rf, &rn, &rr, &rd) == Success && rd) {
        Atom *tipos = (Atom *)rd;
        for (unsigned long k = 0; k < rn; k++) if (tipos[k] == a_dock || tipos[k] == a_desk || tipos[k] == a_notif) j->eh_dock = 1;
        XFree(rd);
    }
    rd = NULL;
    if (XGetWindowProperty(d, j->w, a_opac, 0, 1, False, XA_CARDINAL, &rt, &rf, &rn, &rr, &rd) == Success && rd) {
        j->alfa = *(unsigned long *)rd / 4294967295.0; XFree(rd);
    }
    rd = NULL; j->fs = 0;
    if (XGetWindowProperty(d, j->w, a_estado, 0, 32, False, XA_ATOM, &rt, &rf, &rn, &rr, &rd) == Success && rd) {
        Atom *es = (Atom *)rd;
        for (unsigned long k = 0; k < rn; k++) if (es[k] == a_fs) j->fs = 1;
        XFree(rd);
    }
    j->props_ok = 1; liberar_mascara(j);
}
static void ler_forma(Jan *j) {
    int n = 0, ordem = 0;
    XRectangle *rs = XShapeGetRectangles(d, j->w, 0, &n, &ordem);
    int iw = j->W - 2 * j->bw, ih = j->H - 2 * j->bw;
    free(j->rects); j->rects = NULL; j->n_rects = 0;
    /* a forma vem sem a borda: compara com o tamanho interno */
    /* com SHAPE ativo, n == 0 = forma VAZIA (nada visivel), nao "sem forma": tratar como cheia desenhava a cortina/janela inteira */
    j->forma_vazia = (shape_evento >= 0 && n == 0);
    j->forma_cheia = !j->forma_vazia && (!rs || (n == 1 && rs[0].x <= 0 && rs[0].y <= 0 && rs[0].width >= iw && rs[0].height >= ih));
    if (rs) {
        j->n_rects = n;
        if (!j->forma_cheia) { j->rects = malloc(sizeof(XRectangle) * n); if (j->rects) memcpy(j->rects, rs, sizeof(XRectangle) * n); else j->n_rects = 0; }
        XFree(rs);
    }
    j->forma_ok = 1; liberar_mascara(j);
}
static int tela_cheia_de(Jan *j) { return j->fs || (j->W >= tela_w && j->H >= tela_h); }
static int tem_borda(Jan *j) { return j->bw > 0 && !tela_cheia_de(j) && j->forma_cheia && !j->eh_dock; }
static void resolver(double agora) {
    if (papel_sujo) {
        Atom tipo; int formato; unsigned long ni, resto; unsigned char *dados = NULL; Pixmap pm_papel = 0;
        if (papel_pic) { XRenderFreePicture(d, papel_pic); papel_pic = 0; }
        if (XGetWindowProperty(d, raiz, a_papel, 0, 1, False, XA_PIXMAP, &tipo, &formato, &ni, &resto, &dados) == Success && dados) {
            pm_papel = *(Pixmap *)dados; XFree(dados);
        }
        if (pm_papel) papel_pic = XRenderCreatePicture(d, pm_papel, fmt_raiz, 0, NULL);
        papel_sujo = 0;
    }
    for (int i = 0; i < n_cena; i++) {
        Jan *j = cena[i];
        if (!j->mapeada || j->eh_overlay) continue;
        int m = 2 * j->bw + 2;
        if (!interseta(j->x - DESLOC(j->bw) - m, j->y - DESLOC(j->bw) - m, j->W + 2 * m, j->H + 2 * m)) continue;
        if (!j->attr_ok) {
            XWindowAttributes at;
            if (!XGetWindowAttributes(d, j->w, &at)) { j->mapeada = 0; continue; }
            j->fmt = XRenderFindVisualFormat(d, at.visual); j->attr_ok = 1;
        }
        if (!j->props_ok) ler_props(j);
        if (!j->forma_ok) ler_forma(j);
        if (tem_borda(j)) {
            if (cor_ms > 0 && j->cor_ok && (agora - j->cor_t) * 1000 > cor_ms) j->cor_ok = 0;
            if (!j->cor_ok) amostrar_cor(j);
        }
    }
}

static void verificar_ordem(void) {   /* TPC_VERIFICAR=1: a ordem local de pilha tem que ser a do servidor */
    Window r, pai, *f; unsigned n;
    if (!XQueryTree(d, raiz, &r, &pai, &f, &n)) return;
    if (XPending(d)) { XFree(f); st_ver_incl++; return; }   /* chegou evento junto com a resposta: o servidor ja esta a frente do que processei */
    int ruim = ((int)n != n_cena);
    for (unsigned i = 0; !ruim && i < n; i++) if (cena[i]->w != f[i]) ruim = 1;
    XFree(f);
    if (ruim) { st_ordem_ruim++; ressincronizar(); }
}

static void pintar_janela(Jan *j, double agora) {
    int W = j->W, H = j->H, bw = j->bw, cheia = tela_cheia_de(j);
    Picture mascara = (!j->forma_cheia || cheia || j->eh_dock) ? mascara_propria(j) : masc_obter(0, W, H, 0);
    double idade;
    if (!j->nasceu) { j->nasceu = agora; idade = 0; } else idade = agora - j->nasceu;
    double escala = 1.0;
    if (animar && abrir_s > 0 && idade < abrir_s && !cheia && j->forma_cheia && !j->eh_dock) {
        double t = idade / abrir_s, ease = 1 - (1 - t) * (1 - t);
        escala = 0.955 + 0.045 * ease;
        somar_caixa(j->x - DESLOC(bw), j->y - DESLOC(bw), W, H, bw);   /* animacao de abrir: pede o proximo quadro */
    }
    int dw = (int)(W * escala), dh = (int)(H * escala);
    int dx = j->x - DESLOC(bw) + (W - dw) / 2, dy = j->y - DESLOC(bw) + (H - dh) / 2;
    if (j->slide_t0 > 0) {                        /* TPC_SLIDE_MS: o pixmap ja esta no tamanho final; so desliza ate o destino */
        double t = (agora - j->slide_t0) / slide_s;
        if (t >= 1.0) j->slide_t0 = 0;
        else {
            double r = (1 - t) * (1 - t) * (1 - t);          /* ease-out cubico: fracao que falta */
            int sx = (int)(j->ax * r), sy = (int)(j->ay * r);
            dx += sx; dy += sy;
            /* proximo quadro: da posicao atual ate o destino */
            somar_caixa(j->x - DESLOC(bw) + (sx < 0 ? sx : 0), j->y - DESLOC(bw) + (sy < 0 ? sy : 0), W + abs(sx), H + abs(sy), bw);
        }
    }
    if (escala < 1.0) {
        double s = 1.0 / escala;
        XTransform tr = {{{XDoubleToFixed(s), 0, 0}, {0, XDoubleToFixed(s), 0}, {0, 0, XDoubleToFixed(1)}}};
        XRenderSetPictureTransform(d, j->src, &tr); XRenderSetPictureTransform(d, mascara, &tr); j->src_transf = 1;
    } else if (j->src_transf) {                   /* Picture em cache: volta a identidade quando a animacao acaba */
        XTransform idt = {{{XDoubleToFixed(1), 0, 0}, {0, XDoubleToFixed(1), 0}, {0, 0, XDoubleToFixed(1)}}};
        XRenderSetPictureTransform(d, j->src, &idt); j->src_transf = 0;
    }
    XRenderComposite(d, PictOpOver, j->src, mascara, pic_fundo, 0, 0, 0, 0, dx, dy, dw, dh);
    if (escala < 1.0) {
        XTransform idt = {{{XDoubleToFixed(1), 0, 0}, {0, XDoubleToFixed(1), 0}, {0, 0, XDoubleToFixed(1)}}};
        XRenderSetPictureTransform(d, mascara, &idt);
    }
    if (!tem_borda(j) || !j->cor_ok) return;
    if (escala >= 1.0) {                          /* regime normal: anel em cache + cor solida, tudo XRender (sem desenho core de linha larga) */
        XRenderComposite(d, PictOpOver, j->cor_pic, masc_obter(1, W, H, bw), pic_fundo, 0, 0, 0, 0, dx, dy, W, H);
    } else {                                      /* so nos ~5 quadros da animacao de abrir: o mesmo desenho de antes, escalado */
        int R = raio(W, H), x0 = dx + bw / 2, y0 = dy + bw / 2, w2 = dw - bw, h2 = dh - bw, r2 = (int)(R * escala) - bw / 2;
        XSetClipRectangles(d, gc_borda, 0, 0, fq, nfq, Unsorted);
        XSetForeground(d, gc_borda, j->cor);
        XSetLineAttributes(d, gc_borda, bw, LineSolid, CapRound, JoinRound);
        desenhar_anel(fundo_pm, gc_borda, x0, y0, w2, h2, r2);
    }
}

/* ── motion blur falso do mouse ──────────────────────────────────────────── */
typedef struct { int deviceid; int mask_len; unsigned char *mask; } XIEventMask;
static int (*xi_query_version)(Display *, int *, int *) = NULL;
static int (*xi_select_events)(Display *, Window, XIEventMask *, int) = NULL;
#define XI_ALL_MASTER_DEVICES 1
#define XI_RAW_BUTTON_PRESS 15
#define XI_RAW_BUTTON_RELEASE 16
#define XI_RAW_MOTION 17
static void consultar_forma(double agora);
static void ligar_mouse_blur(void) {
    if (mouse_intensidade <= 0) mouse_blur = 0;
    if (cursor_proprio) {   /* sem XFixes >= 4 nao ha HideCursor: nao oculta nada */
        int fev, ferr, fmaj = 0, fmin = 0;
        if (!XFixesQueryExtension(d, &fev, &ferr) || !XFixesQueryVersion(d, &fmaj, &fmin) || fmaj < 4)
            cursor_proprio = 0;
        else xfixes_evento = fev;   /* XFixesCursorNotify = base + 1 */
    }
    if (!mouse_blur && !cursor_proprio) return;
    void *lib = dlopen("libXi.so.6", RTLD_LAZY | RTLD_LOCAL);
    if (!lib) lib = dlopen("libXi.so", RTLD_LAZY | RTLD_LOCAL);
    if (!lib) { mouse_blur = 0; cursor_proprio = 0; return; }   /* sem rastreio, nunca ocultar */
    xi_query_version = (int (*)(Display *, int *, int *))dlsym(lib, "XIQueryVersion");
    xi_select_events = (int (*)(Display *, Window, XIEventMask *, int))dlsym(lib, "XISelectEvents");
    int maior = 2, menor = 0, ev, err;
    if (!xi_query_version || !xi_select_events || !XQueryExtension(d, "XInputExtension", &xi_opcode, &ev, &err) ||
        xi_query_version(d, &maior, &menor) != Success) { mouse_blur = 0; cursor_proprio = 0; xi_opcode = -1; return; }
    unsigned char mascara[(XI_RAW_MOTION + 7) / 8];
    memset(mascara, 0, sizeof mascara);
    mascara[XI_RAW_MOTION >> 3] |= 1 << (XI_RAW_MOTION & 7);
    if (cursor_proprio) {   /* clique sem mexer tambem acorda: esmagar/pegar precisam do instante */
        mascara[XI_RAW_BUTTON_PRESS >> 3] |= 1 << (XI_RAW_BUTTON_PRESS & 7);
        mascara[XI_RAW_BUTTON_RELEASE >> 3] |= 1 << (XI_RAW_BUTTON_RELEASE & 7);
    }
    XIEventMask em = { XI_ALL_MASTER_DEVICES, (int)sizeof mascara, mascara };
    if (xi_select_events(d, raiz, &em, 1) != Success) { mouse_blur = 0; cursor_proprio = 0; xi_opcode = -1; return; }
    if (cursor_proprio && cursor_formas) {
        XFixesSelectCursorInput(d, raiz, XFixesDisplayCursorNotifyMask);
        consultar_forma(agora_s());   /* forma inicial, antes do primeiro quadro */
    }
    if (cursor_proprio) {   /* posicao inicial: a seta ja nasce no lugar certo no primeiro quadro */
        Window r, filha; int x, y, wx, wy; unsigned mascara;
        if (XQueryPointer(d, raiz, &r, &filha, &x, &y, &wx, &wy, &mascara)) {
            mouse_tem_pos = 1; mouse_x = x; mouse_y = y; mouse_pos_t = agora_s();
        }
    }
}
static void dano_fantasmas(void) {
    for (int i = 0; i < n_fantasmas; i++)
        somar_dano(fantasmas[i].x - fantasmas[i].r, fantasmas[i].y - fantasmas[i].r,
                   2 * fantasmas[i].r, 2 * fantasmas[i].r);
}
static void dano_cursor(int x, int y) { somar_dano(x - 28, y - 28, 56, 56); }   /* caixa folgada: forma fofa + inclinacao/pop vazam da tela 32 */
/* Nome do cursor -> nossa forma. Cobre os nomes classicos do X (hand2, xterm, sb_h_double_arrow),
   os do Xcursor/CSS que navegador e GTK usam (pointer, text, grab, ew-resize) e os do Adwaita.
   Nome vazio/desconhecido = bitmap proprio ou invisivel do app (Lichess): vira a nossa seta, pra
   o mouse nunca sumir (ver cursor_desconhecido_nativo). */
static int classificar_forma(const char *nome) {
    if (!nome || !nome[0]) return FORMA_DESCONHECIDA;
    static const struct { const char *nome; int forma; } tab[] = {
        {"left_ptr", FORMA_SETA}, {"default", FORMA_SETA}, {"arrow", FORMA_SETA},
        {"top_left_arrow", FORMA_SETA}, {"center_ptr", FORMA_SETA}, {"right_ptr", FORMA_SETA},
        {"none", FORMA_SETA}, {"blank", FORMA_SETA},   /* cursor invisivel do app: a nossa seta fica */
        {"hand", FORMA_MAO}, {"hand1", FORMA_MAO}, {"hand2", FORMA_MAO}, {"pointer", FORMA_MAO},
        {"pointing_hand", FORMA_MAO},
        {"text", FORMA_TEXTO}, {"xterm", FORMA_TEXTO}, {"ibeam", FORMA_TEXTO}, {"vertical-text", FORMA_TEXTO},
        {"grab", FORMA_PEGAR}, {"openhand", FORMA_PEGAR}, {"grabbing", FORMA_PEGANDO}, {"closedhand", FORMA_PEGANDO},
        {"move", FORMA_MOVER}, {"fleur", FORMA_MOVER}, {"all-scroll", FORMA_MOVER}, {"size_all", FORMA_MOVER},
        {"ew-resize", FORMA_REDIM_H}, {"col-resize", FORMA_REDIM_H}, {"e-resize", FORMA_REDIM_H},
        {"w-resize", FORMA_REDIM_H}, {"sb_h_double_arrow", FORMA_REDIM_H}, {"h_double_arrow", FORMA_REDIM_H},
        {"left_side", FORMA_REDIM_H}, {"right_side", FORMA_REDIM_H}, {"size_hor", FORMA_REDIM_H},
        {"ns-resize", FORMA_REDIM_V}, {"row-resize", FORMA_REDIM_V}, {"n-resize", FORMA_REDIM_V},
        {"s-resize", FORMA_REDIM_V}, {"sb_v_double_arrow", FORMA_REDIM_V}, {"v_double_arrow", FORMA_REDIM_V},
        {"top_side", FORMA_REDIM_V}, {"bottom_side", FORMA_REDIM_V}, {"size_ver", FORMA_REDIM_V},
        {"nwse-resize", FORMA_DIAG1}, {"nw-resize", FORMA_DIAG1}, {"se-resize", FORMA_DIAG1},
        {"top_left_corner", FORMA_DIAG1}, {"bottom_right_corner", FORMA_DIAG1}, {"size_fdiag", FORMA_DIAG1},
        {"nesw-resize", FORMA_DIAG2}, {"ne-resize", FORMA_DIAG2}, {"sw-resize", FORMA_DIAG2},
        {"top_right_corner", FORMA_DIAG2}, {"bottom_left_corner", FORMA_DIAG2}, {"size_bdiag", FORMA_DIAG2},
        {"wait", FORMA_ESPERA}, {"watch", FORMA_ESPERA},
        {"progress", FORMA_SETA_ESPERA}, {"left_ptr_watch", FORMA_SETA_ESPERA},
        {"not-allowed", FORMA_PROIBIDO}, {"no-drop", FORMA_PROIBIDO}, {"forbidden", FORMA_PROIBIDO},
        {"crossed_circle", FORMA_PROIBIDO},
        {"help", FORMA_AJUDA}, {"question_arrow", FORMA_AJUDA}, {"whats_this", FORMA_AJUDA},
        {"left_ptr_help", FORMA_AJUDA},
        {"crosshair", FORMA_CRUZ}, {"cross", FORMA_CRUZ}, {"cell", FORMA_CRUZ}, {"tcross", FORMA_CRUZ},
        {"plus", FORMA_CRUZ},
    };
    for (unsigned i = 0; i < sizeof tab / sizeof tab[0]; i++)
        if (!strcmp(nome, tab[i].nome)) return tab[i].forma;
    return FORMA_DESCONHECIDA;
}
static void definir_forma_nome(const char *nome, double agora) {
    int f = cursor_formas ? classificar_forma(nome) : FORMA_SETA;
    if (f == FORMA_DESCONHECIDA && !cursor_desconhecido_nativo) f = FORMA_SETA;
    if (f == cursor_forma) return;
    cursor_forma = f; cursor_forma_t = agora; cursor_mexeu_t = agora;   /* acorda os quadros pro pop */
    if (mouse_tem_pos) dano_cursor(mouse_x, mouse_y);
}
static void consultar_forma(double agora) {
    XFixesCursorImage *im = XFixesGetCursorImage(d);
    if (im) { definir_forma_nome(im->name, agora); XFree(im); }
    cursor_forma_check_t = agora;
}
static int cursor_arrastando(void) {   /* botao apertado ou forma de mover/redimensionar: acompanhar sem depender de evento */
    return cursor_proprio && (cursor_pressionado || cursor_forma == FORMA_MOVER ||
           (cursor_forma >= FORMA_REDIM_H && cursor_forma <= FORMA_DIAG2));
}
static void amostrar_mouse(double agora) {
    if (!mouse_blur && !cursor_proprio) return;
    /* Com o botao apertado (grab de mover/redimensionar, arrastar peca ou texto) o evento bruto
       pode nao chegar: consulta a posicao direto, no maximo na grade do cursor. Sem isto a nossa
       imagem ficava parada o arrasto inteiro e so pulava pra mao ao soltar. */
    /* Rede de seguranca anti ovo-e-galinha: se o evento bruto do aperto se perder no grab,
       cursor_pressionado nunca liga e o polling de arrasto nunca comeca. Com cursor proprio,
       uma consulta a cada 100 ms garante descobrir o aperto (depois disso, grade do cursor). */
    int forcada = cursor_arrastando() ? agora - mouse_amostra_t >= quadro_cursor_s
                                      : cursor_proprio && agora - mouse_amostra_t >= 0.1;
    if (!mouse_sujo && !forcada) return;
    mouse_sujo = 0;
    mouse_amostra_t = agora;
    Window r, filha; int x, y, wx, wy; unsigned mascara;
    if (!XQueryPointer(d, raiz, &r, &filha, &x, &y, &wx, &wy, &mascara)) return;
    if (cursor_proprio) {
        /* Qualquer botao conta: no JWM, mover e Super+esquerdo (1) e REDIMENSIONAR e
           Super+direito (3). So olhar o Button1 fazia o cursor congelar o resize inteiro
           (forma continua seta no grab, entao nem a forma salvava) e pular ao soltar. */
        int apertado = (mascara & (Button1Mask | Button2Mask | Button3Mask |
                                   Button4Mask | Button5Mask)) != 0;
        if (apertado != cursor_pressionado) {   /* esmagar ao apertar, mola ao soltar, pegar vira pegando */
            cursor_pressionado = apertado;
            if (!apertado) cursor_solta_t = agora;
            dano_cursor(x, y); cursor_mexeu_t = agora;
        }
        /* rede de seguranca: se um aviso de forma se perder, reamostra no maximo 1x/s enquanto mexe */
        if (cursor_formas && agora - cursor_forma_check_t > 1.0) consultar_forma(agora);
    }
    if (!mouse_tem_pos) {
        mouse_tem_pos = 1; mouse_x = x; mouse_y = y; mouse_pos_t = agora;
        if (cursor_proprio) dano_cursor(x, y);
        return;
    }
    double dt = agora - mouse_pos_t;
    int dx = x - mouse_x, dy = y - mouse_y;
    if (cursor_proprio && dt > 0 && dt <= 0.25)
        cursor_vel_x = cursor_vel_x * 0.55 + (dx / dt) * 0.45;   /* suavizada: alimenta a inclinacao */
    double dist = sqrt((double)dx * dx + (double)dy * dy);
    if (cursor_proprio && (dx || dy)) { dano_cursor(mouse_x, mouse_y); dano_cursor(x, y); cursor_mexeu_t = agora; }
    mouse_x = x; mouse_y = y; mouse_pos_t = agora;
    if (!mouse_blur) return;
    if (dt <= 0 || dt > 0.25 || dist < 3) return;      /* parado, lento ou salto (warp): sem rastro */
    double vel = dist / dt;                            /* px/s */
    if (vel < 450) return;                             /* so movimento rapido ganha blur */
    double forca = (vel - 450) / 2200.0;
    if (forca > 1) forca = 1;
    int passos = (int)(dist / 14);
    if (passos < 1) passos = 1;
    if (passos > 8) passos = 8;
    for (int k = passos; k >= 1; k--) {               /* do mais velho (atras) ao mais novo */
        if (n_fantasmas == MAX_FANTASMA) { memmove(fantasmas, fantasmas + 1, sizeof fantasmas[0] * (MAX_FANTASMA - 1)); n_fantasmas--; }
        double f = (double)k / (passos + 1);
        fantasmas[n_fantasmas].x = (int)(x - dx * f);
        fantasmas[n_fantasmas].y = (int)(y - dy * f);
        fantasmas[n_fantasmas].r = 9 + (int)(8 * forca);
        fantasmas[n_fantasmas].nasceu = agora - mouse_blur_s * f * 0.5;
        fantasmas[n_fantasmas].forca = forca * (1.0 - 0.45 * f);
        n_fantasmas++;
    }
    dano_fantasmas();
}
static Picture mascara_mouse(void) {
    if (mouse_mascara) return mouse_mascara;
    Pixmap pm = XCreatePixmap(d, overlay, 32, 32, 8);
    GC gc = XCreateGC(d, pm, 0, NULL);
    XSetForeground(d, gc, 0);
    XFillRectangle(d, pm, gc, 0, 0, 32, 32);
    for (int r = 16; r >= 1; r--) {                    /* alfa radial: centro forte, borda some */
        double f = 1.0 - (double)r / 17.0;
        XSetForeground(d, gc, (unsigned long)(255 * f * f));
        XFillArc(d, pm, gc, 16 - r, 16 - r, 2 * r, 2 * r, 0, 360 * 64);
    }
    XFreeGC(d, gc);
    XRenderPictFormat *fmt = XRenderFindStandardFormat(d, PictStandardA8);
    mouse_mascara = XRenderCreatePicture(d, pm, fmt, 0, NULL);
    XFreePixmap(d, pm);
    return mouse_mascara;
}
static void pintar_mouse(double agora) {
    if (!mouse_blur || !n_fantasmas) return;
    Picture masc = mascara_mouse();
    int vivos = 0;
    for (int i = 0; i < n_fantasmas; i++) {
        double idade = agora - fantasmas[i].nasceu;
        if (idade >= mouse_blur_s) continue;
        double vida = 1.0 - idade / mouse_blur_s;
        double alfa = 0.07 * mouse_intensidade * fantasmas[i].forca * vida * vida;
        if (alfa < 0.004) continue;
        XRenderColor cor = { 0xffff, 0xffff, 0xffff, (unsigned short)(alfa * 0xffff) };
        Picture fonte = XRenderCreateSolidFill(d, &cor);
        int r = fantasmas[i].r;
        /* mascara 32x32 escalada para 2r: transformacao e da mascara, nao da fonte solida */
        double esc = 32.0 / (2.0 * r);
        XTransform tr = {{{XDoubleToFixed(esc), 0, 0}, {0, XDoubleToFixed(esc), 0}, {0, 0, XDoubleToFixed(1)}}};
        XRenderSetPictureTransform(d, masc, &tr);
        XRenderComposite(d, PictOpOver, fonte, masc, pic_fundo, 0, 0, 0, 0,
                         fantasmas[i].x - r, fantasmas[i].y - r, 2 * r, 2 * r);
        XRenderFreePicture(d, fonte);
        fantasmas[vivos++] = fantasmas[i];
    }
    n_fantasmas = vivos;
    if (n_fantasmas) dano_fantasmas();   /* proximo quadro apaga/redesenha mais fraco; o ultimo apaga de vez */
}

/* ── desenho das formas do cursor ──────────────────────────────────────────
 * Cada forma e avaliada por pixel (primitivas: capsula, circulo, elipse, poligono) com
 * supersampling 3x3 e guardada em cache: desenhar custa uma vez por forma, pintar e so
 * compor a imagem com transformacao (escala do pop/esmagar + inclinacao da velocidade).
 * Camadas: contorno preto grosso, corpo branco, joia na cor do tema (cursor_cor). */
static double dist_seg(double px, double py, double x1, double y1, double x2, double y2) {
    double vx = x2 - x1, vy = y2 - y1, L = vx * vx + vy * vy;
    double t = L > 0 ? ((px - x1) * vx + (py - y1) * vy) / L : 0;
    if (t < 0) t = 0;
    if (t > 1) t = 1;
    double dx = px - (x1 + t * vx), dy = py - (y1 + t * vy);
    return sqrt(dx * dx + dy * dy);
}
static int capsula(double x, double y, double x1, double y1, double x2, double y2, double r) {
    return dist_seg(x, y, x1, y1, x2, y2) <= r;
}
static int circulo(double x, double y, double cx, double cy, double r) {
    double dx = x - cx, dy = y - cy;
    return dx * dx + dy * dy <= r * r;
}
static int elipse(double x, double y, double cx, double cy, double rx, double ry) {
    double dx = (x - cx) / rx, dy = (y - cy) / ry;
    return dx * dx + dy * dy <= 1;
}
static int poligono(double x, double y, const double pol[][2], int n) {
    int dentro = 0;
    for (int i = 0, j = n - 1; i < n; j = i++) {
        double xi = pol[i][0], yi = pol[i][1], xj = pol[j][0], yj = pol[j][1];
        if ((yi > y) != (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) dentro = !dentro;
    }
    return dentro;
}
static unsigned int cor_forma(int forma, double x, double y) {
    const unsigned int PRETO = 0xff11131aU, BRANCO = 0xffffffffU, VERMELHO = 0xffd64545U;
    unsigned int joia_cor = 0xff000000U | (unsigned int)(cursor_cor & 0xffffffUL);
    int fora = 0, dentro = 0, joia = 0, risco = 0, vermelho = 0;
    /* seta fofa e decidida, no tamanho da maozinha: poligono gordo + capsulas nas bordas
       arredondando cada canto (a antiga era pequena e fina perto das outras formas) */
    static const double seta_fora[7][2] = {{4,2},{4,27},{11,20},{15,30},{20,28},{16,18},{26,18}};
    static const double seta_dentro[7][2] = {{7,7},{7,22},{11.5,17},{15,26.5},{17.5,25.5},{14.5,15.5},{22,15.5}};
    switch (forma) {
    case FORMA_SETA: case FORMA_SETA_ESPERA: case FORMA_AJUDA:
        fora = poligono(x, y, seta_fora, 7);
        dentro = poligono(x, y, seta_dentro, 7);
        for (int k = 0; k < 7; k++) {
            int j = (k + 1) % 7;
            fora = fora || capsula(x, y, seta_fora[k][0], seta_fora[k][1], seta_fora[j][0], seta_fora[j][1], 2.3);
            dentro = dentro || capsula(x, y, seta_dentro[k][0], seta_dentro[k][1], seta_dentro[j][0], seta_dentro[j][1], 1.7);
        }
        joia = circulo(x, y, 10, 11, 2.7);
        if (forma == FORMA_AJUDA) {   /* "?" na cor do tema, canto inferior direito */
            double dx = x - 23, dy = y - 19, dist = sqrt(dx * dx + dy * dy);
            int arco = dist >= 2.6 && dist <= 5.2 && !(dx < -1 && dy > 1);
            int haste = capsula(x, y, 23, 22, 23, 25, 1.7);
            int ponto = circulo(x, y, 23, 28.5, 1.9);
            if (arco || haste || ponto) return joia_cor;
            double dx2 = x - 23, dy2 = y - 19, dist2 = sqrt(dx2 * dx2 + dy2 * dy2);
            if ((dist2 >= 1.2 && dist2 <= 6.6 && !(dx2 < -1 && dy2 > 1)) ||
                capsula(x, y, 23, 22, 23, 25, 3.1) || circulo(x, y, 23, 28.5, 3.3)) fora = 1;
        }
        break;
    case FORMA_MAO:   /* link: indicador esticado, resto dobrado */
        fora = capsula(x, y, 13, 5, 13, 15, 4.6) || capsula(x, y, 17.5, 9, 17.5, 15, 4.2) ||
               capsula(x, y, 21.5, 10, 21.5, 15, 4.0) || capsula(x, y, 25, 12, 25, 16, 3.7) ||
               capsula(x, y, 8, 20, 12.5, 15, 4.4) || elipse(x, y, 16.5, 20, 9.5, 8.5);
        dentro = capsula(x, y, 13, 5, 13, 15, 3.0) || capsula(x, y, 17.5, 9, 17.5, 15, 2.6) ||
                 capsula(x, y, 21.5, 10, 21.5, 15, 2.4) || capsula(x, y, 25, 12, 25, 16, 2.1) ||
                 capsula(x, y, 8, 20, 12.5, 15, 2.8) || elipse(x, y, 16.5, 20, 7.9, 6.9);
        risco = capsula(x, y, 15.3, 9, 15.3, 14, 0.7) || capsula(x, y, 19.5, 10, 19.5, 14, 0.7) ||
                capsula(x, y, 23.3, 12, 23.3, 15, 0.7);
        joia = circulo(x, y, 17, 21, 2.8);
        break;
    case FORMA_PEGAR:   /* mao aberta, pronta pra agarrar */
        fora = capsula(x, y, 8.5, 8, 8.5, 16, 4.3) || capsula(x, y, 13, 6, 13, 16, 4.3) ||
               capsula(x, y, 17.5, 7, 17.5, 16, 4.3) || capsula(x, y, 22, 9, 22, 16, 4.0) ||
               capsula(x, y, 25.5, 19, 21.5, 15, 4.2) || elipse(x, y, 15, 21, 9.5, 8);
        dentro = capsula(x, y, 8.5, 8, 8.5, 16, 2.7) || capsula(x, y, 13, 6, 13, 16, 2.7) ||
                 capsula(x, y, 17.5, 7, 17.5, 16, 2.7) || capsula(x, y, 22, 9, 22, 16, 2.4) ||
                 capsula(x, y, 25.5, 19, 21.5, 15, 2.6) || elipse(x, y, 15, 21, 7.9, 6.4);
        risco = capsula(x, y, 10.8, 8, 10.8, 15, 0.7) || capsula(x, y, 15.3, 7, 15.3, 15, 0.7) ||
                capsula(x, y, 19.8, 9, 19.8, 15, 0.7);
        joia = circulo(x, y, 15, 22, 2.8);
        break;
    case FORMA_PEGANDO:   /* punho fechado agarrando */
        fora = elipse(x, y, 16, 19, 10, 9) ||
               circulo(x, y, 10, 12, 4.6) || circulo(x, y, 14.5, 11, 4.6) ||
               circulo(x, y, 19, 11, 4.6) || circulo(x, y, 23.5, 12.5, 4.3) ||
               capsula(x, y, 9, 22, 17, 17, 4.4);
        dentro = elipse(x, y, 16, 19, 8.4, 7.4) ||
                 circulo(x, y, 10, 12, 3.0) || circulo(x, y, 14.5, 11, 3.0) ||
                 circulo(x, y, 19, 11, 3.0) || circulo(x, y, 23.5, 12.5, 2.7) ||
                 capsula(x, y, 9, 22, 17, 17, 2.8);
        risco = capsula(x, y, 12.3, 9, 12.3, 14, 0.7) || capsula(x, y, 16.8, 8.5, 16.8, 13.5, 0.7) ||
                capsula(x, y, 21.3, 10, 21.3, 14.5, 0.7);
        joia = circulo(x, y, 18, 21, 2.8);
        break;
    case FORMA_TEXTO:   /* I de selecionar/editar texto, redondo e grosso como o resto */
        fora = capsula(x, y, 9, 6, 23, 6, 3.4) || capsula(x, y, 9, 26, 23, 26, 3.4) ||
               capsula(x, y, 16, 6, 16, 26, 3.6);
        dentro = capsula(x, y, 9, 6, 23, 6, 1.9) || capsula(x, y, 9, 26, 23, 26, 1.9) ||
                 capsula(x, y, 16, 6, 16, 26, 2.1);
        joia = circulo(x, y, 16, 16, 2.6);
        break;
    case FORMA_MOVER: {   /* quatro setas */
        static const double cab[4][3][2] = {
            {{16,2},{11,9},{21,9}}, {{16,30},{11,23},{21,23}},
            {{2,16},{9,11},{9,21}}, {{30,16},{23,11},{23,21}} };
        fora = capsula(x, y, 16, 5, 16, 27, 4.1) || capsula(x, y, 5, 16, 27, 16, 4.1);
        dentro = capsula(x, y, 16, 5, 16, 27, 2.5) || capsula(x, y, 5, 16, 27, 16, 2.5);
        for (int k = 0; k < 4; k++) {
            static const double cab_dentro[4][3][2] = {
                {{16,3.8},{12.2,8.8},{19.8,8.8}}, {{16,28.2},{12.2,23.2},{19.8,23.2}},
                {{3.8,16},{8.8,12.2},{8.8,19.8}}, {{28.2,16},{23.2,12.2},{23.2,19.8}} };
            fora = fora || poligono(x, y, cab[k], 3);
            dentro = dentro || poligono(x, y, cab_dentro[k], 3);
        }
        joia = circulo(x, y, 16, 16, 2.9);
        break; }
    case FORMA_REDIM_H: case FORMA_REDIM_V: case FORMA_DIAG1: case FORMA_DIAG2: {
        double ax, ay, bx, by;   /* eixo da seta dupla */
        if (forma == FORMA_REDIM_H) { ax = 6; ay = 16; bx = 26; by = 16; }
        else if (forma == FORMA_REDIM_V) { ax = 16; ay = 6; bx = 16; by = 26; }
        else if (forma == FORMA_DIAG1) { ax = 9; ay = 9; bx = 23; by = 23; }
        else { ax = 23; ay = 9; bx = 9; by = 23; }
        double vx = bx - ax, vy = by - ay, L = sqrt(vx * vx + vy * vy);
        vx /= L; vy /= L;
        double px = -vy, py = vx;   /* perpendicular */
        double ponta_a[3][2] = {{ax - vx * 4.5, ay - vy * 4.5}, {ax + px * 6, ay + py * 6}, {ax - px * 6, ay - py * 6}};
        double ponta_b[3][2] = {{bx + vx * 4.5, by + vy * 4.5}, {bx + px * 6, by + py * 6}, {bx - px * 6, by - py * 6}};
        double ponta_a2[3][2] = {{ax - vx * 3.8, ay - vy * 3.8}, {ax + px * 4.9, ay + py * 4.9}, {ax - px * 4.9, ay - py * 4.9}};
        double ponta_b2[3][2] = {{bx + vx * 3.8, by + vy * 3.8}, {bx + px * 4.9, by + py * 4.9}, {bx - px * 4.9, by - py * 4.9}};
        fora = capsula(x, y, ax, ay, bx, by, 4.3) || poligono(x, y, ponta_a, 3) || poligono(x, y, ponta_b, 3);
        dentro = capsula(x, y, ax, ay, bx, by, 2.7) || poligono(x, y, ponta_a2, 3) || poligono(x, y, ponta_b2, 3);
        joia = circulo(x, y, 16, 16, 2.8);
        break; }
    case FORMA_ESPERA: {   /* anel; os pontinhos girando sao pintados por cima, animados */
        double dx = x - 16, dy = y - 16, dist = sqrt(dx * dx + dy * dy);
        fora = dist <= 12.5;
        dentro = dist <= 10.8;
        joia = dist <= 3.2;
        break; }
    case FORMA_PROIBIDO: {
        double dx = x - 16, dy = y - 16, dist = sqrt(dx * dx + dy * dy);
        fora = dist <= 13;
        dentro = dist <= 11.4;
        vermelho = (dist >= 8.2 && dist <= 11.4) || capsula(x, y, 8.5, 23.5, 23.5, 8.5, 2.6);
        break; }
    case FORMA_CRUZ: {   /* mira de selecionar area */
        double dx = x - 16, dy = y - 16, dist = sqrt(dx * dx + dy * dy);
        fora = capsula(x, y, 16, 4, 16, 28, 3.5) || capsula(x, y, 4, 16, 28, 16, 3.5) ||
               (dist >= 7 && dist <= 11.4);
        dentro = capsula(x, y, 16, 4, 16, 28, 2.0) || capsula(x, y, 4, 16, 28, 16, 2.0) ||
                 (dist >= 8.4 && dist <= 9.9);
        joia = dist <= 2.7;
        break; }
    default:
        fora = poligono(x, y, seta_fora, 7);
        dentro = poligono(x, y, seta_dentro, 7);
        break;
    }
    if (vermelho) return VERMELHO;
    if (joia && dentro) return joia_cor;
    if (risco && dentro) return PRETO;
    if (dentro) return BRANCO;
    if (fora) return PRETO;
    return 0;
}
static Picture imagem_cursor(int forma) {
    if (cursor_pics[forma]) return cursor_pics[forma];
    cursor_pms[forma] = XCreatePixmap(d, overlay, CUR_W, CUR_H, 32);
    /* pixels calculados aqui com supersampling 3x3, alfa premultiplicado (o que o XRender espera) */
    unsigned int pixels[CUR_W * CUR_H];
    for (int y = 0; y < CUR_H; y++) for (int x = 0; x < CUR_W; x++) {
        double a = 0, r = 0, g = 0, b = 0;
        for (int sy = 0; sy < 3; sy++) for (int sx = 0; sx < 3; sx++) {
            unsigned int cor = cor_forma(forma, x + (sx + 0.5) / 3, y + (sy + 0.5) / 3);
            double alfa = (cor >> 24) / 255.0;
            a += alfa;
            r += ((cor >> 16) & 0xff) * alfa;
            g += ((cor >> 8) & 0xff) * alfa;
            b += (cor & 0xff) * alfa;
        }
        pixels[y * CUR_W + x] = ((unsigned int)(a / 9 * 255) << 24) |
                                ((unsigned int)(r / 9) << 16) | ((unsigned int)(g / 9) << 8) |
                                (unsigned int)(b / 9);
    }
    XImage img; memset(&img, 0, sizeof img);
    img.width = CUR_W; img.height = CUR_H; img.format = ZPixmap; img.data = (char *)pixels;
    img.byte_order = LSBFirst; img.bitmap_unit = 32; img.bitmap_bit_order = LSBFirst;
    img.bitmap_pad = 32; img.depth = 32; img.bytes_per_line = CUR_W * 4; img.bits_per_pixel = 32;
    GC gc = XCreateGC(d, cursor_pms[forma], 0, NULL);
    XPutImage(d, cursor_pms[forma], gc, &img, 0, 0, 0, 0, CUR_W, CUR_H);
    XFreeGC(d, gc);
    cursor_pics[forma] = XRenderCreatePicture(d, cursor_pms[forma],
                                              XRenderFindStandardFormat(d, PictStandardARGB32), 0, NULL);
    XRenderSetPictureFilter(d, cursor_pics[forma], "bilinear", NULL, 0);
    return cursor_pics[forma];
}
/* ha animacao viva pedindo quadro? rapido=1 pede a grade TPC_CURSOR_HZ; o giro da espera
   contenta-se com a grade normal. Parado e sem animacao, o TPC volta a dormir. */
static int cursor_anim_ativo(double agora, int *rapido) {
    *rapido = 0;
    if (!cursor_proprio || !mouse_tem_pos || cursor_forma == FORMA_DESCONHECIDA) return 0;
    if (cursor_forma == FORMA_ESPERA || cursor_forma == FORMA_SETA_ESPERA) return 1;
    if (!cursor_anim) return 0;
    if (agora - cursor_forma_t < 0.22) { *rapido = 1; return 1; }          /* pop da troca de forma */
    if (cursor_solta_t > 0 && agora - cursor_solta_t < 0.3) { *rapido = 1; return 1; }   /* mola do clique */
    if (fabs(cursor_vel_x) > 250 && agora - cursor_mexeu_t < 0.35) { *rapido = 1; return 1; }   /* inclinacao assentando */
    return 0;
}
static void pintar_giro(double cx, double cy, double raio, double agora) {
    Picture masc = mascara_mouse();
    for (int k = 0; k < 8; k++) {   /* 8 pontinhos na cor do tema, cabeca girando */
        double ang = agora * 6.0 - k * 0.7853981633974483;
        double vida = 1.0 - k / 8.0;
        XRenderColor cor = { (unsigned short)(((cursor_cor >> 16) & 0xff) * 0x101),
                             (unsigned short)(((cursor_cor >> 8) & 0xff) * 0x101),
                             (unsigned short)((cursor_cor & 0xff) * 0x101),
                             (unsigned short)(0.85 * vida * vida * 0xffff) };
        Picture fonte = XRenderCreateSolidFill(d, &cor);
        int tam = 7;
        double esc = 32.0 / tam;
        XTransform tr = {{{XDoubleToFixed(esc), 0, 0}, {0, XDoubleToFixed(esc), 0}, {0, 0, XDoubleToFixed(1)}}};
        XRenderSetPictureTransform(d, masc, &tr);
        XRenderComposite(d, PictOpOver, fonte, masc, pic_fundo, 0, 0, 0, 0,
                         (int)(cx + cos(ang) * raio) - tam / 2, (int)(cy + sin(ang) * raio) - tam / 2, tam, tam);
        XRenderFreePicture(d, fonte);
    }
}
static void pintar_cursor(double agora) {
    if (!cursor_proprio || !mouse_tem_pos || cursor_forma == FORMA_DESCONHECIDA) return;
    int forma = cursor_forma;
    if (forma == FORMA_PEGAR && cursor_pressionado) forma = FORMA_PEGANDO;   /* agarrando de verdade */
    double escala = 1, inclinacao = 0;
    if (cursor_anim) {
        double pop = agora - cursor_forma_t;
        if (pop < 0.22) {   /* nasce menor e passa um pouquinho do tamanho (ease-out-back) */
            double t = pop / 0.22, u = t - 1;
            escala *= 0.72 + 0.28 * (1 + 2.7 * u * u * u + 1.7 * u * u);
        }
        if (cursor_pressionado) escala *= 0.86;   /* esmagado enquanto aperta */
        else if (cursor_solta_t > 0 && agora - cursor_solta_t < 0.3) {
            double t = agora - cursor_solta_t;
            escala *= 1 + 0.09 * sin(t * 32) * exp(-t * 13);   /* mola ao soltar */
        }
        double alvo = cursor_vel_x / 3200.0;   /* inclina pro lado do movimento, no maximo ~13 graus */
        if (alvo > 0.23) alvo = 0.23;
        if (alvo < -0.23) alvo = -0.23;
        inclinacao = alvo * exp(-(agora - cursor_mexeu_t) * 5.0);
    }
    Picture pic = imagem_cursor(forma);
    double co = cos(inclinacao) / escala, si = sin(inclinacao) / escala;
    int hx = cursor_hot[forma][0], hy = cursor_hot[forma][1];
    /* destino 56x56 com o hotspot no centro (28,28); a transformacao mapeia destino -> fonte.
       A caixa maior e pra seta fofa e pra maozinha nao cortarem na borda ao inclinar/escalar. */
    XTransform tr = {{{XDoubleToFixed(co), XDoubleToFixed(si), XDoubleToFixed(hx - (co + si) * 28)},
                      {XDoubleToFixed(-si), XDoubleToFixed(co), XDoubleToFixed(hy - (co - si) * 28)},
                      {0, 0, XDoubleToFixed(1)}}};
    XRenderSetPictureTransform(d, pic, &tr);
    XRenderComposite(d, PictOpOver, pic, None, pic_fundo, 0, 0, 0, 0,
                     mouse_x - 28, mouse_y - 28, 56, 56);
    if (forma == FORMA_ESPERA) pintar_giro(mouse_x, mouse_y, 15, agora);
    else if (forma == FORMA_SETA_ESPERA) pintar_giro(mouse_x + 20, mouse_y + 20, 7.5, agora);
}

static void quadro(void) {
    double T0 = agora_s(); quadro_ini(T0); ult_ini = T0;
    if (backpressure && pendente_sync) { XSync(d, False); pendente_sync = 0; }   /* espera o quadro anterior: sem fila crescendo no servidor */
    subtrair_danos();                                                               /* antes de pintar (ver comentario dos vigias) */
    memcpy(fq, dano, sizeof(XRectangle) * n_dano); nfq = n_dano; n_dano = 0;
    if (verificar) verificar_ordem();
    resolver(T0);
    int bx0 = tela_w, by0 = tela_h, bx1 = 0, by1 = 0;
    for (int k = 0; k < nfq; k++) {
        if (fq[k].x < bx0) bx0 = fq[k].x;
        if (fq[k].y < by0) by0 = fq[k].y;
        if (fq[k].x + fq[k].width > bx1) bx1 = fq[k].x + fq[k].width;
        if (fq[k].y + fq[k].height > by1) by1 = fq[k].y + fq[k].height;
    }
    XFixesSetRegion(d, reg_quadro, fq, nfq);
    XFixesSetPictureClipRegion(d, pic_fundo, 0, 0, reg_quadro);
    XFixesSetPictureClipRegion(d, pic_overlay, 0, 0, reg_quadro);
    if (papel_pic) XRenderComposite(d, PictOpSrc, papel_pic, None, pic_fundo, bx0, by0, 0, 0, bx0, by0, bx1 - bx0, by1 - by0);
    else { XRenderColor fundo = {0x1a00, 0x1b00, 0x2600, 0xffff}; XRenderFillRectangle(d, PictOpSrc, pic_fundo, &fundo, bx0, by0, bx1 - bx0, by1 - by0); }
    marca_srv(0); double T1 = agora_s();
    for (int i = 0; i < n_cena; i++) {
        Jan *j = cena[i];
        if (!j->mapeada || j->eh_overlay || !j->attr_ok) continue;
        if (j->forma_vazia) continue;                     /* nada a desenhar */
        int m = 2 * j->bw + 2;
        if (!interseta(j->x - DESLOC(j->bw) - m, j->y - DESLOC(j->bw) - m, j->W + 2 * m, j->H + 2 * m)) continue;
        garantir_pm(j);
        if (!j->pm) continue;
        pintar_janela(j, T0);
    }
    pintar_mouse(T0);
    pintar_cursor(T0);
    marca_srv(1); double T2 = agora_s();
    XRenderComposite(d, PictOpSrc, pic_fundo, None, pic_overlay, bx0, by0, 0, 0, bx0, by0, bx1 - bx0, by1 - by0);
    XFlush(d); pendente_sync = 1;
    if (cursor_proprio && mouse_tem_pos) {
        if (cursor_forma != FORMA_DESCONHECIDA && !cursor_oculto) {   /* so oculta com a nossa imagem ja na tela */
            XFixesHideCursor(d, raiz); cursor_oculto = 1; XFlush(d);
        } else if (cursor_forma == FORMA_DESCONHECIDA && cursor_oculto) {   /* bitmap do app: devolve o cursor do X */
            XFixesShowCursor(d, raiz); cursor_oculto = 0; XFlush(d);
        }
    }
    st_quadros++;
    marca_srv(2);
    quadro_fim(T0, T1, T2, agora_s());
}

/* Segundo monitor ligado/desligado: a raiz muda de tamanho e o buffer precisa nascer de novo.
   Sem isto o TPC continua pintando só na largura antiga (ex.: 1600) numa tela de 3200. */
static void redimensionar_tela(int w, int h) {
    if (w <= 0 || h <= 0 || (w == tela_w && h == tela_h)) return;
    XWindowAttributes oat;
    if (!XGetWindowAttributes(d, overlay, &oat)) return;
    Pixmap novo_pm = XCreatePixmap(d, overlay, w, h, oat.depth);
    Picture novo_pic = XRenderCreatePicture(d, novo_pm, XRenderFindVisualFormat(d, oat.visual), 0, NULL);
    GC novo_gc = XCreateGC(d, novo_pm, 0, NULL);
    if (pic_fundo) XRenderFreePicture(d, pic_fundo);
    if (gc_borda) XFreeGC(d, gc_borda);
    if (fundo_pm) XFreePixmap(d, fundo_pm);
    fundo_pm = novo_pm; pic_fundo = novo_pic; gc_borda = novo_gc;
    tela_w = w; tela_h = h;
    n_dano = 0;
    papel_sujo = 1;
    ressinc = 1;
    causa_tela = 5;
    tela_toda();
    if (depurar) fprintf(stderr, "tpc: tela agora %dx%d; buffer refeito\n", tela_w, tela_h);
}

static void tratar(XEvent *e) {
    if ((mouse_blur || cursor_proprio) && xi_opcode >= 0 && e->type == GenericEvent) {
        XGenericEventCookie *c = &e->xcookie;
        if (c->extension == xi_opcode && (c->evtype == XI_RAW_MOTION ||
            (cursor_proprio && (c->evtype == XI_RAW_BUTTON_PRESS || c->evtype == XI_RAW_BUTTON_RELEASE)))) {
            mouse_sujo = 1;                 /* so acorda: posicao/botao exatos vem no proximo quadro */
            if (XGetEventData(d, c)) XFreeEventData(d, c);
            return;
        }
    }
    if (cursor_proprio && cursor_formas && xfixes_evento >= 0 && e->type == xfixes_evento + 1) {
        XFixesCursorNotifyEvent *ce = (XFixesCursorNotifyEvent *)e;   /* o cursor mudou de forma */
        char *nome = ce->cursor_name ? XGetAtomName(d, ce->cursor_name) : NULL;
        definir_forma_nome(nome, agora_s());
        if (nome) XFree(nome);
        return;
    }
    if (dano_evento >= 0 && e->type == dano_evento) {
        XDamageNotifyEvent *de = (XDamageNotifyEvent *)e;
        double te0 = depurar ? agora_s() : 0;
        /* geometry = origem interna da janela na raiz, area = parte danificada: nada de consultar o servidor */
        somar_dano(de->geometry.x + de->area.x, de->geometry.y + de->area.y, de->area.width, de->area.height);
        pend_subtrair(de->damage);
        st_danos++; st_ev[0]++; contar_dano(de->drawable, (double)de->area.width * de->area.height);
        if (verificar) { Jan *j = achar(de->drawable); if (j && (j->x + j->bw != de->geometry.x || j->y + j->bw != de->geometry.y)) st_geo_div++; }
        if (depurar) est_add(&e_evt, (agora_s() - te0) * 1000);
        return;
    }
    if (shape_evento >= 0 && e->type == shape_evento + ShapeNotify) {
        XShapeEvent *se = (XShapeEvent *)e; st_ev[3]++;
        if (se->kind != 0) return;                 /* so a forma de bounding interessa */
        Jan *j = achar(se->window);
        if (j) { j->forma_ok = 0; liberar_mascara(j); dano_jan(j); }   /* cortina/dock mudam de forma sem desenhar nada */
        else { Jan *t = achar(topo_de(se->window)); if (t) dano_jan(t); }
        return;
    }
    switch (e->type) {
    case CreateNotify: {
        XCreateWindowEvent *c = &e->xcreatewindow;
        if (c->parent != raiz || c->window == overlay || achar(c->window)) break;
        Jan *j = novo_jan(c->window, c->x, c->y, c->width + 2 * c->border_width, c->height + 2 * c->border_width, c->border_width);
        if (j) cena_add(j);                        /* janela nova nasce no topo da pilha */
        break;
    }
    case MapNotify:
        st_ev[5]++;
        if (e->xmap.window == overlay) break;
        if (e->xmap.event == raiz) {
            Jan *j = achar(e->xmap.window);
            if (!j) { ressinc = 1; break; }
            j->mapeada = 1; j->cor_ok = 0; j->nasceu = 0; j->slide_t0 = 0; liberar_conteudo(j);   /* abrir/mostrar/workspace: anima de novo */
            adotar(j->w); dano_jan(j);
        } else {                                   /* filha nova numa janela conhecida (aba do Firefox) */
            vigiar(e->xmap.window, topo_de(e->xmap.event));
            Jan *t = achar(topo_de(e->xmap.window)); if (t) dano_jan(t);
        }
        break;
    case UnmapNotify:
        st_ev[5]++;
        if (e->xunmap.event == raiz) { Jan *j = achar(e->xunmap.window); if (j) { dano_jan(j); j->mapeada = 0; liberar_conteudo(j); } }
        break;
    case DestroyNotify:
        st_ev[5]++;
        if (e->xdestroywindow.event == raiz) {
            Jan *j = achar(e->xdestroywindow.window);
            if (j) { dano_jan(j); cena_tirar(j); liberar_jan(j); }
        }
        esquecer_vigia(e->xdestroywindow.window);
        break;
    case ConfigureNotify: {
        XConfigureEvent *c = &e->xconfigure;
        if (c->window == raiz) { redimensionar_tela(c->width, c->height); break; }
        if (c->window == overlay) break;
        if (c->event == raiz) {                    /* mover, redimensionar OU mudar a ordem da pilha */
            st_ev[1]++;
            Jan *j = achar(c->window);
            if (!j) { ressinc = 1; break; }
            int W = c->width + 2 * c->border_width, H = c->height + 2 * c->border_width;
            dano_jan(j);                           /* caixa antiga */
            if (W != j->W || H != j->H || c->border_width != j->bw) {
                liberar_conteudo(j); liberar_mascara(j);
                if (c->border_width != j->bw) j->cor_ok = 0;
            }
            if (j->x != c->x || j->y != c->y) {
                double t = agora_s();
                int ddx = j->x - c->x, ddy = j->y - c->y;
                if (animar && slide_s > 0 && j->mapeada && j->nasceu && !j->eh_dock && !tela_cheia_de(j) &&
                    (!j->forma_ok || j->forma_cheia) && t - j->mov_t > 0.15 && abs(ddx) + abs(ddy) > 24) {
                    j->ax = ddx; j->ay = ddy; j->slide_t0 = t;   /* salto grande e isolado: anima (arrasto continuo nao) */
                } else j->slide_t0 = 0;
                j->mov_t = t;
            }
            j->x = c->x; j->y = c->y; j->W = W; j->H = H; j->bw = c->border_width;
            reordenar(j, c->above);
            dano_jan(j);                           /* caixa nova */
        } else {                                   /* filha mexeu: sem saber onde, repinta a caixa da janela de topo */
            st_ev[2]++;
            Jan *t = achar(topo_de(c->window)); if (t) dano_jan(t);
        }
        break;
    }
    case ReparentNotify: case CirculateNotify:
        st_ev[6]++; ressinc = 1; causa_tela = e->type == ReparentNotify ? 2 : 3;
        tela_toda();
        break;
    case Expose:
        st_ev[6]++; st_tela[1]++;
        if (e->xexpose.window == raiz) somar_dano(e->xexpose.x, e->xexpose.y, e->xexpose.width, e->xexpose.height);
        break;
    case PropertyNotify:
        st_ev[4]++;
        if (e->xproperty.window != raiz) {
            Jan *j = achar(e->xproperty.window);
            if (j && (e->xproperty.atom == a_tipo || e->xproperty.atom == a_opac || e->xproperty.atom == a_estado)) { j->props_ok = 0; dano_jan(j); }
            break;
        }
        if (e->xproperty.atom == a_papel) { papel_sujo = 1; causa_tela = 4; tela_toda(); }       /* papel de parede trocado */
        else if (e->xproperty.atom == a_ativa) {                                                  /* foco mudou: o JWM faz fade da borda (~140 ms) */
            Atom rt; int rf; unsigned long rn, rr; unsigned char *rd = NULL; Window nova = 0;
            if (XGetWindowProperty(d, raiz, a_ativa, 0, 1, False, XA_WINDOW, &rt, &rf, &rn, &rr, &rd) == Success && rd) {
                if (rn) nova = *(Window *)rd;
                XFree(rd);
            }
            if (nova != ativa_a) { ativa_b = ativa_a; ativa_a = nova; }
            borda_ate = agora_s() + 0.3;
        }
        break;
    }
}

static Picture formato_alpha(void) {
    XWindowAttributes at;
    XGetWindowAttributes(d, overlay, &at);
    return XRenderCreatePicture(d, overlay, XRenderFindVisualFormat(d, at.visual), 0, NULL);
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
    tela_w = sw; tela_h = sh;
    XWindowAttributes oat; XGetWindowAttributes(d, overlay, &oat);
    fundo_pm = XCreatePixmap(d, overlay, sw, sh, oat.depth);
    pic_fundo = XRenderCreatePicture(d, fundo_pm, XRenderFindVisualFormat(d, oat.visual), 0, NULL);
    gc_borda = XCreateGC(d, fundo_pm, 0, NULL);
    XWindowAttributes rat; XGetWindowAttributes(d, raiz, &rat); fmt_raiz = XRenderFindVisualFormat(d, rat.visual);
    int dano_erro;
    if (!XDamageQueryExtension(d, &dano_evento, &dano_erro)) dano_evento = -1;
    int shape_erro;
    if (!XShapeQueryExtension(d, &shape_evento, &shape_erro)) shape_evento = -1;
    reg_quadro = XFixesCreateRegion(d, NULL, 0);
    a_ativa = XInternAtom(d, "_NET_ACTIVE_WINDOW", False);
    a_papel = XInternAtom(d, "_XROOTPMAP_ID", False);
    a_tipo = XInternAtom(d, "_NET_WM_WINDOW_TYPE", False);
    a_dock = XInternAtom(d, "_NET_WM_WINDOW_TYPE_DOCK", False);
    a_desk = XInternAtom(d, "_NET_WM_WINDOW_TYPE_DESKTOP", False);
    a_notif = XInternAtom(d, "_NET_WM_WINDOW_TYPE_NOTIFICATION", False);
    a_opac = XInternAtom(d, "_NET_WM_WINDOW_OPACITY", False);
    a_estado = XInternAtom(d, "_NET_WM_STATE", False);
    a_fs = XInternAtom(d, "_NET_WM_STATE_FULLSCREEN", False);
    if (getenv("TPC_RELOGIO_MS")) relogio_s = atof(getenv("TPC_RELOGIO_MS")) / 1000.0;
    if (getenv("TPC_HZ") && atof(getenv("TPC_HZ")) >= 10) quadro_s = 1.0 / atof(getenv("TPC_HZ"));
    if (getenv("TPC_SETTLE_MS")) settle_s = atof(getenv("TPC_SETTLE_MS")) / 1000.0;
    if (getenv("TPC_COR_MS")) cor_ms = atof(getenv("TPC_COR_MS"));
    if (getenv("TPC_ANIM")) animar = atoi(getenv("TPC_ANIM")) != 0;
    if (getenv("TPC_ABRIR_MS")) abrir_s = atof(getenv("TPC_ABRIR_MS")) / 1000.0;
    if (getenv("TPC_SLIDE_MS")) slide_s = atof(getenv("TPC_SLIDE_MS")) / 1000.0;
    if (abrir_s < 0) abrir_s = 0;
    if (abrir_s > 0.4) abrir_s = 0.4;
    if (slide_s < 0) slide_s = 0;
    if (slide_s > 0.4) slide_s = 0.4;
    if (!animar) { abrir_s = 0; slide_s = 0; }
    if (getenv("TPC_MOUSE_BLUR")) mouse_blur = atoi(getenv("TPC_MOUSE_BLUR")) != 0;
    if (getenv("TPC_MOUSE_BLUR_INTENSIDADE")) mouse_intensidade = atof(getenv("TPC_MOUSE_BLUR_INTENSIDADE"));
    if (getenv("TPC_MOUSE_BLUR_MS")) mouse_blur_s = atof(getenv("TPC_MOUSE_BLUR_MS")) / 1000.0;
    if (mouse_intensidade < 0) mouse_intensidade = 0;
    if (mouse_intensidade > 1) mouse_intensidade = 1;
    if (mouse_blur_s < 0.04) mouse_blur_s = 0.04;
    if (mouse_blur_s > 0.25) mouse_blur_s = 0.25;
    if (getenv("TPC_CURSOR_PROPRIO")) cursor_proprio = atoi(getenv("TPC_CURSOR_PROPRIO")) != 0;
    if (getenv("TPC_CURSOR_COR")) {
        const char *c = getenv("TPC_CURSOR_COR"); if (c[0] == '#') c++;
        cursor_cor = strtoul(c, NULL, 16) & 0xffffffUL;
    }
    if (getenv("TPC_CURSOR_HZ")) {
        double hz = atof(getenv("TPC_CURSOR_HZ"));
        if (hz < 30) hz = 30;
        if (hz > 240) hz = 240;
        quadro_cursor_s = 1.0 / hz;
    }
    if (getenv("TPC_CURSOR_FORMAS")) cursor_formas = atoi(getenv("TPC_CURSOR_FORMAS")) != 0;
    if (getenv("TPC_CURSOR_ANIM")) cursor_anim = atoi(getenv("TPC_CURSOR_ANIM")) != 0;
    if (getenv("TPC_CURSOR_DESCONHECIDO"))   /* padrao seta (nunca some); "nativo" devolve o do X */
        cursor_desconhecido_nativo = strcmp(getenv("TPC_CURSOR_DESCONHECIDO"), "nativo") == 0;
    if (getenv("TPC_RENOMEAR")) renomear = atoi(getenv("TPC_RENOMEAR"));
    if (getenv("TPC_BP")) backpressure = atoi(getenv("TPC_BP"));
    if (getenv("TPC_VERIFICAR")) verificar = atoi(getenv("TPC_VERIFICAR"));
    if (getenv("TPC_DEBUG")) { depurar = atoi(getenv("TPC_DEBUG")); if (depurar < 1) depurar = 1; }
    if (getenv("TPC_RAIO")) { raio_tema = atoi(getenv("TPC_RAIO")); if (raio_tema < 0) raio_tema = 0; if (raio_tema > 64) raio_tema = 64; }
    struct sigaction sa; memset(&sa, 0, sizeof sa); sa.sa_handler = ao_usr1; sigaction(SIGUSR1, &sa, NULL);   /* sem SA_RESTART: acorda o select() */
    struct sigaction ss; memset(&ss, 0, sizeof ss); ss.sa_handler = ao_sair;
    sigaction(SIGTERM, &ss, NULL); sigaction(SIGINT, &ss, NULL); sigaction(SIGHUP, &ss, NULL);
    XSelectInput(d, raiz, SubstructureNotifyMask | StructureNotifyMask | ExposureMask | PropertyChangeMask);
    ligar_mouse_blur();
    ressincronizar();      /* varredura inicial: janelas que ja estavam na tela (e a ordem delas) */
    printf("TooPrettyComposer no ar: opacidade %.2f, sem sombra, sem blur, so bonito. (dano parcial, %.0f quadros/s, animacoes %s, mouse blur %s, cursor proprio %s%s%s)\n", opacidade, 1.0 / quadro_s, animar ? "ligadas" : "desligadas",
           mouse_blur ? "ligado" : "desligado", cursor_proprio ? "ligado" : "desligado",
           cursor_proprio && cursor_formas ? ", formas por contexto" : "",
           cursor_proprio && cursor_anim ? ", cursor animado" : "");
    fflush(stdout);
    causa_tela = 0; tela_toda();
    /* Sem relogio: so pinta quando ha dano; sem dano o select() dorme. Os quadros saem numa grade de quadro_s
       (o proximo quadro e 1 periodo depois do INICIO do anterior, nao depois do fim: o custo de pintar nao
       come fps). Esvaziar a fila do Xlib (XPending) logo antes de cada select, senao evento ja lido fica parado. */
    int fd = XConnectionNumber(d);
    double prox = 0, prox_relogio = agora_s() + relogio_s, prox_stat = agora_s() + 5;
    for (;;) {
        if (sinal_sair) {
            if (cursor_oculto) { XFixesShowCursor(d, raiz); XFlush(d); }
            return 0;
        }
        while (XPending(d)) { XEvent e; XNextEvent(d, &e); tratar(&e); }
        if (sinal_usr1) { sinal_usr1 = 0; ler_raio_cache(); for (int k = 0; k < n_cena; k++) cena[k]->cor_ok = 0; causa_tela = 5; tela_toda(); }
        if (ressinc) { ressinc = 0; ressincronizar(); }
        double agora = agora_s();
        amostrar_mouse(agora);
        if (agora < borda_ate) {                   /* fade de foco: so o anel das duas janelas, e a cor delas e reamostrada */
            Window ws[2] = { ativa_a, ativa_b };
            for (int k = 0; k < 2; k++) { Jan *j = ws[k] ? achar(topo_de(ws[k])) : NULL; if (j) { j->cor_ok = 0; dano_borda(j); } }
        }
        if (relogio_s > 0 && agora >= prox_relogio) { tela_toda(); prox_relogio = agora + relogio_s; }
        int cursor_anim_rapido = 0;
        if (cursor_anim_ativo(agora, &cursor_anim_rapido)) dano_cursor(mouse_x, mouse_y);
        double espera = -1;                        /* -1 = dorme ate o X falar */
        if (n_dano) {
            double quando = prox > libera_em ? prox : libera_em;
            int cursor_ativo = cursor_proprio && (agora - cursor_mexeu_t < 0.25 || cursor_anim_rapido || cursor_arrastando());
            if (cursor_ativo) {   /* mouse mexendo: teto TPC_CURSOR_HZ em vez da grade normal */
                double qc = ult_ini + quadro_cursor_s;
                if (qc < quando) quando = qc > libera_em ? qc : libera_em;
            }
            if (agora >= quando) {
                quadro();
                double fim = agora_s();
                double periodo = cursor_ativo && quadro_cursor_s < quadro_s ? quadro_cursor_s : quadro_s;
                double p = (ult_ini - prox > periodo) ? ult_ini + periodo : prox + periodo;   /* ocioso: reancora; senao mantem a fase */
                prox = p < fim ? fim : p;
                libera_em = 0;
                continue;
            }
            espera = quando - agora;
        } else if (cursor_arrastando()) espera = quadro_cursor_s;   /* grab sem dano: acorda pra consultar a posicao */
        else if (cursor_proprio) espera = 0.1;   /* vigia do aperto: descobre grab mesmo se o evento bruto se perder */
        else if (agora < borda_ate || n_fantasmas) espera = quadro_s;
        if (relogio_s > 0) {
            double r = prox_relogio - agora;
            if (espera < 0 || r < espera) espera = r > 0 ? r : 0.001;
        }
        if (depurar && (espera < 0 || espera > 5)) espera = 5;
        fd_set rf; FD_ZERO(&rf); FD_SET(fd, &rf);
        struct timeval tv, *ptv = NULL;
        if (espera >= 0) { tv.tv_sec = (long)espera; tv.tv_usec = (long)((espera - tv.tv_sec) * 1e6); ptv = &tv; }
        select(fd + 1, &rf, NULL, NULL, ptv);
        st_ciclos++;
        if (depurar && agora_s() >= prox_stat) { relatorio(5.0); prox_stat = agora_s() + 5; }
    }
    return 0;
}
