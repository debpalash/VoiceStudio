#pragma once
#include <stdint.h>
typedef struct VSTinyASR VSTinyASR;
int vs_tiny_available(void);
VSTinyASR *vs_tiny_open(const char *weights, const char *vad, const char *language, int live);
// Returned UTF-8 JSON is borrowed until the next call on the same handle.
// A null input finishes the utterance. Drain file pieces with vs_tiny_next.
const char *vs_tiny_feed(VSTinyASR *s, const float *pcm, int count, int rate);
const char *vs_tiny_next(VSTinyASR *s);
void vs_tiny_close(VSTinyASR *s);
