#include "VSTinyASR.h"
#ifdef __APPLE__
#include <TargetConditionals.h>
#endif

#if defined(__ANDROID__) || TARGET_OS_IOS || defined(VS_TEST_TINYASR)
#if TARGET_OS_IOS
#include "generated/tinyasr.h"
#else
#include "tinyasr.h"
#endif
#include <stdlib.h>
#include <zlib.h>

struct VSTinyASR {
    tinyasr_models *model;
    tinyasr_session *live;
    tinyasr_file *file;
    int rate, phase;
    float last;
    int finished;
};

int vs_tiny_available(void) { return tinyasr_version() == 10; }

void vs_tiny_close(VSTinyASR *s) {
    if (!s) return;
    if (s->live) tinyasr_session_free(s->live);
    if (s->file) tinyasr_file_free(s->file);
    if (s->model) tinyasr_free(s->model);
    free(s);
}

// Inputs were SHA-256 verified by the model store. Bound inflated data too.
static uint8_t *unpack(const char *path, int limit, size_t *size) {
    gzFile fd = gzopen(path, "rb");
    if (!fd) return NULL;
    uint8_t *data = malloc(limit);
    int n = data ? gzread(fd, data, limit) : -1;
    int ok = n > 0 && n < limit && gzeof(fd);
    if (gzclose(fd) != Z_OK || !ok) { free(data); return NULL; }
    *size = n;
    return data;
}

VSTinyASR *vs_tiny_open(const char *weights, const char *vad, const char *language, int live) {
    if (!vs_tiny_available()) return NULL;
    VSTinyASR *s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    size_t nw, nv;
    uint8_t *w = unpack(weights, 96 << 20, &nw);
    uint8_t *v = unpack(vad, 8 << 20, &nv);
    if (w && v) s->model = tinyasr_load(w, nw, v, nv, NULL, 0);
    free(w);
    free(v);
    if (s->model) {
        tinyasr_set_threads(s->model, 2);
        if (live) s->live = tinyasr_session_new(s->model, language, NULL, 4, 1, NULL, 0);
        else s->file = tinyasr_file_new(s->model, language, 4, NULL, 0);
    }
    if (!s->live && !s->file) { vs_tiny_close(s); return NULL; }
    return s;
}

const char *vs_tiny_feed(VSTinyASR *s, const float *pcm, int count, int rate) {
    if (!s || s->finished) return NULL;
    if (!pcm) {
        s->finished = 1;
        if (s->live) return tinyasr_session_finish(s->live);
        tinyasr_file_finish(s->file);
        return "[]";
    }
    if (rate < 8000 || rate > 192000 || count <= 0 || count > rate * 30 ||
        (s->rate && rate != s->rate)) return NULL;
    float *converted = NULL;
    if (rate != 16000) {
        // Preserve phase and the previous sample across microphone buffers.
        converted = malloc(((int64_t)count * 16000 / rate + 2) * sizeof(float));
        if (!converted) return NULL;
        int n = 0;
        if (!s->rate) { s->last = pcm[0]; s->phase = 16000; }
        for (int i = 0; i < count; ++i) {
            while (s->phase <= 16000) {
                converted[n++] = s->last + (pcm[i] - s->last) * (s->phase / 16000.f);
                s->phase += rate;
            }
            s->phase -= 16000;
            s->last = pcm[i];
        }
        pcm = converted;
        count = n;
    }
    s->rate = rate;
    const char *result = "[]";
    if (count && s->live) result = tinyasr_session_push(s->live, pcm, count);
    if (count && s->file) tinyasr_file_push(s->file, pcm, count);
    free(converted);
    return result;
}

const char *vs_tiny_next(VSTinyASR *s) {
    return s && s->file ? tinyasr_file_next(s->file) : NULL;
}
#else
// Host-only Swift package tests run without any bundled phone runtimes.
int vs_tiny_available(void) { return 0; }
VSTinyASR *vs_tiny_open(const char *w, const char *v, const char *l, int mode) { return 0; }
const char *vs_tiny_feed(VSTinyASR *s, const float *p, int n, int rate) { return 0; }
const char *vs_tiny_next(VSTinyASR *s) { return 0; }
void vs_tiny_close(VSTinyASR *s) {}
#endif
