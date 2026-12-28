/* TooPrettyComposer (TPC) - prototipo minimo
 * Sem sombra, sem blur. So: redireciona as janelas (XComposite), desenha tudo
 * na janela overlay com XRender aplicando semitransparencia.
 * Uso: ./tpc [opacidade 0.0-1.0]   (padrao 0.88)
 * Variaveis: TPC_ANIM=0|1, TPC_ABRIR_MS, TPC_SLIDE_MS, TPC_DEBUG=1|2 (medicao), TPC_HZ, TPC_RELOGIO_MS,
 *            TPC_SETTLE_MS, TPC_COR_MS, TPC_RENOMEAR, TPC_BP, TPC_VERIFICAR (ver "cena local")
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
static int tela_w, tela_h, dano_evento = -1, shape_evento = -1;
static XserverRegion reg_quadro;
static XRenderPictFormat *fmt_raiz;
static Picture papel_pic = 0; static int papel_sujo = 1;
static GC gc_borda;
static Window ativa_a = 0, ativa_b = 0;
static double borda_ate = 0, relogio_s = 0, quadro_s = 1.0 / 60, settle_s = 0.002, cor_ms = 0;
static int renomear = 0, backpressure = 1, pendente_sync = 0;
static volatile sig_atomic_t sinal_usr1 = 0;
static Damage pend_dmg[256]; static int n_pend_dmg = 0;
#define MAX_DANO 64
static XRectangle dano[MAX_DANO]; static int n_dano = 0;
static XRectangle fq[MAX_DANO]; static int nfq = 0;   /* dano do quadro em andamento */
static double ult_ini = 0, libera_em = 0;

static double agora_s(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static int ignorar_erro(Display *disp, XErrorEvent *e) { (void)disp; (void)e; return 0; }
static void ao_usr1(int s) { (void)s; sinal_usr1 = 1; }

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
    marca_srv(1); double T2 = agora_s();
    XRenderComposite(d, PictOpSrc, pic_fundo, None, pic_overlay, bx0, by0, 0, 0, bx0, by0, bx1 - bx0, by1 - by0);
    XFlush(d); pendente_sync = 1;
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
    if (getenv("TPC_RENOMEAR")) renomear = atoi(getenv("TPC_RENOMEAR"));
    if (getenv("TPC_BP")) backpressure = atoi(getenv("TPC_BP"));
    if (getenv("TPC_VERIFICAR")) verificar = atoi(getenv("TPC_VERIFICAR"));
    if (getenv("TPC_DEBUG")) { depurar = atoi(getenv("TPC_DEBUG")); if (depurar < 1) depurar = 1; }
    if (getenv("TPC_RAIO")) { raio_tema = atoi(getenv("TPC_RAIO")); if (raio_tema < 0) raio_tema = 0; if (raio_tema > 64) raio_tema = 64; }
    struct sigaction sa; memset(&sa, 0, sizeof sa); sa.sa_handler = ao_usr1; sigaction(SIGUSR1, &sa, NULL);   /* sem SA_RESTART: acorda o select() */
    XSelectInput(d, raiz, SubstructureNotifyMask | StructureNotifyMask | ExposureMask | PropertyChangeMask);
    ressincronizar();      /* varredura inicial: janelas que ja estavam na tela (e a ordem delas) */
    printf("TooPrettyComposer no ar: opacidade %.2f, sem sombra, sem blur, so bonito. (dano parcial, %.0f quadros/s, animacoes %s)\n", opacidade, 1.0 / quadro_s, animar ? "ligadas" : "desligadas");
    fflush(stdout);
    causa_tela = 0; tela_toda();
    /* Sem relogio: so pinta quando ha dano; sem dano o select() dorme. Os quadros saem numa grade de quadro_s
       (o proximo quadro e 1 periodo depois do INICIO do anterior, nao depois do fim: o custo de pintar nao
       come fps). Esvaziar a fila do Xlib (XPending) logo antes de cada select, senao evento ja lido fica parado. */
    int fd = XConnectionNumber(d);
    double prox = 0, prox_relogio = agora_s() + relogio_s, prox_stat = agora_s() + 5;
    for (;;) {
        while (XPending(d)) { XEvent e; XNextEvent(d, &e); tratar(&e); }
        if (sinal_usr1) { sinal_usr1 = 0; ler_raio_cache(); for (int k = 0; k < n_cena; k++) cena[k]->cor_ok = 0; causa_tela = 5; tela_toda(); }
        if (ressinc) { ressinc = 0; ressincronizar(); }
        double agora = agora_s();
        if (agora < borda_ate) {                   /* fade de foco: so o anel das duas janelas, e a cor delas e reamostrada */
            Window ws[2] = { ativa_a, ativa_b };
            for (int k = 0; k < 2; k++) { Jan *j = ws[k] ? achar(topo_de(ws[k])) : NULL; if (j) { j->cor_ok = 0; dano_borda(j); } }
        }
        if (relogio_s > 0 && agora >= prox_relogio) { tela_toda(); prox_relogio = agora + relogio_s; }
        double espera = -1;                        /* -1 = dorme ate o X falar */
        if (n_dano) {
            double quando = prox > libera_em ? prox : libera_em;
            if (agora >= quando) {
                quadro();
                double fim = agora_s();
                double p = (ult_ini - prox > quadro_s) ? ult_ini + quadro_s : prox + quadro_s;   /* ocioso: reancora; senao mantem a fase */
                prox = p < fim ? fim : p;
                libera_em = 0;
                continue;
            }
            espera = quando - agora;
        } else if (agora < borda_ate) espera = quadro_s;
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
