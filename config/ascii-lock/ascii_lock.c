/*
 * ascii-lock — нативный экран блокировки / входа Niri с ASCII-анимацией.
 * Чистый C: libwayland-client + ext-session-lock-v1 + wlr-layer-shell + xkbcommon + PAM (dlopen).
 * Рендер идёт прямо в wl_shm буферы (без Python/GTK/Cairo): холодный старт ~5 мс.
 *
 *   ascii-lock              блокировка сессии (ext-session-lock-v1)
 *   ascii-lock --demo       предпросмотр поверх экрана (без пароля)
 *   ascii-lock --greeter    greetd-экран входа (GREETD_SOCK)
 *   ascii-lock --startup-shatter   рассыпание после входа поверх рабочего стола
 *   --anim <id>             закрепить анимацию
 */
#include "ascii_core.c"
#include <ctype.h>
#include <stdarg.h>
#include <strings.h>
#include <dirent.h>
#include <dlfcn.h>
#include <pthread.h>
#include <pwd.h>
#include <signal.h>
#include <sys/eventfd.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <xkbcommon/xkbcommon.h>

#include "ext-session-lock-client.h"
#include "viewporter-client.h"
#include "wlr-layer-shell-client.h"
#include "atlas_data.h"
#include "ascii_screensaver.h"

#define COLS 240
#define ROWS 72
#define CW 8
#define CH 15
#define BW (COLS * CW)
#define BH (ROWS * CH)
#define NO_GLYPH 255
#define NBUF 4
#define MAXO 8
#define MAXANIM 96
#define STAGE1_DUR 0.62f
#define STAGE2_DUR 0.80f
#define SHATTER_DUR 1.05f

typedef enum { M_LOCK, M_DEMO, M_GREETER, M_STARTUP, M_SCREENSAVER } Mode;
typedef enum { PH_LIVE, PH_HANDOVER, PH_SHATTER } Phase;

static volatile sig_atomic_t g_promote_lock = 0;

/* ------------------------------------------------------------------ глифы */
static uint32_t g_cp[ATLAS_NUM_GLYPHS];
static uint8_t g_ramp[16];
static uint8_t G_SP, G_DA, G_PI, G_SL, G_BS;

static uint32_t utf8_next(const char **pp) {
    const unsigned char *p = (const unsigned char *)*pp;
    uint32_t cp;
    int n;
    if (p[0] < 0x80) { cp = p[0]; n = 1; }
    else if ((p[0] & 0xE0) == 0xC0) { cp = p[0] & 0x1F; n = 2; }
    else if ((p[0] & 0xF0) == 0xE0) { cp = p[0] & 0x0F; n = 3; }
    else if ((p[0] & 0xF8) == 0xF0) { cp = p[0] & 0x07; n = 4; }
    else { *pp += 1; return '?'; }
    for (int i = 1; i < n; i++) {
        if ((p[i] & 0xC0) != 0x80) { *pp += i; return '?'; }
        cp = (cp << 6) | (p[i] & 0x3F);
    }
    *pp += n;
    return cp;
}

static int glyph_of(uint32_t cp) {
    for (int i = 0; i < ATLAS_NUM_GLYPHS; i++)
        if (g_cp[i] == cp) return i;
    return 0;
}

static void init_glyphs(void) {
    int n = 0;
    for (uint32_t c = 32; c <= 126; c++) g_cp[n++] = c;
    const char *extra =
        "┌─┐│└┘├┤┬┴┼╔═╗║╚╝╡╞•█▓▒░◆▸◂▪"
        "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя";
    while (*extra && n < ATLAS_NUM_GLYPHS) g_cp[n++] = utf8_next(&extra);
    const char *ramp = " .':,-~=+*xX#$%@";
    for (int i = 0; i < 16; i++) g_ramp[i] = (uint8_t)glyph_of((unsigned char)ramp[i]);
    G_SP = (uint8_t)glyph_of(' ');
    G_DA = (uint8_t)glyph_of('-');
    G_PI = (uint8_t)glyph_of('|');
    G_SL = (uint8_t)glyph_of('/');
    G_BS = (uint8_t)glyph_of('\\');
}

static int u8len(const char *s) {
    int n = 0;
    while (*s) { utf8_next(&s); n++; }
    return n;
}

/* ------------------------------------------------------------------ конфиг */
typedef struct {
    char id[300];
    char path[700];
    int procedural;
} AnimEntry;

typedef struct {
    int random;
    char selected[300];
    int color_mode; /* 0 original, 1 theme, 2 blend */
    int scanlines;
    int screensaver_mode; /* 0 = proc, 1 = lock, 2 = hybrid (proc -> lock video on promote) */
    char screensaver_anim[64]; /* fireworks|starfield|ascii-fire|ascii-donut|crt-waves|random */
    int screensaver_clock; /* 1 = show minimal clock overlay */
    uint32_t bg, fg, accent, warn;
    AnimEntry anims[MAXANIM];
    int nanims;
} Config;

typedef struct {
    int frames, cols, rows;
    float fps;
    int loop_start;
    const uint8_t *rgb, *dens, *glyph;
    void *map;
    size_t map_len;
    char id[300];
} Anim;

typedef struct {
    struct wl_surface *s;
    struct wp_viewport *vp;
    struct ext_session_lock_surface_v1 *ls;
    struct zwlr_layer_surface_v1 *lyr;
    int w, h, configured;
} Surf;

typedef struct {
    struct wl_output *wo;
    uint32_t name;
    Surf lock, ovl;
} Out;

typedef struct {
    struct wl_buffer *buf;
    uint32_t *px;
    int busy;
} Buf;

static struct App {
    Mode mode;
    Phase phase;
    Config cfg;
    Anim anim;
    const char *anim_override;
    int debug;

    /* screensaver / live procedural + smooth promote to lock */
    int use_live_proc;
    SsState ss;
    uint8_t proc_rgb[ROWS * COLS * 3];
    uint8_t proc_dens[ROWS * COLS];
    uint8_t proc_glyph[ROWS * COLS];
    int ss_ptr_seen;
    double ss_ptr_x, ss_ptr_y;
    char ss_pid_path[300];
    float promote_t; /* < 0 = normal, 0..1 = smoothly expanding lock HUD after screensaver->lock */
    int promoting_lock;
    int bat_pct;
    int bat_chg;

    /* wayland */
    struct wl_display *dpy;
    struct wl_registry *reg;
    struct wl_compositor *comp;
    struct wl_shm *shm;
    struct wl_seat *seat;
    struct wl_keyboard *kbd;
    struct wl_pointer *ptr;
    struct ext_session_lock_manager_v1 *lock_mgr;
    struct ext_session_lock_v1 *lock;
    struct zwlr_layer_shell_v1 *layer_shell;
    struct wp_viewporter *viewporter;
    Out outs[MAXO];
    int nouts;
    int active_kind; /* 0 lock surfaces, 1 layer overlay surfaces */
    int overlay_kb;  /* keyboard interactivity for overlays */
    int overlay_clickthrough;
    volatile int lock_active;
    int locked_seen;
    Surf *driver;
    struct wl_callback *frame_cb;
    int started;
    int first_frame;
    uint32_t prev_ms;
    uint32_t last_ms;
    int redraw_pending;
    Buf bufs[NBUF];
    int last_bi;
    uint32_t *freeze;
    int running;
    int exit_code;

    /* xkb */
    struct xkb_context *xctx;
    struct xkb_keymap *xmap;
    struct xkb_state *xst;
    int rep_delay, rep_rate;
    int rep_active;
    uint32_t rep_key;
    xkb_keysym_t rep_sym;
    char rep_utf8[32];
    int64_t rep_next_ms;

    /* сцена */
    uint32_t bg_u32, accent_u32, fg_u32, warn_u32;
    uint32_t *desktop;
    int have_desktop;
    uint8_t desk_rgb[ROWS * COLS * 3], desk_dens[ROWS * COLS], desk_glyph[ROWS * COLS];
    uint8_t hud_g[ROWS * COLS];
    uint32_t hud_fg[ROWS * COLS], hud_bg[ROWS * COLS];
    float anim_t, shat_t;
    int cur_f;

    /* ввод */
    char user[64];
    char pw[512];
    int pw_n;
    int editing_user;
    int verifying;
    double error_until;
    char error_msg[96];
    double last_type;
    int layout_ru, caps;
    char battery[24];
    double bat_check;
    int pending_shatter;
    int pending_submit;
    int first_frame_logged;
    Surf *ptr_surf;
    int hover_btn; /* 0 нет, 1 перезагрузка, 2 выключение */
    double demo_start;

    /* аутентификация */
    int wake_fd;
    int lock_flock_fd;
    volatile int auth_state; /* 0 нет, 1 ок, -1 ошибка */
    int greetd_fd;
    char auth_err[128];
    char auth_user[64], auth_pw[512];

    /* частицы */
    AsciiParticle *particles;
    int np;
} A;

#define STAT_MAX 8192
static float st_ren[3][STAT_MAX], st_int[3][STAT_MAX];
static int st_n[3];
static void stat_add(int ph, float ren_ms, float int_ms) {
    if (st_n[ph] < STAT_MAX) { st_ren[ph][st_n[ph]] = ren_ms; st_int[ph][st_n[ph]] = int_ms; st_n[ph]++; }
}
static int cmpf(const void *a, const void *b) { float x = *(const float *)a, y = *(const float *)b; return (x > y) - (x < y); }
static void stat_report(void) {
    const char *nm[3] = { "live", "handover", "shatter" };
    for (int ph = 0; ph < 3; ph++) {
        int n = st_n[ph];
        if (n < 3) continue;
        float *r = st_ren[ph], *iv = st_int[ph];
        double sr = 0, si = 0;
        float mr = 0, mi = 0;
        for (int i = 0; i < n; i++) { sr += r[i]; si += iv[i]; if (r[i] > mr) mr = r[i]; if (iv[i] > mi) mi = iv[i]; }
        qsort(r, (size_t)n, sizeof(float), cmpf);
        qsort(iv, (size_t)n, sizeof(float), cmpf);
        fprintf(stderr, "[stats %-8s] n=%d render avg=%.2f p99=%.2f max=%.2f ms | interval avg=%.2f p99=%.2f max=%.2f ms\n",
                nm[ph], n, sr / n, r[(int)(n * 0.99)], mr, si / n, iv[(int)(n * 0.99)], mi);
    }
}

static double mono_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void dbg(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void dbg(const char *fmt, ...) {
    if (!A.debug) return;
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "[ascii-lock %.3f] ", mono_s());
    vfprintf(stderr, fmt, ap);
    fputc('\n', stderr);
    va_end(ap);
}

static uint32_t parse_hex(const char *s, uint32_t def) {
    while (*s == '#' || *s == ' ') s++;
    char *end;
    unsigned long v = strtoul(s, &end, 16);
    if (end == s) return def;
    return (uint32_t)(v & 0xFFFFFF);
}

static void config_defaults(Config *c) {
    memset(c, 0, sizeof(*c));
    c->random = 1;
    c->color_mode = 0;
    c->scanlines = 1;
    c->screensaver_mode = 0;
    snprintf(c->screensaver_anim, sizeof c->screensaver_anim, "fireworks");
    c->screensaver_clock = 1;
    c->bg = 0x07080b;
    c->fg = 0xe8ecf2;
    c->accent = 0x7dcfff;
    c->warn = 0xff6b7b;
}

static void config_load(Config *c, const char *path) {
    config_defaults(c);
    FILE *f = fopen(path, "r");
    if (!f) return;
    char line[1600];
    while (fgets(line, sizeof line, f)) {
        size_t n = strlen(line);
        while (n && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = 0;
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = 0;
        const char *k = line, *v = eq + 1;
        if (!strcmp(k, "random")) c->random = atoi(v);
        else if (!strcmp(k, "selected")) snprintf(c->selected, sizeof c->selected, "%s", v);
        else if (!strcmp(k, "color_mode"))
            c->color_mode = !strcmp(v, "theme") ? 1 : (!strcmp(v, "blend") ? 2 : 0);
        else if (!strcmp(k, "scanlines")) c->scanlines = atoi(v);
        else if (!strcmp(k, "screensaver_mode"))
            c->screensaver_mode = !strcmp(v, "lock") ? 1 : (!strcmp(v, "hybrid") ? 2 : 0);
        else if (!strcmp(k, "screensaver_anim")) snprintf(c->screensaver_anim, sizeof c->screensaver_anim, "%s", v);
        else if (!strcmp(k, "screensaver_clock")) c->screensaver_clock = atoi(v);
        else if (!strcmp(k, "bg")) c->bg = parse_hex(v, c->bg);
        else if (!strcmp(k, "fg")) c->fg = parse_hex(v, c->fg);
        else if (!strcmp(k, "accent")) c->accent = parse_hex(v, c->accent);
        else if (!strcmp(k, "warn")) c->warn = parse_hex(v, c->warn);
        else if (!strcmp(k, "anim") && c->nanims < MAXANIM) {
            char *bar = strchr((char *)v, '|');
            if (!bar) continue;
            *bar = 0;
            const char *path2 = bar + 1;
            char *bar2 = strchr((char *)path2, '|');
            int proc = 0;
            if (bar2) { *bar2 = 0; proc = !strcmp(bar2 + 1, "procedural"); }
            AnimEntry *e = &c->anims[c->nanims++];
            snprintf(e->id, sizeof e->id, "%s", v);
            snprintf(e->path, sizeof e->path, "%s", path2);
            e->procedural = proc;
        }
    }
    fclose(f);
}

static void config_scan_cache(Config *c, const char *dir) {
    DIR *d = opendir(dir);
    if (!d) return;
    struct dirent *de;
    const char *suffix = "-240x72.abin";
    size_t sl = strlen(suffix);
    while ((de = readdir(d)) && c->nanims < MAXANIM) {
        size_t n = strlen(de->d_name);
        if (n <= sl || strcmp(de->d_name + n - sl, suffix)) continue;
        AnimEntry *e = &c->anims[c->nanims++];
        snprintf(e->id, sizeof e->id, "%.*s", (int)(n - sl), de->d_name);
        snprintf(e->path, sizeof e->path, "%.400s/%.260s", dir, de->d_name);
        e->procedural = !strcmp(e->id, "matrix-rain") || !strcmp(e->id, "cyber-vortex");
    }
    closedir(d);
}

static int anim_open(Anim *a, const char *path, const char *id) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) < 0 || st.st_size < 32) { close(fd); return -1; }
    void *m = mmap(NULL, (size_t)st.st_size, PROT_READ, MAP_PRIVATE | MAP_POPULATE, fd, 0);
    close(fd);
    if (m == MAP_FAILED) return -1;
    const uint8_t *h = m;
    if (memcmp(h, "ASCIILK2", 8)) { munmap(m, (size_t)st.st_size); return -1; }
    uint32_t v[5];
    memcpy(v, h + 8, 20);
    a->frames = (int)v[0];
    a->cols = (int)v[1];
    a->rows = (int)v[2];
    a->fps = (float)v[3] / 100.0f;
    if (a->fps < 1.0f) a->fps = 24.0f;
    a->loop_start = (int)v[4];
    if (a->cols != COLS || a->rows != ROWS || a->frames < 1) { munmap(m, (size_t)st.st_size); return -1; }
    size_t cells = (size_t)a->frames * ROWS * COLS;
    if ((size_t)st.st_size < 32 + cells * 5) { munmap(m, (size_t)st.st_size); return -1; }
    if (a->loop_start < 0 || a->loop_start >= a->frames) a->loop_start = 0;
    a->rgb = h + 32;
    a->dens = a->rgb + cells * 3;
    a->glyph = a->dens + cells;
    a->map = m;
    a->map_len = (size_t)st.st_size;
    snprintf(a->id, sizeof a->id, "%s", id);
    return 0;
}

static void rand_seed_init(void);
static uint32_t rnd(void);
static float rndf(void) { return (float)(rnd() >> 8) * (1.0f / 16777216.0f); }
static float rndu(float a, float b) { return a + (b - a) * rndf(); }
static float rndn(float sigma) { /* ~N(0, sigma) */
    float s = 0;
    for (int i = 0; i < 6; i++) s += rndf();
    return (s - 3.0f) * 1.4142f * sigma;
}
static uint64_t rng_state = 88172645463325252ULL;
static uint32_t rnd(void) {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 7;
    rng_state ^= rng_state << 17;
    return (uint32_t)(rng_state >> 16);
}
static void rand_seed_init(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    rng_state ^= (uint64_t)ts.tv_nsec * 2654435761ULL + (uint64_t)ts.tv_sec + (uint64_t)getpid() * 97;
    for (int i = 0; i < 8; i++) rnd();
}

static void last_played_path(char *out, size_t cap) {
    const char *home = getenv("HOME");
    snprintf(out, cap, "%s/.cache/ascii-lock/last_played", home ? home : "/tmp");
}

static int pick_animation(void) {
    Config *c = &A.cfg;
    const AnimEntry *chosen = NULL;
    if (A.anim_override)
        for (int i = 0; i < c->nanims; i++)
            if (!strcmp(c->anims[i].id, A.anim_override)) chosen = &c->anims[i];
    if (!chosen && c->random) {
        char lp[600], last[300] = "";
        last_played_path(lp, sizeof lp);
        FILE *f = fopen(lp, "r");
        if (f) { if (fgets(last, sizeof last, f)) last[strcspn(last, "\r\n")] = 0; fclose(f); }
        int vids = 0;
        for (int i = 0; i < c->nanims; i++) vids += !c->anims[i].procedural;
        const AnimEntry *pool[MAXANIM];
        int np = 0;
        for (int i = 0; i < c->nanims; i++)
            if ((vids == 0 || !c->anims[i].procedural) && strcmp(c->anims[i].id, last)) pool[np++] = &c->anims[i];
        if (np == 0)
            for (int i = 0; i < c->nanims; i++) pool[np++] = &c->anims[i];
        if (np) chosen = pool[rnd() % (uint32_t)np];
    }
    if (!chosen && c->selected[0])
        for (int i = 0; i < c->nanims; i++)
            if (!strcmp(c->anims[i].id, c->selected)) chosen = &c->anims[i];
    if (!chosen && c->nanims) chosen = &c->anims[0];
    if (!chosen) return -1;
    if (anim_open(&A.anim, chosen->path, chosen->id) < 0) {
        for (int i = 0; i < c->nanims; i++)
            if (anim_open(&A.anim, c->anims[i].path, c->anims[i].id) == 0) return 0;
        return -1;
    }
    if (A.mode == M_LOCK && c->random) {
        char lp[600];
        last_played_path(lp, sizeof lp);
        FILE *f = fopen(lp, "w");
        if (f) { fprintf(f, "%s\n", chosen->id); fclose(f); }
    }
    return 0;
}

static int video_frame(float t_vid) {
    if (A.anim.frames <= 1) return 0;
    int raw = (int)(t_vid * A.anim.fps);
    int ls = A.anim.loop_start;
    if (raw < ls) return raw;
    int len = A.anim.frames - ls;
    if (len < 1) len = 1;
    return ls + ((raw - ls) % len);
}

/* ------------------------------------------------------------------ PAM (dlopen) */
struct pam_msg_t { int style; const char *msg; };
struct pam_resp_t { char *resp; int retcode; };
struct pam_conv_t {
    int (*conv)(int, const struct pam_msg_t **, struct pam_resp_t **, void *);
    void *data;
};

static int pam_conv_fn(int n, const struct pam_msg_t **msg, struct pam_resp_t **resp, void *data) {
    if (n <= 0) return 0;
    struct pam_resp_t *r = calloc((size_t)n, sizeof *r);
    if (!r) return 19;
    for (int i = 0; i < n; i++) {
        if (msg[i]->style == 1 || msg[i]->style == 2) r[i].resp = strdup((const char *)data);
    }
    *resp = r;
    return 0;
}

static int pam_service_exists(const char *svc) {
    /* Тестовое переопределение пути разрешено только когда процесс запущен не от root */
    if (geteuid() != 0) {
        const char *test_dir = getenv("ASCII_LOCK_PAM_DIR");
        if (test_dir && test_dir[0]) {
            char pt[512];
            snprintf(pt, sizeof pt, "%s/%s", test_dir, svc);
            return access(pt, R_OK) == 0;
        }
    }
    char p1[128], p2[128];
    snprintf(p1, sizeof p1, "/etc/pam.d/%s", svc);
    snprintf(p2, sizeof p2, "/usr/lib/pam.d/%s", svc);
    return access(p1, R_OK) == 0 || access(p2, R_OK) == 0;
}

static int pam_verify(const char *user, const char *pw) {
    /* Используем строго собственный сервис /etc/pam.d/ascii-lock — без перебора
       system-auth/login/hyprlock/su, чтобы политики (например faillock/MAXTRIES)
       нельзя было обойти через другой сервис.
       Вызываем pam_acct_mgmt() после pam_authenticate(), чтобы заблокированные
       или истёкшие учётные записи не могли разблокировать сессию.
       (Вход через greetd авторизуется самим greetd и сюда не попадает.) */
    static const char *const svc = "ascii-lock";
    A.auth_err[0] = 0;
    if (!pam_service_exists(svc)) {
        snprintf(A.auth_err, sizeof A.auth_err, "PAM(%s): отсутствует /etc/pam.d/%s", svc, svc);
        return 0;
    }
    void *lib = dlopen("libpam.so.0", RTLD_NOW);
    if (!lib) return 0;
    int (*p_start)(const char *, const char *, const struct pam_conv_t *, void **) = dlsym(lib, "pam_start");
    int (*p_auth)(void *, int) = dlsym(lib, "pam_authenticate");
    int (*p_acct)(void *, int) = dlsym(lib, "pam_acct_mgmt");
    int (*p_end)(void *, int) = dlsym(lib, "pam_end");
    const char *(*p_strerr)(void *, int) = dlsym(lib, "pam_strerror");
    if (!p_start || !p_auth || !p_acct || !p_end) { dlclose(lib); return 0; }
    struct pam_conv_t conv = { pam_conv_fn, (void *)pw };
    int ok = 0;
    void *h = NULL;
    if (p_start(svc, user, &conv, &h) == 0 && h) {
        int rc = p_auth(h, 0);
        if (rc == 0) {
            rc = p_acct(h, 0);
        }
        const char *es = (rc != 0 && p_strerr) ? p_strerr(h, rc) : "";
        if (rc != 0 && es && es[0]) {
            snprintf(A.auth_err, sizeof A.auth_err, "PAM(%s): %s (%d)", svc, es, rc);
        }
        p_end(h, rc);
        if (rc == 0) ok = 1;
    }
    dlclose(lib);
    return ok;
}

/* ------------------------------------------------------------------ greetd */
static int g_send(int fd, const char *json) {
    uint32_t len = (uint32_t)strlen(json);
    if (write(fd, &len, 4) != 4) return -1;
    size_t off = 0;
    while (off < len) {
        ssize_t w = write(fd, json + off, len - off);
        if (w <= 0) return -1;
        off += (size_t)w;
    }
    return 0;
}

static int g_recv(int fd, char *buf, size_t cap) {
    uint32_t len;
    size_t got = 0;
    while (got < 4) {
        ssize_t r = read(fd, (char *)&len + got, 4 - got);
        if (r <= 0) return -1;
        got += (size_t)r;
    }
    if ((size_t)len >= cap) return -1;
    got = 0;
    while (got < len) {
        ssize_t r = read(fd, buf + got, len - got);
        if (r <= 0) return -1;
        got += (size_t)r;
    }
    buf[len] = 0;
    return (int)len;
}

static int json_str(const char *j, const char *key, char *out, size_t cap) {
    char pat[64];
    snprintf(pat, sizeof pat, "\"%s\"", key);
    const char *p = strstr(j, pat);
    if (!p) return -1;
    p += strlen(pat);
    while (*p == ' ' || *p == ':') p++;
    if (*p != '"') return -1;
    p++;
    size_t n = 0;
    while (*p && *p != '"' && n + 1 < cap) {
        if (*p == '\\' && p[1]) p++;
        out[n++] = *p++;
    }
    out[n] = 0;
    return 0;
}

static void json_esc(const char *s, char *out, size_t cap) {
    size_t n = 0;
    for (; *s && n + 8 < cap; s++) {
        unsigned char ch = (unsigned char)*s;
        if (ch == '"' || ch == '\\') { out[n++] = '\\'; out[n++] = (char)ch; }
        else if (ch < 0x20) n += (size_t)snprintf(out + n, cap - n, "\\u%04x", ch);
        else out[n++] = (char)ch;
    }
    out[n] = 0;
}

typedef struct {
    char user[64];
    char pw[512];
} AuthJob;

static void *auth_thread(void *arg) {
    AuthJob *job = (AuthJob *)arg;
    uint64_t one = 1;
    int res = -1;

    if (A.mode == M_GREETER) {
        const char *sock = getenv("GREETD_SOCK");
        int fd = -1;
        snprintf(A.auth_err, sizeof A.auth_err, "GREETD_SOCK не задан");
        if (!sock || !sock[0]) goto done;
        fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (fd < 0) { snprintf(A.auth_err, sizeof A.auth_err, "Ошибка сокета"); goto done; }
        struct sockaddr_un sa = { .sun_family = AF_UNIX };
        snprintf(sa.sun_path, sizeof sa.sun_path, "%s", sock);
        if (connect(fd, (struct sockaddr *)&sa, sizeof sa) < 0) {
            snprintf(A.auth_err, sizeof A.auth_err, "Нет связи с greetd");
            close(fd);
            goto done;
        }
        char eu[256], ep[2048], msg[2560], resp[4096], t[48], d[200];
        json_esc(job->user, eu, sizeof eu);
        json_esc(job->pw, ep, sizeof ep);
        snprintf(msg, sizeof msg, "{\"type\":\"create_session\",\"username\":\"%s\"}", eu);
        if (g_send(fd, msg) < 0 || g_recv(fd, resp, sizeof resp) < 0) {
            snprintf(A.auth_err, sizeof A.auth_err, "Обрыв связи с greetd");
            close(fd);
            goto done;
        }
        for (int i = 0; i < 8; i++) {
            if (json_str(resp, "type", t, sizeof t) < 0) break;
            if (!strcmp(t, "auth_message")) {
                char mt[24] = "";
                json_str(resp, "auth_message_type", mt, sizeof mt);
                if (!strcmp(mt, "secret") || !strcmp(mt, "visible"))
                    snprintf(msg, sizeof msg, "{\"type\":\"post_auth_message_response\",\"response\":\"%s\"}", ep);
                else
                    snprintf(msg, sizeof msg, "{\"type\":\"post_auth_message_response\"}");
                if (g_send(fd, msg) < 0 || g_recv(fd, resp, sizeof resp) < 0) break;
            } else if (!strcmp(t, "success")) {
                A.greetd_fd = fd;
                res = 1;
                goto done;
            } else {
                d[0] = 0;
                json_str(resp, "description", d, sizeof d);
                snprintf(A.auth_err, sizeof A.auth_err, "%s", d[0] ? d : "ОШИБКА ВХОДА");
                g_send(fd, "{\"type\":\"cancel_session\"}");
                g_recv(fd, resp, sizeof resp);
                break;
            }
        }
        close(fd);
    } else {
        res = pam_verify(job->user, job->pw) ? 1 : -1;
    }
done:
    explicit_bzero(job, sizeof *job);
    free(job);
    /* Публикуем результат ТОЛЬКО после полного завершения проверки */
    __atomic_store_n(&A.auth_state, res, __ATOMIC_RELEASE);
    if (write(A.wake_fd, &one, 8) < 0) {}
    return NULL;
}

static void start_auth(void) {
    if (A.verifying) return;
    AuthJob *job = calloc(1, sizeof *job);
    if (!job) return;
    snprintf(job->user, sizeof job->user, "%s", A.user);
    snprintf(job->pw, sizeof job->pw, "%s", A.pw);
    __atomic_store_n(&A.auth_state, 0, __ATOMIC_RELEASE);
    A.verifying = 1;
    pthread_t th;
    if (pthread_create(&th, NULL, auth_thread, job) == 0) {
        pthread_detach(th);
    } else {
        explicit_bzero(job, sizeof *job);
        free(job);
        __atomic_store_n(&A.auth_state, -1, __ATOMIC_RELEASE);
    }
}

/* ------------------------------------------------------------------ HUD */
static void put_str(int row, int col, const char *s, uint32_t fg, int maxc) {
    if (row < 0 || row >= ROWS) return;
    int i = 0;
    const char *p = s;
    while (*p) {
        if (maxc >= 0 && i >= maxc) break;
        uint32_t cp = utf8_next(&p);
        int c = col + i;
        if (c >= 0 && c < COLS) {
            A.hud_g[row * COLS + c] = (uint8_t)glyph_of(cp);
            A.hud_fg[row * COLS + c] = fg;
        }
        i++;
    }
}

static void put_g(int row, int col, const char *ch, uint32_t fg) {
    if (row < 0 || row >= ROWS || col < 0 || col >= COLS) return;
    const char *p = ch;
    A.hud_g[row * COLS + col] = (uint8_t)glyph_of(utf8_next(&p));
    A.hud_fg[row * COLS + col] = fg;
}

static void read_battery(void) {
    A.battery[0] = 0;
    A.bat_pct = -1;
    A.bat_chg = 0;
    DIR *d = opendir("/sys/class/power_supply");
    if (!d) return;
    struct dirent *de;
    while ((de = readdir(d))) {
        if (de->d_name[0] == '.') continue;
        char p[320], typ[32] = "", scope[32] = "", st[32] = "";
        int cap = -1;
        snprintf(p, sizeof p, "/sys/class/power_supply/%s/type", de->d_name);
        FILE *f = fopen(p, "r");
        if (f) { if (fscanf(f, "%31s", typ) != 1) typ[0] = 0; fclose(f); }
        if (strcmp(typ, "Battery") != 0) continue;
        snprintf(p, sizeof p, "/sys/class/power_supply/%s/scope", de->d_name);
        f = fopen(p, "r");
        if (f) { if (fscanf(f, "%31s", scope) != 1) scope[0] = 0; fclose(f); }
        if (strcasecmp(scope, "Device") == 0) continue;
        snprintf(p, sizeof p, "/sys/class/power_supply/%s/capacity", de->d_name);
        f = fopen(p, "r");
        if (f) { if (fscanf(f, "%d", &cap) != 1) cap = -1; fclose(f); }
        snprintf(p, sizeof p, "/sys/class/power_supply/%s/status", de->d_name);
        f = fopen(p, "r");
        if (f) { if (fscanf(f, "%31s", st) != 1) st[0] = 0; fclose(f); }
        if (cap >= 0) {
            int plus = !strcasecmp(st, "Charging") || !strcasecmp(st, "Full");
            A.bat_pct = cap;
            A.bat_chg = plus;
            snprintf(A.battery, sizeof A.battery, "БАТ %d%%%s", cap, plus ? "+" : "");
            break;
        }
    }
    closedir(d);
}

static void draw_big_digit(int y0, int x0, char ch, uint32_t col) {
    /* Компактные 3-строчные цифры (4x3) из символов атласа */
    static const char *digs[11][3] = {
        /* 0 */ { "╔══╗", "║  ║", "╚══╝" },
        /* 1 */ { " ╔╗ ", "  ║ ", " ═══" },
        /* 2 */ { "═══╗", "╔══╝", "╚═══" },
        /* 3 */ { "═══╗", " ══╡", "═══╝" },
        /* 4 */ { "║  ║", "╚══╡", "   ║" },
        /* 5 */ { "╔═══", "╚══╗", "═══╝" },
        /* 6 */ { "╔═══", "╞══╗", "╚══╝" },
        /* 7 */ { "═══╗", "  ╔╝", "  ║ " },
        /* 8 */ { "╔══╗", "╞══╡", "╚══╝" },
        /* 9 */ { "╔══╗", "╚══╡", "═══╝" },
        /* : */ { "    ", "  • ", "  • " },
    };
    int idx = (ch >= '0' && ch <= '9') ? (ch - '0') : (ch == ':' ? 10 : -1);
    if (idx < 0) return;
    for (int r = 0; r < 3; r++) {
        put_str(y0 + r, x0, digs[idx][r], col, -1);
    }
}

static void draw_med_glyph(int y0, int x0, char ch, uint32_t col) {
    /* Крупные 3-строчные (3x3) цифры, точка и % для даты и заряда батареи */
    static const char *g[12][3] = {
        /* 0 */ { "┌─┐", "│ │", "└─┘" },
        /* 1 */ { " ┐ ", " │ ", "─┴─" },
        /* 2 */ { "──┐", "┌─┘", "└──" },
        /* 3 */ { "──┐", " ─┤", "──┘" },
        /* 4 */ { "│ │", "└─┤", "  │" },
        /* 5 */ { "┌──", "└─┐", "──┘" },
        /* 6 */ { "┌──", "├─┐", "└─┘" },
        /* 7 */ { "──┐", "  │", "  │" },
        /* 8 */ { "┌─┐", "├─┤", "└─┘" },
        /* 9 */ { "┌─┐", "└─┤", "──┘" },
        /* . */ { "   ", "   ", " • " },
        /* % */ { "• /", " / ", "/ •" },
    };
    int idx = (ch >= '0' && ch <= '9') ? (ch - '0') : (ch == '.' ? 10 : (ch == '%' ? 11 : -1));
    if (idx < 0) return;
    for (int r = 0; r < 3; r++) put_str(y0 + r, x0, g[idx][r], col, -1);
}

static int med_str_width(const char *s) {
    int w = 0;
    for (int i = 0; s[i]; i++) {
        w += (s[i] == '.') ? 2 : 4;
    }
    return w > 0 ? w - 1 : 0;
}

static void draw_med_str(int y0, int x0, const char *s, uint32_t col) {
    int x = x0;
    for (int i = 0; s[i]; i++) {
        if (s[i] == '.') {
            put_g(y0 + 2, x, "•", col);
            x += 2;
        } else {
            draw_med_glyph(y0, x, s[i], col);
            x += 4;
        }
    }
}

static void put_wide_str(int r, int c, const char *s, uint32_t fg) {
    /* Печать с разрядкой (пробел между символами) для лучшей читаемости */
    if (r < 0 || r >= ROWS) return;
    const char *p = s;
    while (*p && c < COLS) {
        uint32_t cp = utf8_next(&p);
        if (c >= 0) {
            A.hud_g[r * COLS + c] = (uint8_t)glyph_of(cp);
            A.hud_fg[r * COLS + c] = fg;
        }
        c += 2;
    }
}

static void build_hud(double now, float hp) {
    memset(A.hud_g, NO_GLYPH, sizeof A.hud_g);
    memset(A.hud_fg, 0, sizeof A.hud_fg);
    memset(A.hud_bg, 0, sizeof A.hud_bg);
    if (hp <= 0.01f) return;

    int in_error = now < A.error_until;
    if (A.mode == M_SCREENSAVER) {
        if (!A.cfg.screensaver_clock) return;
        const int box_w = 74, box_h = 10;
        int x0 = (COLS - box_w) / 2, y0 = 56;
        int x1 = x0 + box_w - 1, y1 = y0 + box_h - 1;
        float ba = hp * 1.3f; if (ba > 1) ba = 1;
        uint32_t box_bg = ((uint32_t)(242 * ba) << 24) | 0x05070C;
        for (int r = y0; r <= y1 && r < ROWS; r++)
            for (int c = x0; c <= x1 && c < COLS; c++) A.hud_bg[r * COLS + c] = box_bg;
        uint32_t border = 0xFF000000u | A.accent_u32;
        uint32_t bright = 0xFF000000u | A.fg_u32;
        uint32_t accent = 0xFF000000u | A.accent_u32;
        uint32_t warn = 0xFF000000u | A.warn_u32;
        /* Отдельный мягкий оттенок для даты (микс fg и accent) */
        uint32_t dr = ((((A.fg_u32 >> 16) & 255) * 3 + ((A.accent_u32 >> 16) & 255) * 5) / 8);
        uint32_t dg = ((((A.fg_u32 >> 8) & 255) * 3 + ((A.accent_u32 >> 8) & 255) * 5) / 8);
        uint32_t db = (((A.fg_u32 & 255) * 3 + (A.accent_u32 & 255) * 5) / 8);
        uint32_t date_col = 0xFF000000u | (dr << 16) | (dg << 8) | db;

        for (int c = x0 + 1; c < x1; c++) { put_g(y0, c, "═", border); put_g(y1, c, "═", border); }
        for (int r = y0 + 1; r < y1; r++) { put_g(r, x0, "║", border); put_g(r, x1, "║", border); }
        put_g(y0, x0, "╔", border); put_g(y0, x1, "╗", border);
        put_g(y1, x0, "╚", border); put_g(y1, x1, "╝", border);
        if (hp < 0.35f) return;
        if (now - A.bat_check > 15.0) { A.bat_check = now; read_battery(); }
        time_t tt = time(NULL);
        struct tm tm;
        localtime_r(&tt, &tm);

        /* Время: 3-строчные цифры двойной линией HH:MM по центру */
        char tstr[8];
        snprintf(tstr, sizeof tstr, "%02d:%02d", tm.tm_hour, tm.tm_min);
        int tx = x0 + (box_w - 24) / 2;
        int blink_colon = ((int)(now * 2.0) % 2 == 0);
        for (int i = 0; i < 5; i++) {
            if (tstr[i] == ':' && !blink_colon) continue;
            draw_big_digit(y0 + 1, tx + i * 5, tstr[i], tstr[i] == ':' ? accent : bright);
        }

        /* Крупная 3-строчная строка: дата DD.MM.YYYY + значок батареи + заряд % */
        char date_s[32];
        snprintf(date_s, sizeof date_s, "%02d.%02d.%04d", tm.tm_mday, tm.tm_mon + 1, tm.tm_year + 1900);
        int w_date = med_str_width(date_s);
        int y_row2 = y0 + 5;

        if (A.bat_pct >= 0) {
            int bars = (A.bat_pct + 12) / 25; /* 0..4 */
            if (bars < 0) bars = 0;
            if (bars > 4) bars = 4;
            char bat_num[16];
            snprintf(bat_num, sizeof bat_num, "%d%%", A.bat_pct);
            int w_bat_icon = A.bat_chg ? 8 : 7; /* ┌────┐ + клемма/плюс */
            int w_bat_num = med_str_width(bat_num);
            int total_w = w_date + 4 + w_bat_icon + 2 + w_bat_num;
            int sx = x0 + (box_w - total_w) / 2;
            uint32_t bat_col = (!A.bat_chg && A.bat_pct <= 20) ? warn : accent;

            draw_med_str(y_row2, sx, date_s, date_col);

            int bx = sx + w_date + 4;
            put_str(y_row2 + 0, bx, "┌────┐", bat_col, -1);
            char mid[32];
            snprintf(mid, sizeof mid, "│%s%s%s%s│%s",
                     bars >= 1 ? "█" : "░",
                     bars >= 2 ? "█" : "░",
                     bars >= 3 ? "█" : "░",
                     bars >= 4 ? "█" : "░",
                     A.bat_chg ? "▪+" : "▪");
            put_str(y_row2 + 1, bx, mid, bat_col, -1);
            put_str(y_row2 + 2, bx, "└────┘", bat_col, -1);

            draw_med_str(y_row2, bx + w_bat_icon + 2, bat_num, bright);
        } else {
            draw_med_str(y_row2, x0 + (box_w - w_date) / 2, date_s, date_col);
        }
        return;
    }

    int shake = 0;
    if (in_error) {
        double rem = A.error_until - now;
        double amp = rem * 2.0 > 1.0 ? 1.0 : rem * 2.0;
        shake = (int)lround(sin(rem * 58.0) * 3.0 * amp);
    }
    const int box_w = 72, box_h = 11;
    int x0 = (COLS - box_w) / 2 + shake, y0 = 54;
    int x1 = x0 + box_w - 1, y1 = y0 + box_h - 1;
    int cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;

    float h_span = hp / 0.35f; if (h_span > 1) h_span = 1;
    int half_w = (int)lroundf((box_w / 2) * h_span); if (half_w < 1) half_w = 1;
    int lx = cx - half_w; if (lx < 0) lx = 0;
    int rx = cx + half_w - 1; if (rx > COLS - 1) rx = COLS - 1;

    float v_span = (hp - 0.22f) / 0.42f;
    if (v_span < 0) v_span = 0;
    if (v_span > 1) v_span = 1;
    int half_h = (int)lroundf((box_h / 2) * v_span);
    int ty = cy - half_h; if (ty < y0) ty = y0;
    int by = cy + half_h; if (by > y1) by = y1;
    if (v_span >= 0.99f) { ty = y0; by = y1; }

    float ba = hp * 1.25f; if (ba > 1) ba = 1;
    uint32_t box_bg = ((uint32_t)(238 * ba) << 24) | 0x06080E;
    for (int r = ty; r <= by; r++)
        if (r >= 0 && r < ROWS)
            for (int c = (lx < 0 ? 0 : lx); c <= rx && c < COLS; c++) A.hud_bg[r * COLS + c] = box_bg;

    uint32_t border = 0xFF000000u | (in_error ? A.warn_u32 : A.accent_u32);
    uint32_t dim = (232u << 24) | A.fg_u32;
    uint32_t bright = 0xFF000000u | A.fg_u32;
    uint32_t accent = 0xFF000000u | A.accent_u32;
    uint32_t warn = 0xFF000000u | A.warn_u32;

    if (ty == by) {
        for (int c = lx; c <= rx; c++) put_g(ty, c, "═", border);
        return;
    }
    for (int c = lx + 1; c < rx; c++) { put_g(ty, c, "═", border); put_g(by, c, "═", border); }
    for (int r = ty + 1; r < by; r++) { put_g(r, lx, "║", border); put_g(r, rx, "║", border); }
    put_g(ty, lx, "╔", border); put_g(ty, rx, "╗", border);
    put_g(by, lx, "╚", border); put_g(by, rx, "╝", border);
    if (hp < 0.55f) return;

    float tr = (hp - 0.55f) / 0.44f;
    if (tr < 0) tr = 0;
    if (tr > 1) tr = 1;
#define REV(s) (tr >= 0.995f ? u8len(s) : (int)lroundf(u8len(s) * tr))

    time_t tt = time(NULL);
    struct tm tm;
    localtime_r(&tt, &tm);
    static const char *wd[] = { "ВС", "ПН", "ВТ", "СР", "ЧТ", "ПТ", "СБ" };
    static const char *mo[] = { "ЯНВ", "ФЕВ", "МАР", "АПР", "МАЯ", "ИЮН", "ИЮЛ", "АВГ", "СЕН", "ОКТ", "НОЯ", "ДЕК" };
    char buf[256];
    snprintf(buf, sizeof buf, "╡ %02d:%02d ▪ %s %02d %s ╞", tm.tm_hour, tm.tm_min, wd[tm.tm_wday], tm.tm_mday, mo[tm.tm_mon]);
    put_str(y0, x0 + (box_w - u8len(buf)) / 2, buf, bright, REV(buf));

    int blink_u = A.editing_user && ((int)(now * 3.0) % 2 == 0);
    snprintf(buf, sizeof buf, "%s%s%s", A.mode == M_GREETER ? "▸ ВХОД В NIRI : " : "▸ СЕАНС : ", A.user, blink_u ? "█" : "");
    put_str(y0 + 2, x0 + 4, buf, A.editing_user ? accent : bright, REV(buf));

    const char *lay = A.layout_ru ? "[RU]" : "[EN]";
    if (A.caps) put_str(y0 + 2, x1 - 4 - 4 - 7, " [CAPS]", warn, -1);
    put_str(y0 + 2, x1 - 4 - 4, lay, accent, REV(lay));

    int ix0 = x0 + 4, ix1 = x1 - 4, iw = ix1 - ix0 + 1;
    double pulse = 1.0 - (now - A.last_type) / 0.16;
    if (pulse < 0) pulse = 0;
    uint32_t inb = in_error ? warn : ((pulse > 0.1 || A.verifying) ? accent : ((225u << 24) | A.accent_u32));
    int span = tr >= 0.995f ? iw : (int)lroundf(iw * tr);
    if (span < 2) span = 2;
    for (int i = 0; i < span; i++) {
        int c = ix0 + i;
        put_g(y0 + 4, c, i == 0 ? "┌" : (i == iw - 1 ? "┐" : "─"), inb);
        put_g(y0 + 6, c, i == 0 ? "└" : (i == iw - 1 ? "┘" : "─"), inb);
    }
    put_g(y0 + 5, ix0, "│", inb);
    if (span >= iw) put_g(y0 + 5, ix1, "│", inb);
    for (int c = ix0 + 1; c < ix1; c++) A.hud_bg[(y0 + 5) * COLS + c] = (238u << 24) | 0x040508;

    if (tr > 0.35f) {
        const char *prompt = " ПАРОЛЬ ▸ ";
        put_str(y0 + 5, ix0 + 2, prompt, accent, -1);
        int px = ix0 + 2 + u8len(prompt);
        int avail = (ix1 - 2) - px;
        if (A.verifying) {
            const char *dots[] = { ".", "..", "..." };
            snprintf(buf, sizeof buf, "ПРОВЕРКА ДОСТУПА%s", dots[(int)(now * 6) % 3]);
            put_str(y0 + 5, px, buf, accent, -1);
        } else if (in_error) {
            const char *pool = "#$%&?!*+xX@";
            char gl[20];
            for (int i = 0; i < 14; i++) gl[i] = pool[(i * 7 + (int)(now * 40)) % 11];
            gl[14] = 0;
            put_str(y0 + 5, px, gl, warn, -1);
        } else {
            int vis = A.pw_n < avail - 7 ? A.pw_n : avail - 7;
            if (vis < 1) vis = A.pw_n > 0 ? 1 : 0;
            for (int i = 0; i < vis; i++) put_g(y0 + 5, px + i, "•", bright);
            int cur_on = !A.editing_user && (sin(now * 6.5) > -0.25 || pulse > 0.05);
            if (cur_on && px + vis < ix1 - 1) put_g(y0 + 5, px + vis, "█", accent);
            if (A.pw_n > 0) {
                snprintf(buf, sizeof buf, "[%02d]", A.pw_n);
                put_str(y0 + 5, ix1 - 1 - u8len(buf), buf, dim, -1);
            }
        }
    }

    if (now - A.bat_check > 15.0) { A.bat_check = now; read_battery(); }
    const char *foot;
    uint32_t fc;
    if (in_error) { snprintf(buf, sizeof buf, "◆ %s", A.error_msg); foot = buf; fc = warn; }
    else if (A.mode == M_DEMO) { foot = "◆ ПРЕДПРОСМОТР ▪ КЛИК / ESC / ENTER - ЗАКРЫТЬ"; fc = accent; }
    else if (A.mode == M_GREETER) { foot = "◆ ENTER - ВОЙТИ В NIRI ▪ TAB - СМЕНИТЬ ИМЯ"; fc = dim; }
    else { foot = "◆ ВВЕДИТЕ ПАРОЛЬ ДЛЯ РАЗБЛОКИРОВКИ"; fc = dim; }
    put_str(y0 + 8, x0 + 4, foot, fc, REV(foot));
    if (A.battery[0] && !in_error)
        put_str(y0 + 8, x1 - 4 - u8len(A.battery), A.battery, dim, REV(A.battery));

    /* Кнопки перезагрузки и выключения на экране входа и экране блокировки (клик мышью или F11 / F12) */
    if ((A.mode == M_GREETER || A.mode == M_LOCK) && tr > 0.35f) {
        const int by0 = y1 + 2; /* строки 67..69 */
        const int b1x0 = x0 + 2, b1x1 = x0 + 30;
        const int b2x0 = x1 - 30, b2x1 = x1 - 2;
        uint32_t bg1 = ((uint32_t)(A.hover_btn == 1 ? 235 : 200) << 24) | (A.hover_btn == 1 ? 0x101824 : 0x080A10);
        uint32_t bg2 = ((uint32_t)(A.hover_btn == 2 ? 235 : 200) << 24) | (A.hover_btn == 2 ? 0x201014 : 0x080A10);
        uint32_t bd1 = A.hover_btn == 1 ? accent : dim;
        uint32_t bd2 = A.hover_btn == 2 ? warn : dim;
        uint32_t tx1 = A.hover_btn == 1 ? accent : bright;
        uint32_t tx2 = A.hover_btn == 2 ? warn : bright;
        for (int r = by0; r <= by0 + 2 && r < ROWS; r++) {
            for (int c = b1x0; c <= b1x1; c++) A.hud_bg[r * COLS + c] = bg1;
            for (int c = b2x0; c <= b2x1; c++) A.hud_bg[r * COLS + c] = bg2;
        }
        for (int c = b1x0 + 1; c < b1x1; c++) { put_g(by0, c, "─", bd1); put_g(by0 + 2, c, "─", bd1); }
        put_g(by0, b1x0, "┌", bd1); put_g(by0, b1x1, "┐", bd1);
        put_g(by0 + 1, b1x0, "│", bd1); put_g(by0 + 1, b1x1, "│", bd1);
        put_g(by0 + 2, b1x0, "└", bd1); put_g(by0 + 2, b1x1, "┘", bd1);
        put_str(by0 + 1, b1x0 + 3, "▸ F11 ▪ ПЕРЕЗАГРУЗКА", tx1, -1);

        for (int c = b2x0 + 1; c < b2x1; c++) { put_g(by0, c, "─", bd2); put_g(by0 + 2, c, "─", bd2); }
        put_g(by0, b2x0, "┌", bd2); put_g(by0, b2x1, "┐", bd2);
        put_g(by0 + 1, b2x0, "│", bd2); put_g(by0 + 1, b2x1, "│", bd2);
        put_g(by0 + 2, b2x0, "└", bd2); put_g(by0 + 2, b2x1, "┘", bd2);
        put_str(by0 + 1, b2x0 + 4, "▪ F12 ▪ ВЫКЛЮЧЕНИЕ", tx2, -1);
    }
#undef REV
}

/* ------------------------------------------------------------------ частицы */
static void current_video_cell_rgb(const uint8_t *vrgb, int idx, int *r, int *g, int *b) {
    int vr = vrgb[idx * 3], vg = vrgb[idx * 3 + 1], vb = vrgb[idx * 3 + 2];
    apply_color_mode(vr, vg, vb, A.cfg.color_mode,
                     (A.accent_u32 >> 16) & 255, (A.accent_u32 >> 8) & 255, A.accent_u32 & 255,
                     (A.fg_u32 >> 16) & 255, (A.fg_u32 >> 8) & 255, A.fg_u32 & 255, r, g, b);
}

static void current_anim_buffers(const uint8_t **vr, const uint8_t **vd, const uint8_t **vg) {
    if (A.use_live_proc) {
        *vr = A.proc_rgb;
        *vd = A.proc_dens;
        *vg = A.proc_glyph;
    } else {
        size_t cells = (size_t)ROWS * COLS;
        *vr = A.anim.rgb + (size_t)A.cur_f * cells * 3;
        *vd = A.anim.dens + (size_t)A.cur_f * cells;
        *vg = A.anim.glyph + (size_t)A.cur_f * cells;
    }
}

static void snapshot_particles(void) {
    size_t cells = (size_t)ROWS * COLS;
    free(A.particles);
    A.particles = malloc(cells * sizeof(AsciiParticle));
    A.np = 0;
    if (!A.particles) return;
    const uint8_t *vrgb, *vdens, *vgl;
    current_anim_buffers(&vrgb, &vdens, &vgl);
    (void)vdens;
    for (int cy = 0; cy < ROWS; cy++) {
        for (int cx = 0; cx < COLS; cx++) {
            int idx = cy * COLS + cx;
            uint32_t hf = A.hud_fg[idx];
            int has_hud = A.hud_g[idx] != NO_GLYPH && A.hud_g[idx] != G_SP && (hf >> 24) > 0;
            int r, g, b;
            current_video_cell_rgb(vrgb, idx, &r, &g, &b);
            int has_vid = vgl[idx] != G_SP && (r + g + b) > 8;
            if (!has_hud && !has_vid) continue;
            AsciiParticle *p = &A.particles[A.np++];
            float dx = ((float)cx - COLS * 0.5f) / (COLS * 0.5f);
            float dy = ((float)cy - ROWS * 0.56f) / (ROWS * 0.56f);
            float dist = sqrtf(dx * dx + dy * dy);
            p->x = (float)(cx * CW);
            p->y = (float)(cy * CH);
            p->vx = dx * rndu(95.0f, 290.0f) + rndn(65.0f);
            if (has_hud) {
                p->vy = rndu(-240.0f, -40.0f) + dy * 85.0f;
                p->delay = rndu(0.0f, 0.04f);
                p->rgb = hf & 0xFFFFFF;
                p->glyph = A.hud_g[idx];
                p->bg_argb = (180u << 24) | 0x080A10;
            } else {
                p->vy = rndu(-160.0f, 95.0f) + dy * 85.0f;
                float d = dist * 0.13f + rndu(0.0f, 0.05f);
                p->delay = d > 0.18f ? 0.18f : d;
                p->rgb = ((uint32_t)r << 16) | ((uint32_t)g << 8) | (uint32_t)b;
                p->glyph = vgl[idx];
                p->bg_argb = 0;
            }
            p->life = p->max_life = rndu(0.52f, 0.84f);
            memset(p->pad, 0, 3);
        }
    }
}

#define HANDOFF_PATH "/dev/shm/ascii-login-handoff.bin"
struct __attribute__((packed)) HandoffHdr {
    char magic[8];
    uint32_t count, cols, rows, bg;
    double ts;
};

static void handoff_write(void) {
    if (!A.particles || A.np <= 0) return;
    struct HandoffHdr h = { .count = (uint32_t)A.np, .cols = COLS, .rows = ROWS, .bg = A.bg_u32 };
    memcpy(h.magic, "ASHNDOFF", 8);
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    h.ts = (double)ts.tv_sec + ts.tv_nsec * 1e-9;
    char tmp[128];
    snprintf(tmp, sizeof tmp, "%s.%d.%lx.tmp", HANDOFF_PATH, (int)getpid(), (unsigned long)ts.tv_nsec);
    int fd = open(tmp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0644);
    if (fd < 0) return;
    int ok = write(fd, &h, sizeof h) == (ssize_t)sizeof h &&
             write(fd, A.particles, (size_t)A.np * sizeof(AsciiParticle)) == (ssize_t)((size_t)A.np * sizeof(AsciiParticle));
    fchmod(fd, 0644);
    close(fd);
    if (ok) {
        if (rename(tmp, HANDOFF_PATH) != 0) unlink(tmp);
    } else {
        unlink(tmp);
    }
}

static int handoff_read(void) {
    int fd = open(HANDOFF_PATH, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    struct stat st;
    int rc = -1;
    if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode)) {
        struct HandoffHdr h;
        if (read(fd, &h, sizeof h) == (ssize_t)sizeof h && !memcmp(h.magic, "ASHNDOFF", 8) && h.count > 0 && h.count <= ROWS * COLS) {
            struct timespec ts;
            clock_gettime(CLOCK_REALTIME, &ts);
            double now = (double)ts.tv_sec + ts.tv_nsec * 1e-9;
            if (isfinite(h.ts) && now - h.ts >= -2.0 && now - h.ts < 20.0) {
                A.particles = malloc(h.count * sizeof(AsciiParticle));
                if (A.particles && read(fd, A.particles, h.count * sizeof(AsciiParticle)) == (ssize_t)(h.count * sizeof(AsciiParticle))) {
                    int valid = 0;
                    for (uint32_t i = 0; i < h.count; i++) {
                        AsciiParticle *pt = &A.particles[i];
                        if (!isfinite(pt->max_life) || pt->max_life <= 0.001f ||
                            !isfinite(pt->life) || pt->life <= 0.0f ||
                            !isfinite(pt->x) || !isfinite(pt->y) ||
                            !isfinite(pt->vx) || !isfinite(pt->vy) ||
                            !isfinite(pt->delay)) {
                            continue;
                        }
                        if (pt->life > pt->max_life) pt->life = pt->max_life;
                        A.particles[valid++] = *pt;
                    }
                    if (valid > 0) {
                        A.np = valid;
                        A.bg_u32 = h.bg;
                        rc = 0;
                    } else {
                        free(A.particles);
                        A.particles = NULL;
                    }
                }
            }
        }
    }
    close(fd);
    unlink(HANDOFF_PATH);
    return rc;
}

/* ------------------------------------------------------------------ SHM буферы */
static void buf_release(void *data, struct wl_buffer *b) {
    (void)b;
    Buf *bf = data;
    if (bf->busy > 0) bf->busy--;
}
static const struct wl_buffer_listener buf_listener = { .release = buf_release };

static int shm_init(void) {
    size_t one = (size_t)BW * BH * 4;
    int fd = memfd_create("ascii-lock-shm", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, (off_t)(one * NBUF)) < 0) return -1;
    uint8_t *base = mmap(NULL, one * NBUF, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (base == MAP_FAILED) return -1;
    struct wl_shm_pool *pool = wl_shm_create_pool(A.shm, fd, (int32_t)(one * NBUF));
    for (int i = 0; i < NBUF; i++) {
        A.bufs[i].px = (uint32_t *)(base + one * (size_t)i);
        A.bufs[i].buf = wl_shm_pool_create_buffer(pool, (int32_t)(one * (size_t)i), BW, BH, BW * 4, WL_SHM_FORMAT_ARGB8888);
        wl_buffer_add_listener(A.bufs[i].buf, &buf_listener, &A.bufs[i]);
    }
    wl_shm_pool_destroy(pool);
    close(fd);
    return 0;
}

static int free_buf(void) {
    for (int i = 0; i < NBUF; i++)
        if (!A.bufs[i].busy && i != A.last_bi) return i;
    for (int i = 0; i < NBUF; i++)
        if (!A.bufs[i].busy) return i;
    return -1;
}

/* ------------------------------------------------------------------ поверхности */
static Surf *surf_of(Out *o, int kind) { return kind == 0 ? &o->lock : &o->ovl; }

static void frame_done(void *data, struct wl_callback *cb, uint32_t time);
static const struct wl_callback_listener anim_frame_listener = { .done = frame_done };
static void do_frame(uint32_t time_ms);

static void request_frame(void) {
    if (A.frame_cb) return;
    Surf *d = NULL;
    for (int i = 0; i < A.nouts && !d; i++) {
        Surf *s = surf_of(&A.outs[i], A.active_kind);
        if (s->s && s->configured) d = s;
    }
    A.driver = d;
    if (!d) return;
    A.frame_cb = wl_surface_frame(d->s);
    wl_callback_add_listener(A.frame_cb, &anim_frame_listener, NULL);
}

static void present_buf(int bi) {
    request_frame();
    Buf *b = &A.bufs[bi];
    int attached = 0;
    for (int i = 0; i < A.nouts; i++) {
        Surf *s = surf_of(&A.outs[i], A.active_kind);
        if (!s->s || !s->configured) continue;
        wl_surface_attach(s->s, b->buf, 0, 0);
        wl_surface_damage_buffer(s->s, 0, 0, BW, BH);
        wl_surface_commit(s->s);
        attached++;
    }
    if (attached > 0) b->busy += attached;
    A.last_bi = bi;
}

static void surf_common_configure(Surf *s, uint32_t w, uint32_t h) {
    s->w = (int)w;
    s->h = (int)h;
    if (s->vp && w > 0 && h > 0) wp_viewport_set_destination(s->vp, (int32_t)w, (int32_t)h);
    int first = !s->configured;
    s->configured = 1;
    if (!first) return;
    if (A.phase == PH_HANDOVER) return;
    if (!A.started) {
        A.started = 1;
        A.first_frame = 1;
        do_frame(0);
    } else {
        Buf *b = &A.bufs[A.last_bi];
        wl_surface_attach(s->s, b->buf, 0, 0);
        wl_surface_damage_buffer(s->s, 0, 0, BW, BH);
        wl_surface_commit(s->s);
    }
}

static void lock_surf_configure(void *d, struct ext_session_lock_surface_v1 *ls, uint32_t serial, uint32_t w, uint32_t h) {
    Surf *s = d;
    ext_session_lock_surface_v1_ack_configure(ls, serial);
    surf_common_configure(s, w, h);
}
static const struct ext_session_lock_surface_v1_listener lock_surf_listener = { .configure = lock_surf_configure };

static void layer_configure(void *d, struct zwlr_layer_surface_v1 *l, uint32_t serial, uint32_t w, uint32_t h) {
    Surf *s = d;
    zwlr_layer_surface_v1_ack_configure(l, serial);
    surf_common_configure(s, w, h);
}
static void layer_closed(void *d, struct zwlr_layer_surface_v1 *l) {
    (void)d; (void)l;
    if (A.mode == M_LOCK && A.active_kind == 0) return;
    A.running = 0;
}
static const struct zwlr_layer_surface_v1_listener layer_listener = { .configure = layer_configure, .closed = layer_closed };

static void make_empty_input(struct wl_surface *s) {
    struct wl_region *r = wl_compositor_create_region(A.comp);
    wl_surface_set_input_region(s, r);
    wl_region_destroy(r);
}

static void create_lock_surface(Out *o) {
    Surf *s = &o->lock;
    s->s = wl_compositor_create_surface(A.comp);
    if (A.viewporter) s->vp = wp_viewporter_get_viewport(A.viewporter, s->s);
    s->ls = ext_session_lock_v1_get_lock_surface(A.lock, s->s, o->wo);
    ext_session_lock_surface_v1_add_listener(s->ls, &lock_surf_listener, s);
}

static void create_layer_surface(Out *o, int kb, int clickthrough) {
    Surf *s = &o->ovl;
    s->s = wl_compositor_create_surface(A.comp);
    if (A.viewporter) s->vp = wp_viewporter_get_viewport(A.viewporter, s->s);
    s->lyr = zwlr_layer_shell_v1_get_layer_surface(A.layer_shell, s->s, o->wo, ZWLR_LAYER_SHELL_V1_LAYER_OVERLAY, "ascii-lock");
    zwlr_layer_surface_v1_set_size(s->lyr, 0, 0);
    zwlr_layer_surface_v1_set_anchor(s->lyr, 15);
    zwlr_layer_surface_v1_set_exclusive_zone(s->lyr, -1);
    zwlr_layer_surface_v1_set_keyboard_interactivity(s->lyr, (uint32_t)kb);
    if (clickthrough) make_empty_input(s->s);
    zwlr_layer_surface_v1_add_listener(s->lyr, &layer_listener, s);
    wl_surface_commit(s->s);
}

static void create_surface_for(Out *o) {
    if (A.active_kind == 0) { if (A.lock) create_lock_surface(o); }
    else if (A.layer_shell) create_layer_surface(o, A.overlay_kb, A.overlay_clickthrough);
}

static void destroy_surf(Surf *s) {
    if (s->ls) ext_session_lock_surface_v1_destroy(s->ls);
    if (s->lyr) zwlr_layer_surface_v1_destroy(s->lyr);
    if (s->vp) wp_viewport_destroy(s->vp);
    if (s->s) wl_surface_destroy(s->s);
    memset(s, 0, sizeof *s);
}

/* ------------------------------------------------------------------ сцена / кадр */
static void render_live(uint32_t *out, float dt) {
    A.anim_t += dt;
    float s1 = A.have_desktop ? STAGE1_DUR : 0.0f;
    int stage;
    float prog, hp;
    if (A.anim_t < s1) { stage = 1; prog = A.anim_t / s1; hp = 0; }
    else if (A.anim_t < s1 + STAGE2_DUR) {
        stage = 2;
        prog = (A.anim_t - s1) / STAGE2_DUR;
        hp = (prog - 0.12f) / 0.88f;
        if (hp < 0) hp = 0;
    } else { stage = 3; prog = 1; hp = 1; }
    float t_vid = A.anim_t - s1;
    if (t_vid < 0) t_vid = 0;
    if (A.use_live_proc) {
        ss_render(&A.ss, dt, COLS, ROWS, A.proc_rgb, A.proc_dens, A.proc_glyph, g_ramp);
    } else {
        A.cur_f = video_frame(t_vid);
    }
    if (A.promote_t >= 0.0f) {
        A.promote_t += dt / 0.45f;
        if (A.promote_t >= 1.0f) A.promote_t = -1.0f;
        else hp = A.promote_t;
    }
    build_hud(mono_s(), hp);

    const uint8_t *vr, *vd, *vg;
    current_anim_buffers(&vr, &vd, &vg);
    render_lock_frame(out, BW, BH, COLS, ROWS, CW, CH, ATLAS_DATA, ATLAS_NUM_GLYPHS, g_ramp, 16,
                      stage, prog, A.desktop, A.desk_rgb, A.desk_dens, A.desk_glyph, vr, vd, vg,
                      A.cfg.color_mode, A.bg_u32, A.accent_u32, A.fg_u32, A.cfg.scanlines,
                      A.hud_g, A.hud_fg, A.hud_bg);
}

static void process_pending(void);

static void do_frame(uint32_t time_ms) {
    if (A.phase == PH_HANDOVER) return;
    static int nframes = 0, nskips = 0;
    static double t_rep = 0;
    int bi = free_buf();
    if (bi < 0) { nskips++; A.redraw_pending = 1; A.last_ms = time_ms; return; }
    nframes++;
    if (A.debug && mono_s() - t_rep > 1.0) { dbg("frames=%d skips=%d phase=%d anim_t=%.2f", nframes, nskips, A.phase, A.anim_t); t_rep = mono_s(); }
    A.redraw_pending = 0;

    float dt = 0;
    if (!A.first_frame) {
        dt = (float)(time_ms - A.prev_ms) / 1000.0f;
        if (dt < 0) dt = 0;
        if (dt > 0.04f) dt = 0.04f;
    }
    A.first_frame = 0;
    A.prev_ms = time_ms;
    A.last_ms = time_ms;

    double t0 = mono_s();
    float interval_ms = dt * 1000.0f;
    if (A.phase == PH_LIVE) {
        render_live(A.bufs[bi].px, dt);
        if (A.mode == M_DEMO && A.anim_t >= 4.8f) A.pending_shatter = 1;
    } else {
        if (dt > 0.025f) dt = 0.025f;
        A.shat_t += dt;
        float eff_t = A.shat_t < 0.0f ? 0.0f : A.shat_t;
        float eff_dt = A.shat_t < 0.0f ? 0.0f : dt;
        int alive = step_and_render_particles(A.bufs[bi].px, BW, BH, CW, CH, ATLAS_DATA, ATLAS_NUM_GLYPHS,
                                              A.particles, A.np, eff_t, eff_dt, 1820.0f, A.bg_u32);
        if (A.shat_t >= 0.0f && (alive <= 0 || A.shat_t >= SHATTER_DUR + 0.15f)) A.running = 0;
    }
    if (A.debug) {
        double ms = (mono_s() - t0) * 1000.0;
        if (!A.first_frame_logged) A.first_frame_logged = 1; else stat_add(A.phase, (float)ms, interval_ms);
        if (interval_ms > 14.0f || ms > 6.0) dbg("spike: phase=%d anim_t=%.3f shat_t=%.3f interval=%.1fms render=%.2fms", A.phase, A.anim_t, A.shat_t, interval_ms, ms);
    }
    present_buf(bi);
}

static void frame_done(void *data, struct wl_callback *cb, uint32_t time) {
    (void)data;
    wl_callback_destroy(cb);
    if (A.frame_cb == cb) A.frame_cb = NULL;
    do_frame(time);
}

/* ------------------------------------------------------------------ рассыпание / передача */
static int all_overlays_configured(void) {
    for (int i = 0; i < A.nouts; i++)
        if (A.outs[i].ovl.s && !A.outs[i].ovl.configured) return 0;
    return 1;
}

static void unlock_now(void) {
    if (A.lock) {
        ext_session_lock_v1_unlock_and_destroy(A.lock);
        A.lock = NULL;
        wl_display_roundtrip(A.dpy);
        A.lock_active = 0;
    }
}

static void start_shatter(void) {
    if (A.phase != PH_LIVE) return;
    snapshot_particles();
    A.shat_t = 0;
    A.first_frame = 1;
    dbg("shatter: %d particles", A.np);

    if (A.mode == M_DEMO || A.mode == M_SCREENSAVER) {
        for (int i = 0; i < A.nouts; i++) {
            Surf *s = &A.outs[i].ovl;
            if (!s->s) continue;
            make_empty_input(s->s);
            zwlr_layer_surface_v1_set_keyboard_interactivity(s->lyr, 0);
            wl_surface_commit(s->s);
        }
        A.phase = PH_SHATTER;
        return;
    }
    if (A.mode == M_STARTUP) { A.phase = PH_SHATTER; return; }

    if (A.mode == M_LOCK) {
        if (!A.layer_shell || A.np == 0) { unlock_now(); A.running = 0; return; }
        A.phase = PH_HANDOVER;
        if (A.frame_cb) { wl_callback_destroy(A.frame_cb); A.frame_cb = NULL; }
        /* кадр, идентичный последнему показанному на экране блокировки */
        int fb = free_buf();
        if (fb < 0) fb = (A.last_bi + 1) % NBUF;
        if (fb != A.last_bi) memcpy(A.bufs[fb].px, A.bufs[A.last_bi].px, (size_t)BW * BH * 4);
        A.overlay_kb = 0;
        A.overlay_clickthrough = 1;
        for (int i = 0; i < A.nouts; i++) create_layer_surface(&A.outs[i], 0, 1);
        for (int k = 0; k < 6 && !all_overlays_configured(); k++) wl_display_roundtrip(A.dpy);
        A.active_kind = 1;
        present_buf(fb);          /* оверлей получает тот же кадр до снятия блокировки */
        wl_display_roundtrip(A.dpy);
        unlock_now();
        for (int i = 0; i < A.nouts; i++) destroy_surf(&A.outs[i].lock);
        A.phase = PH_SHATTER;
        /* Если frame_done успел прийти во время PH_HANDOVER roundtrip, перезапускаем цикл кадров */
        if (!A.frame_cb) A.redraw_pending = 1;
        dbg("handover done");
    }
}

/* ------------------------------------------------------------------ клавиатура */
static void kb_keymap(void *d, struct wl_keyboard *k, uint32_t fmt, int32_t fd, uint32_t size) {
    (void)d; (void)k;
    if (fmt != WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1) { close(fd); return; }
    char *map = mmap(NULL, size, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (map == MAP_FAILED) return;
    struct xkb_keymap *km = xkb_keymap_new_from_string(A.xctx, map, XKB_KEYMAP_FORMAT_TEXT_V1, XKB_KEYMAP_COMPILE_NO_FLAGS);
    munmap(map, size);
    if (!km) return;
    struct xkb_state *st = xkb_state_new(km);
    if (A.xst) xkb_state_unref(A.xst);
    if (A.xmap) xkb_keymap_unref(A.xmap);
    A.xmap = km;
    A.xst = st;
}
static void kb_enter(void *d, struct wl_keyboard *k, uint32_t s, struct wl_surface *surf, struct wl_array *keys) { (void)d; (void)k; (void)s; (void)surf; (void)keys; }
static void kb_leave(void *d, struct wl_keyboard *k, uint32_t s, struct wl_surface *surf) { (void)d; (void)k; (void)s; (void)surf; A.rep_active = 0; }

static void utf8_pop(char *s, int *n) {
    size_t l = strlen(s);
    if (!l) return;
    while (l > 0 && ((unsigned char)s[l - 1] & 0xC0) == 0x80) l--;
    if (l > 0) l--;
    s[l] = 0;
    if (*n > 0) (*n)--;
}

static void sync_layout(void) {
    if (!A.xst || !A.xmap) return;
    xkb_layout_index_t li = xkb_state_serialize_layout(A.xst, XKB_STATE_LAYOUT_EFFECTIVE);
    const char *nm = xkb_keymap_layout_get_name(A.xmap, li);
    A.layout_ru = nm && (strcasestr(nm, "russian") || strcasestr(nm, "рус") || !strncasecmp(nm, "ru", 2));
    A.caps = xkb_state_mod_name_is_active(A.xst, XKB_MOD_NAME_CAPS, XKB_STATE_MODS_LOCKED) > 0;
}

static void submit(void) {
    if (A.mode == M_DEMO) { A.pending_shatter = 1; return; }
    if (A.pw_n == 0) {
        snprintf(A.error_msg, sizeof A.error_msg, "ВВЕДИТЕ ПАРОЛЬ");
        A.error_until = mono_s() + 0.55;
        return;
    }
    start_auth();
}

static void greeter_power(const char *action) {
    if (A.mode != M_GREETER && A.mode != M_LOCK) return;
    snprintf(A.error_msg, sizeof A.error_msg, "%s...", !strcmp(action, "reboot") ? "ПЕРЕЗАГРУЗКА" : "ВЫКЛЮЧЕНИЕ");
    A.error_until = mono_s() + 3.0;
    pid_t pid = fork();
    if (pid == 0) {
        execlp("systemctl", "systemctl", action, (char *)NULL);
        execlp("loginctl", "loginctl", action, (char *)NULL);
        _exit(1);
    }
}

static void handle_key(xkb_keysym_t sym, const char *utf8, int ctrl, int alt) {
    if (A.phase != PH_LIVE) return;
    if (A.mode == M_SCREENSAVER) {
        if (mono_s() - A.demo_start >= 0.25) A.pending_shatter = 1;
        return;
    }
    if (A.mode == M_DEMO && (sym == XKB_KEY_Escape || sym == XKB_KEY_Return || sym == XKB_KEY_KP_Enter || sym == XKB_KEY_space || sym == XKB_KEY_q || sym == XKB_KEY_Q)) {
        A.pending_shatter = 1;
        return;
    }
    if ((A.mode == M_GREETER || A.mode == M_LOCK) && sym == XKB_KEY_F11) { greeter_power("reboot"); return; }
    if ((A.mode == M_GREETER || A.mode == M_LOCK) && sym == XKB_KEY_F12) { greeter_power("poweroff"); return; }
    if (A.verifying) return;
    double now = mono_s();
    if (sym == XKB_KEY_Escape) { A.pw[0] = 0; A.pw_n = 0; A.editing_user = 0; return; }
    if (A.mode == M_GREETER && sym == XKB_KEY_Tab) { A.editing_user = !A.editing_user; return; }
    if (sym == XKB_KEY_Return || sym == XKB_KEY_KP_Enter) {
        if (A.editing_user) A.editing_user = 0;
        else submit();
        return;
    }
    if (sym == XKB_KEY_BackSpace) {
        if (A.editing_user) { int n = u8len(A.user); utf8_pop(A.user, &n); }
        else utf8_pop(A.pw, &A.pw_n);
        A.last_type = now;
        return;
    }
    if (ctrl && (sym == XKB_KEY_u || sym == XKB_KEY_U || sym == XKB_KEY_w || sym == XKB_KEY_W)) {
        if (A.editing_user) A.user[0] = 0; else { A.pw[0] = 0; A.pw_n = 0; }
        A.last_type = now;
        return;
    }
    /* Любой печатный UTF-8 символ из xkb_state (латиница, заглавные, цифры, NumPad, спецсимволы, кириллица) */
    if (!ctrl && !alt && utf8 && utf8[0]) {
        unsigned char b0 = (unsigned char)utf8[0];
        if (b0 < 32 || b0 == 127) return;
        size_t el = strlen(utf8);
        if (A.editing_user) {
            if (strlen(A.user) + el < sizeof A.user - 1 &&
                (b0 >= 128 || isalnum((int)b0) || b0 == '-' || b0 == '_' || b0 == '.'))
                strcat(A.user, utf8);
        } else if (strlen(A.pw) + el < sizeof A.pw - 1 && A.pw_n < 128) {
            strcat(A.pw, utf8);
            A.pw_n += u8len(utf8);
        }
        A.last_type = now;
        A.error_until = 0;
    }
}

static int64_t now_ms64(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static void kb_key(void *d, struct wl_keyboard *k, uint32_t serial, uint32_t time, uint32_t key, uint32_t state) {
    (void)d; (void)k; (void)serial; (void)time;
    if (!A.xst) return;
    xkb_keycode_t kc = key + 8;
    if (state != WL_KEYBOARD_KEY_STATE_PRESSED) {
        if (A.rep_active && A.rep_key == key) A.rep_active = 0;
        return;
    }
    xkb_keysym_t sym = xkb_state_key_get_one_sym(A.xst, kc);
    char utf8[32] = { 0 };
    int ul = xkb_state_key_get_utf8(A.xst, kc, utf8, sizeof utf8);
    if (ul <= 0 || ul >= (int)sizeof utf8) utf8[0] = 0;
    int ctrl = xkb_state_mod_name_is_active(A.xst, XKB_MOD_NAME_CTRL, XKB_STATE_MODS_EFFECTIVE) > 0;
    int alt = xkb_state_mod_name_is_active(A.xst, XKB_MOD_NAME_ALT, XKB_STATE_MODS_EFFECTIVE) > 0;
    handle_key(sym, utf8, ctrl, alt);

    /* Никогда не автоповторяем Enter / Esc / Tab */
    int non_rep = (sym == XKB_KEY_Return || sym == XKB_KEY_KP_Enter || sym == XKB_KEY_Escape || sym == XKB_KEY_Tab);
    if (!non_rep && !ctrl && !alt && A.xmap && xkb_keymap_key_repeats(A.xmap, kc) && A.rep_rate > 0) {
        A.rep_active = 1;
        A.rep_key = key;
        A.rep_sym = sym;
        snprintf(A.rep_utf8, sizeof A.rep_utf8, "%s", utf8);
        A.rep_next_ms = now_ms64() + A.rep_delay;
    }
}
static void kb_mods(void *d, struct wl_keyboard *k, uint32_t serial, uint32_t dep, uint32_t lat, uint32_t lock, uint32_t grp) {
    (void)d; (void)k; (void)serial;
    if (!A.xst) return;
    xkb_state_update_mask(A.xst, dep, lat, lock, 0, 0, grp);
    sync_layout();
}
static void kb_repeat(void *d, struct wl_keyboard *k, int32_t rate, int32_t delay) {
    (void)d; (void)k;
    A.rep_rate = rate;
    A.rep_delay = delay;
}
static const struct wl_keyboard_listener kb_listener = {
    .keymap = kb_keymap, .enter = kb_enter, .leave = kb_leave, .key = kb_key, .modifiers = kb_mods, .repeat_info = kb_repeat,
};

static int hit_greeter_btn(Surf *s, wl_fixed_t fx, wl_fixed_t fy) {
    if ((A.mode != M_GREETER && A.mode != M_LOCK) || !s || s->w <= 0 || s->h <= 0) return 0;
    double px = wl_fixed_to_double(fx);
    double py = wl_fixed_to_double(fy);
    int col = (int)(px * (double)COLS / (double)s->w);
    int row = (int)(py * (double)ROWS / (double)s->h);
    const int x0 = (COLS - 72) / 2, x1 = x0 + 71;
    const int by0 = 66; /* y0(54) + box_h(11) - 1 + 2 */
    if (row >= by0 && row <= by0 + 2) {
        if (col >= x0 + 2 && col <= x0 + 30) return 1;
        if (col >= x1 - 30 && col <= x1 - 2) return 2;
    }
    return 0;
}

static Surf *find_surf_by_wl(struct wl_surface *ws) {
    for (int i = 0; i < A.nouts; i++) {
        if (A.outs[i].ovl.s == ws) return &A.outs[i].ovl;
        if (A.outs[i].lock.s == ws) return &A.outs[i].lock;
    }
    return NULL;
}

static void ptr_enter(void *d, struct wl_pointer *p, uint32_t serial, struct wl_surface *s, wl_fixed_t x, wl_fixed_t y) {
    (void)d;
    A.ptr_surf = find_surf_by_wl(s);
    if (A.mode != M_GREETER && A.mode != M_LOCK) {
        wl_pointer_set_cursor(p, serial, NULL, 0, 0);
    } else {
        A.hover_btn = hit_greeter_btn(A.ptr_surf, x, y);
    }
}
static void ptr_leave(void *d, struct wl_pointer *p, uint32_t s, struct wl_surface *sf) {
    (void)d; (void)p; (void)s; (void)sf;
    A.ptr_surf = NULL;
    A.hover_btn = 0;
}
static void ptr_motion(void *d, struct wl_pointer *p, uint32_t t, wl_fixed_t x, wl_fixed_t y) {
    (void)d; (void)p; (void)t;
    if (A.mode == M_GREETER || A.mode == M_LOCK) A.hover_btn = hit_greeter_btn(A.ptr_surf, x, y);
}
static void ptr_button(void *d, struct wl_pointer *p, uint32_t s, uint32_t t, uint32_t b, uint32_t st) {
    (void)d; (void)p; (void)s; (void)t;
    if ((A.mode == M_DEMO || A.mode == M_SCREENSAVER) && st == WL_POINTER_BUTTON_STATE_PRESSED) {
        A.pending_shatter = 1;
        return;
    }
    if ((A.mode == M_GREETER || A.mode == M_LOCK) && b == 272 && st == WL_POINTER_BUTTON_STATE_PRESSED) {
        if (A.hover_btn == 1) greeter_power("reboot");
        else if (A.hover_btn == 2) greeter_power("poweroff");
    }
}
static void ptr_axis(void *d, struct wl_pointer *p, uint32_t t, uint32_t a, wl_fixed_t v) { (void)d; (void)p; (void)t; (void)a; (void)v; }
static void ptr_frame(void *d, struct wl_pointer *p) { (void)d; (void)p; }
static void ptr_axis_source(void *d, struct wl_pointer *p, uint32_t s) { (void)d; (void)p; (void)s; }
static void ptr_axis_stop(void *d, struct wl_pointer *p, uint32_t t, uint32_t a) { (void)d; (void)p; (void)t; (void)a; }
static void ptr_axis_discrete(void *d, struct wl_pointer *p, uint32_t a, int32_t v) { (void)d; (void)p; (void)a; (void)v; }
static const struct wl_pointer_listener ptr_listener = {
    .enter = ptr_enter, .leave = ptr_leave, .motion = ptr_motion, .button = ptr_button, .axis = ptr_axis,
    .frame = ptr_frame, .axis_source = ptr_axis_source, .axis_stop = ptr_axis_stop, .axis_discrete = ptr_axis_discrete,
};

static void seat_caps(void *d, struct wl_seat *seat, uint32_t caps) {
    (void)d;
    if ((caps & WL_SEAT_CAPABILITY_KEYBOARD) && !A.kbd) {
        A.kbd = wl_seat_get_keyboard(seat);
        wl_keyboard_add_listener(A.kbd, &kb_listener, NULL);
    }
    if ((caps & WL_SEAT_CAPABILITY_POINTER) && !A.ptr) {
        A.ptr = wl_seat_get_pointer(seat);
        wl_pointer_add_listener(A.ptr, &ptr_listener, NULL);
    }
}
static void seat_name(void *d, struct wl_seat *s, const char *n) { (void)d; (void)s; (void)n; }
static const struct wl_seat_listener seat_listener = { .capabilities = seat_caps, .name = seat_name };

static void out_geometry(void *d, struct wl_output *o, int32_t x, int32_t y, int32_t pw, int32_t ph, int32_t sp, const char *mk, const char *md, int32_t tr) {
    (void)d; (void)o; (void)x; (void)y; (void)pw; (void)ph; (void)sp; (void)mk; (void)md; (void)tr;
}
static void out_mode(void *d, struct wl_output *o, uint32_t f, int32_t w, int32_t h, int32_t r) { (void)d; (void)o; (void)f; (void)w; (void)h; (void)r; }
static const struct wl_output_listener out_listener = { .geometry = out_geometry, .mode = out_mode };

static void lock_locked(void *d, struct ext_session_lock_v1 *l) {
    (void)d; (void)l;
    A.locked_seen = 1;
    A.lock_active = 1;
    dbg("locked");
}
static void lock_finished(void *d, struct ext_session_lock_v1 *l) {
    (void)d; (void)l;
    dbg("lock finished (denied or ended)");
    if (!A.locked_seen) A.exit_code = 2;
    A.running = 0;
}
static const struct ext_session_lock_v1_listener lock_listener = { .locked = lock_locked, .finished = lock_finished };

static void reg_global(void *d, struct wl_registry *r, uint32_t name, const char *iface, uint32_t ver) {
    (void)d;
    if (!strcmp(iface, wl_compositor_interface.name)) A.comp = wl_registry_bind(r, name, &wl_compositor_interface, ver < 4 ? ver : 4);
    else if (!strcmp(iface, wl_shm_interface.name)) A.shm = wl_registry_bind(r, name, &wl_shm_interface, 1);
    else if (!strcmp(iface, wl_seat_interface.name) && !A.seat) {
        A.seat = wl_registry_bind(r, name, &wl_seat_interface, ver < 5 ? ver : 5);
        wl_seat_add_listener(A.seat, &seat_listener, NULL);
    } else if (!strcmp(iface, wl_output_interface.name) && A.nouts < MAXO) {
        Out *o = &A.outs[A.nouts++];
        memset(o, 0, sizeof *o);
        o->name = name;
        o->wo = wl_registry_bind(r, name, &wl_output_interface, 1);
        wl_output_add_listener(o->wo, &out_listener, NULL);
        if (A.started || A.phase == PH_HANDOVER) create_surface_for(o);
    } else if (!strcmp(iface, ext_session_lock_manager_v1_interface.name))
        A.lock_mgr = wl_registry_bind(r, name, &ext_session_lock_manager_v1_interface, 1);
    else if (!strcmp(iface, zwlr_layer_shell_v1_interface.name))
        A.layer_shell = wl_registry_bind(r, name, &zwlr_layer_shell_v1_interface, ver < 4 ? ver : 4);
    else if (!strcmp(iface, wp_viewporter_interface.name))
        A.viewporter = wl_registry_bind(r, name, &wp_viewporter_interface, 1);
}
static void reg_remove(void *d, struct wl_registry *r, uint32_t name) {
    (void)d; (void)r;
    for (int i = 0; i < A.nouts; i++) {
        if (A.outs[i].name != name) continue;
        int was_driver = (A.driver == &A.outs[i].lock || A.driver == &A.outs[i].ovl);
        if (A.ptr_surf == &A.outs[i].lock || A.ptr_surf == &A.outs[i].ovl) A.ptr_surf = NULL;
        destroy_surf(&A.outs[i].lock);
        destroy_surf(&A.outs[i].ovl);
        if (A.outs[i].wo) wl_output_destroy(A.outs[i].wo);
        for (int j = i + 1; j < A.nouts; j++) A.outs[j - 1] = A.outs[j];
        A.nouts--;
        memset(&A.outs[A.nouts], 0, sizeof A.outs[A.nouts]);
        if (was_driver) {
            if (A.frame_cb) { wl_callback_destroy(A.frame_cb); A.frame_cb = NULL; }
            A.driver = NULL;
            A.redraw_pending = 1;
        }
        break;
    }
}
static const struct wl_registry_listener app_reg_listener = { .global = reg_global, .global_remove = reg_remove };

/* ------------------------------------------------------------------ main */
static void crash_handler(int sig) {
    if (A.lock_active) execl("/usr/bin/hyprlock", "hyprlock", (char *)NULL);
    _exit(128 + sig);
}

static void detect_user(void) {
    struct passwd *pw = getpwuid(getuid());
    const char *cur = pw ? pw->pw_name : "user";
    if (A.mode != M_GREETER) { snprintf(A.user, sizeof A.user, "%s", cur); return; }
    snprintf(A.user, sizeof A.user, "%s", "user");
    setpwent();
    struct passwd *p;
    while ((p = getpwent())) {
        size_t sl = strlen(p->pw_shell);
        if (p->pw_uid >= 1000 && p->pw_uid < 60000 &&
            !(sl >= 7 && !strcmp(p->pw_shell + sl - 7, "nologin")) && !(sl >= 5 && !strcmp(p->pw_shell + sl - 5, "false"))) {
            snprintf(A.user, sizeof A.user, "%s", p->pw_name);
            break;
        }
    }
    endpwent();
}

static void prepare_synthetic_desktop(void) {
    static const int pool[] = { 0, 0, 1, 2, 3, 5 };
    int ar = (A.accent_u32 >> 16) & 255, ag = (A.accent_u32 >> 8) & 255, ab = A.accent_u32 & 255;
    for (int i = 0; i < ROWS * COLS; i++) {
        int d = (rnd() % 100) < 45 ? 0 : pool[rnd() % 6];
        A.desk_dens[i] = (uint8_t)d;
        A.desk_glyph[i] = g_ramp[d];
        A.desk_rgb[i * 3] = (uint8_t)(ar * d / 10);
        A.desk_rgb[i * 3 + 1] = (uint8_t)(ag * d / 10);
        A.desk_rgb[i * 3 + 2] = (uint8_t)(ab * d / 10);
    }
}

static void sigusr1_handler(int sig) {
    (void)sig;
    g_promote_lock = 1;
    if (A.wake_fd >= 0) {
        uint64_t one = 1;
        if (write(A.wake_fd, &one, 8) < 0) {}
    }
}

static void promote_screensaver_to_lock(void) {
    if (A.mode != M_SCREENSAVER || A.phase != PH_LIVE || A.promoting_lock) return;
    if (!A.lock_mgr) return;
    if (!pam_service_exists("ascii-lock")) {
        /* Без /etc/pam.d/ascii-lock не захватываем lock, выходим с кодом 4 -> lock.sh включит hyprlock */
        fprintf(stderr, "ascii-lock: отсутствует /etc/pam.d/ascii-lock — отказ от блокировки (fallback на hyprlock)\n");
        A.exit_code = 4;
        A.running = 0;
        return;
    }
    A.promoting_lock = 1;
    /* Захватываем ascii-lock.flock, чтобы повторный lock.sh видел активную блокировку и не запускал hyprlock */
    if (A.lock_flock_fd < 0) {
        const char *rd = getenv("XDG_RUNTIME_DIR");
        char lock_lf[300];
        snprintf(lock_lf, sizeof lock_lf, "%s/ascii-lock.flock", rd ? rd : "/tmp");
        int lfd = open(lock_lf, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
        if (lfd >= 0) {
            if (flock(lfd, LOCK_EX | LOCK_NB) == 0) A.lock_flock_fd = lfd;
            else close(lfd);
        }
    }
    if (A.ss_pid_path[0]) { unlink(A.ss_pid_path); A.ss_pid_path[0] = 0; }
    signal(SIGSEGV, crash_handler);
    signal(SIGBUS, crash_handler);
    signal(SIGFPE, crash_handler);
    signal(SIGABRT, crash_handler);
    /* Освобождаем frame callback от старой ovl-поверхности, иначе после её удаления
       request_frame() никогда не получит frame_done и lockscreen замёрзнет на первом кадре */
    if (A.frame_cb) {
        wl_callback_destroy(A.frame_cb);
        A.frame_cb = NULL;
    }
    A.driver = NULL;
    A.mode = M_LOCK;
    A.active_kind = 0;
    A.promote_t = 0.0f; /* плавно разворачивает HUD ввода пароля поверх текущей анимации */
    A.pw[0] = 0;
    A.pw_n = 0;
    /* Режим «Гибрид»: в ожидании шла процедурная анимация, а при переходе в lockscreen
       плавно переключаемся на основную видео-анимацию ASCII Lock / Greetd */
    if (A.cfg.screensaver_mode == 2 && A.use_live_proc) {
        if (pick_animation() == 0) {
            A.use_live_proc = 0;
            A.anim_t = A.have_desktop ? STAGE1_DUR : 0.0f;
        }
    }
    A.lock = ext_session_lock_manager_v1_lock(A.lock_mgr);
    ext_session_lock_v1_add_listener(A.lock, &lock_listener, NULL);
    for (int i = 0; i < A.nouts; i++) create_lock_surface(&A.outs[i]);
    for (int k = 0; k < 6; k++) {
        wl_display_roundtrip(A.dpy);
        int all_cfg = 1;
        for (int i = 0; i < A.nouts; i++)
            if (A.outs[i].lock.s && !A.outs[i].lock.configured) all_cfg = 0;
        if (all_cfg) break;
    }
    /* Тихо убираем временные layer-surfaces поверх уже заблокированного экрана */
    for (int i = 0; i < A.nouts; i++) destroy_surf(&A.outs[i].ovl);
    A.first_frame = 1;
    A.redraw_pending = 1;
    dbg("promoted screensaver -> lockscreen seamlessly");
}

static int is_builtin_ss_anim(const char *id) {
    if (!id || !id[0]) return 0;
    return !strcmp(id, "fireworks") || !strcmp(id, "starfield") ||
           !strcmp(id, "ascii-fire") || !strcmp(id, "ascii-donut") ||
           !strcmp(id, "crt-waves") || !strcmp(id, "matrix") ||
           !strcmp(id, "cube3d") || !strcmp(id, "tunnel") ||
           !strcmp(id, "aurora") || !strcmp(id, "metaballs") ||
           !strcmp(id, "rain") || !strcmp(id, "dna") ||
           !strcmp(id, "galaxy") || !strcmp(id, "boids") ||
           !strcmp(id, "blackhole") || !strcmp(id, "random");
}

int main(int argc, char **argv) {
    /* libgomp читает окружение при загрузке — перезапускаем себя с пассивным ожиданием потоков */
    if (!getenv("OMP_WAIT_POLICY")) {
        setenv("OMP_WAIT_POLICY", "passive", 1);
        setenv("OMP_NUM_THREADS", "4", 0);
        execv("/proc/self/exe", argv);
    }
    A.mode = M_LOCK;
    A.exit_code = 0;
    A.greetd_fd = -1;
    A.wake_fd = -1;
    A.lock_flock_fd = -1;
    A.promote_t = -1.0f;
    A.rep_delay = 400;
    A.rep_rate = 25;
    A.debug = getenv("ASCII_LOCK_DEBUG") != NULL;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--demo")) A.mode = M_DEMO;
        else if (!strcmp(argv[i], "--screensaver")) A.mode = M_SCREENSAVER;
        else if (!strcmp(argv[i], "--greeter")) A.mode = M_GREETER;
        else if (!strcmp(argv[i], "--startup-shatter")) A.mode = M_STARTUP;
        else if (!strcmp(argv[i], "--anim") && i + 1 < argc) A.anim_override = argv[++i];
    }
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--pam-test")) { /* диагностика: пароль со stdin */
            char pw[256] = "";
            if (!fgets(pw, sizeof pw, stdin)) pw[0] = 0;
            pw[strcspn(pw, "\r\n")] = 0;
            struct passwd *pwd = getpwuid(getuid());
            int ok = pam_verify(pwd ? pwd->pw_name : "", pw);
            printf("%s\n", ok ? "PAM_OK" : "PAM_FAIL");
            return ok ? 0 : 1;
        }
    }
    rand_seed_init();
    init_glyphs();
    detect_user();

    /* единственный экземпляр блокировки / скринсейвера */
    if (A.mode == M_LOCK || A.mode == M_SCREENSAVER) {
        const char *rd = getenv("XDG_RUNTIME_DIR");
        char lf[300];
        snprintf(lf, sizeof lf, "%s/%s", rd ? rd : "/tmp",
                 A.mode == M_SCREENSAVER ? "ascii-screensaver.flock" : "ascii-lock.flock");
        int fd = open(lf, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
        if (fd >= 0 && flock(fd, LOCK_EX | LOCK_NB) < 0) return 0;
        if (A.mode == M_LOCK) A.lock_flock_fd = fd;
        if (A.mode == M_SCREENSAVER) {
            /* Не запускаем скринсейвер поверх уже активного экрана блокировки */
            char lock_lf[300];
            snprintf(lock_lf, sizeof lock_lf, "%s/ascii-lock.flock", rd ? rd : "/tmp");
            int lfd = open(lock_lf, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
            if (lfd >= 0) {
                if (flock(lfd, LOCK_EX | LOCK_NB) < 0) { close(lfd); return 0; }
                flock(lfd, LOCK_UN);
                close(lfd);
            }
            snprintf(A.ss_pid_path, sizeof A.ss_pid_path, "%s/ascii-screensaver.pid", rd ? rd : "/tmp");
            FILE *pf = fopen(A.ss_pid_path, "w");
            if (pf) { fprintf(pf, "%d\n", (int)getpid()); fclose(pf); }
            signal(SIGUSR1, sigusr1_handler);
        }
    }

    /* конфиг */
    char conf[600];
    const char *home = getenv("HOME");
    const char *envc = getenv("ASCII_LOCK_CONF");
    if (envc) snprintf(conf, sizeof conf, "%s", envc);
    else if (A.mode == M_GREETER) snprintf(conf, sizeof conf, "/var/cache/ascii-lock/lock.conf");
    else snprintf(conf, sizeof conf, "%s/.config/ascii-lock/lock.conf", home ? home : "");
    config_load(&A.cfg, conf);
    if (A.cfg.nanims == 0) {
        char cd[600];
        if (A.mode == M_GREETER) snprintf(cd, sizeof cd, "/var/cache/ascii-lock");
        else snprintf(cd, sizeof cd, "%s/.cache/ascii-lock", home ? home : "");
        config_scan_cache(&A.cfg, cd);
    }
    A.accent_u32 = A.cfg.accent;
    A.fg_u32 = A.cfg.fg;
    A.warn_u32 = A.cfg.warn;
    {
        uint32_t r = (A.cfg.bg >> 16) & 255, g = (A.cfg.bg >> 8) & 255, b = A.cfg.bg & 255;
        if (r > 18) r = 18;
        if (g > 20) g = 20;
        if (b > 26) b = 26;
        A.bg_u32 = (r << 16) | (g << 8) | b;
    }
    A.xctx = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    A.wake_fd = eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
    read_battery();

    if (A.mode == M_STARTUP) {
        if (handoff_read() < 0) return 0;
    } else {
        int want_proc = 0;
        const char *proc_name = NULL;
        if (A.mode == M_SCREENSAVER && (A.cfg.screensaver_mode != 1 || is_builtin_ss_anim(A.anim_override))) {
            want_proc = 1;
            proc_name = A.anim_override ? A.anim_override : A.cfg.screensaver_anim;
        } else if (A.mode == M_DEMO && is_builtin_ss_anim(A.anim_override)) {
            want_proc = 1;
            proc_name = A.anim_override;
        }
        if (want_proc) {
            A.use_live_proc = 1;
            uint32_t seed = (uint32_t)time(NULL) ^ (uint32_t)getpid() ^ 0x9E3779B9u;
            int kind = ss_kind_from_name(proc_name, seed);
            ss_init(&A.ss, kind, seed);
            snprintf(A.anim.id, sizeof A.anim.id, "%s", proc_name ? proc_name : "fireworks");
        } else {
            if (pick_animation() < 0) {
                if (A.mode == M_SCREENSAVER) {
                    /* Безопасный fallback на встроенный фейерверк, если нет кэшированных видео */
                    A.use_live_proc = 1;
                    ss_init(&A.ss, SS_ANIM_FIREWORKS, (uint32_t)time(NULL) ^ (uint32_t)getpid());
                } else {
                    fprintf(stderr, "ascii-lock: нет анимаций (запустите converter.py --build-all)\n");
                    return 3;
                }
            }
        }
        if (A.mode == M_LOCK || A.mode == M_DEMO || A.mode == M_SCREENSAVER) {
            A.desktop = aligned_alloc(64, (size_t)BW * BH * 4);
            if (A.desktop && capture_screen_bgra((uint8_t *)A.desktop, BW, BH) == 0) {
                A.have_desktop = 1;
                analyze_bgra_cells((const uint8_t *)A.desktop, BW, BH, COLS, ROWS, CW, CH,
                                   A.desk_rgb, A.desk_dens, A.desk_glyph, g_ramp, 16, G_DA, G_PI, G_SL, G_BS);
            }
        }
        if (!A.have_desktop) prepare_synthetic_desktop();
    }
    dbg("init done: mode=%d anim=%s desktop=%d", A.mode, A.anim.id, A.have_desktop);

    A.dpy = wl_display_connect(NULL);
    if (!A.dpy) { fprintf(stderr, "ascii-lock: нет Wayland-соединения\n"); return 1; }
    A.reg = wl_display_get_registry(A.dpy);
    wl_registry_add_listener(A.reg, &app_reg_listener, NULL);
    wl_display_roundtrip(A.dpy);
    wl_display_roundtrip(A.dpy);
    if (!A.comp || !A.shm || shm_init() < 0) { fprintf(stderr, "ascii-lock: нет wl_compositor/wl_shm\n"); return 1; }

    A.running = 1;
    A.phase = PH_LIVE;
    A.first_frame = 1;

    if (A.mode == M_LOCK) {
        if (!pam_service_exists("ascii-lock")) {
            fprintf(stderr, "ascii-lock: отсутствует /etc/pam.d/ascii-lock — запустите sudo ./install-system-helpers.sh\n");
            return 4;
        }
        if (!A.lock_mgr) { fprintf(stderr, "ascii-lock: нет ext-session-lock-v1\n"); return 2; }
        signal(SIGSEGV, crash_handler);
        signal(SIGBUS, crash_handler);
        signal(SIGFPE, crash_handler);
        signal(SIGABRT, crash_handler);
        A.active_kind = 0;
        A.lock = ext_session_lock_manager_v1_lock(A.lock_mgr);
        ext_session_lock_v1_add_listener(A.lock, &lock_listener, NULL);
        for (int i = 0; i < A.nouts; i++) create_lock_surface(&A.outs[i]);
    } else {
        if (!A.layer_shell) { fprintf(stderr, "ascii-lock: нет wlr-layer-shell\n"); return 2; }
        A.active_kind = 1;
        if (A.mode == M_STARTUP) { A.overlay_kb = 0; A.overlay_clickthrough = 1; A.phase = PH_SHATTER; A.shat_t = -0.30f; }
        else { A.overlay_kb = 1; A.overlay_clickthrough = 0; }
        for (int i = 0; i < A.nouts; i++) create_layer_surface(&A.outs[i], A.overlay_kb, A.overlay_clickthrough);
    }
    wl_display_flush(A.dpy);
    A.demo_start = mono_s();

    while (A.running) {
        int disp_err = 0;
        while (wl_display_prepare_read(A.dpy) != 0) {
            if (wl_display_dispatch_pending(A.dpy) < 0) { disp_err = 1; break; }
        }
        if (disp_err) break;
        wl_display_flush(A.dpy);
        struct pollfd pf[2] = { { wl_display_get_fd(A.dpy), POLLIN, 0 }, { A.wake_fd, POLLIN, 0 } };
        int timeout = -1;
        if (A.rep_active) {
            int64_t d = A.rep_next_ms - now_ms64();
            timeout = d < 0 ? 0 : (int)d;
        }
        if (A.error_until > 0 || A.verifying) timeout = timeout < 0 || timeout > 50 ? 50 : timeout;
        if (A.mode == M_DEMO) timeout = timeout < 0 || timeout > 100 ? 100 : timeout;
        int pr = poll(pf, 2, timeout);
        if (pr > 0 && (pf[0].revents & POLLIN)) {
            if (wl_display_read_events(A.dpy) < 0) break;
        } else wl_display_cancel_read(A.dpy);
        if (wl_display_dispatch_pending(A.dpy) < 0) break;

        /* Жёсткий предохранитель для --demo: предпросмотр НИКОГДА не может зависнуть и заблокировать экран */
        if (A.mode == M_DEMO) {
            double elapsed = mono_s() - A.demo_start;
            if (elapsed >= 7.5) { A.running = 0; break; }
            if (elapsed >= 5.5 && A.phase == PH_LIVE) A.pending_shatter = 1;
        }

        if (pr > 0 && (pf[1].revents & POLLIN)) {
            uint64_t v;
            if (read(A.wake_fd, &v, 8) < 0) {}
        }
        if (A.rep_active && now_ms64() >= A.rep_next_ms) {
            handle_key(A.rep_sym, A.rep_utf8, 0, 0);
            A.rep_next_ms += 1000 / (A.rep_rate > 0 ? A.rep_rate : 25);
        }
        int cur_auth = __atomic_load_n(&A.auth_state, __ATOMIC_ACQUIRE);
        if (A.verifying && cur_auth != 0) {
            A.verifying = 0;
            __atomic_store_n(&A.auth_state, 0, __ATOMIC_RELEASE);
            if (cur_auth == 1) {
                if (A.mode == M_GREETER) {
                    snapshot_particles();
                    handoff_write();
                    const char *cmd = access("/usr/local/bin/niri-quiet-session", X_OK) == 0
                        ? "[\"/usr/local/bin/niri-quiet-session\"]"
                        : (access("/usr/bin/niri-session", X_OK) == 0 ? "[\"niri-session\"]" : "[\"niri\",\"--session\"]");
                    char msg[400], resp[1024], rt[32] = "";
                    snprintf(msg, sizeof msg,
                             "{\"type\":\"start_session\",\"cmd\":%s,\"env\":[\"XDG_SESSION_TYPE=wayland\",\"XDG_CURRENT_DESKTOP=niri\"]}", cmd);
                    int started = 0;
                    if (A.greetd_fd >= 0) {
                        if (g_send(A.greetd_fd, msg) == 0 && g_recv(A.greetd_fd, resp, sizeof resp) > 0 &&
                            json_str(resp, "type", rt, sizeof rt) == 0 && !strcmp(rt, "success")) {
                            started = 1;
                        } else {
                            g_send(A.greetd_fd, "{\"type\":\"cancel_session\"}");
                            g_recv(A.greetd_fd, resp, sizeof resp);
                        }
                        close(A.greetd_fd);
                        A.greetd_fd = -1;
                    }
                    explicit_bzero(A.pw, sizeof A.pw);
                    A.pw_n = 0;
                    if (started) {
                        A.running = 0;
                    } else {
                        snprintf(A.error_msg, sizeof A.error_msg, "НЕ УДАЛОСЬ ЗАПУСТИТЬ NIRI");
                        A.error_until = mono_s() + 1.5;
                    }
                } else {
                    explicit_bzero(A.pw, sizeof A.pw);
                    A.pw_n = 0;
                    A.pending_shatter = 1;
                }
            } else {
                explicit_bzero(A.pw, sizeof A.pw);
                A.pw_n = 0;
                if (A.mode == M_LOCK && A.auth_err[0] && !strstr(A.auth_err, "(7)"))
                    snprintf(A.error_msg, sizeof A.error_msg, "%.90s", A.auth_err);
                else
                    snprintf(A.error_msg, sizeof A.error_msg, "%s",
                             A.mode == M_GREETER ? "ОШИБКА ВХОДА · ПРОВЕРЬТЕ ПАРОЛЬ" : "ДОСТУП ЗАПРЕЩЁН · НЕВЕРНЫЙ ПАРОЛЬ");
                A.error_until = mono_s() + 1.1;
            }
        }
        if (g_promote_lock && A.mode == M_SCREENSAVER) {
            g_promote_lock = 0;
            promote_screensaver_to_lock();
        }
        if (A.pending_shatter) { A.pending_shatter = 0; start_shatter(); }
        if (A.redraw_pending) do_frame(A.last_ms + 8);
    }

    if (A.ss_pid_path[0]) unlink(A.ss_pid_path);
    if (A.debug) stat_report();
    if (A.lock) unlock_now();
    if (A.dpy) { wl_display_flush(A.dpy); wl_display_roundtrip(A.dpy); }
    return A.exit_code;
}
