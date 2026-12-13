/*
 * Minimal LD_PRELOAD shim for Telegram Desktop on Wayland + Mesa 26.3+.
 * Forces Telegram's -webviewhelper to skip libwebkitgtk-6.0 (GTK4, which fails
 * to map inside QtWaylandCompositor without EGL_WL_bind_wayland_display) and
 * fall back to libwebkit2gtk-4.1 (GTK3), keeping native Wayland + 2-finger
 * touchpad swipe-to-reply + working Mini Apps.
 *
 * Build:
 *   gcc -shared -fPIC -O2 ~/.local/lib/telegram-prefer-webkit41.c \
 *       -o ~/.local/lib/telegram-prefer-webkit41.so -ldl
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>

void *dlopen(const char *filename, int flags) {
    static void *(*real_dlopen)(const char *, int) = NULL;
    if (!real_dlopen) {
        real_dlopen = dlsym(RTLD_NEXT, "dlopen");
        if (!real_dlopen) {
            return NULL;
        }
    }
    if (filename && strstr(filename, "libwebkitgtk-6.0")) {
        return NULL;
    }
    return real_dlopen(filename, flags);
}
