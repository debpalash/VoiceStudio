#include <jni.h>
#include <string.h>
#include "VSTinyASR.h"

#define BRIDGE(name) Java_com_voicestudio_mobile_local_NativeTinyASR_##name

static jbyteArray bytes(JNIEnv *env, const char *json) {
    if (!json) return NULL;
    jsize n = (jsize)strlen(json);
    jbyteArray data = (*env)->NewByteArray(env, n);
    if (data) (*env)->SetByteArrayRegion(env, data, 0, n, (const jbyte *)json);
    return data;
}

JNIEXPORT jlong JNICALL BRIDGE(open)(JNIEnv *env, jobject self, jstring model, jstring vad,
                                     jstring language, jboolean live) {
    const char *m = (*env)->GetStringUTFChars(env, model, NULL);
    const char *v = m ? (*env)->GetStringUTFChars(env, vad, NULL) : NULL;
    const char *l = v ? (*env)->GetStringUTFChars(env, language, NULL) : NULL;
    VSTinyASR *s = l ? vs_tiny_open(m, v, l, live) : NULL;
    if (l) (*env)->ReleaseStringUTFChars(env, language, l);
    if (v) (*env)->ReleaseStringUTFChars(env, vad, v);
    if (m) (*env)->ReleaseStringUTFChars(env, model, m);
    return (jlong)(intptr_t)s;
}

JNIEXPORT jbyteArray JNICALL BRIDGE(feed)(JNIEnv *env, jobject self, jlong h, jfloatArray input, jint rate) {
    jsize n = input ? (*env)->GetArrayLength(env, input) : 0;
    jfloat *pcm = input ? (*env)->GetFloatArrayElements(env, input, NULL) : NULL;
    if (input && !pcm) return NULL;
    const char *json = vs_tiny_feed((VSTinyASR *)(intptr_t)h, pcm, n, rate);
    if (pcm) (*env)->ReleaseFloatArrayElements(env, input, pcm, JNI_ABORT);
    return bytes(env, json);
}

JNIEXPORT jbyteArray JNICALL BRIDGE(next)(JNIEnv *env, jobject self, jlong h) {
    return bytes(env, vs_tiny_next((VSTinyASR *)(intptr_t)h));
}

JNIEXPORT void JNICALL BRIDGE(close)(JNIEnv *env, jobject self, jlong h) {
    vs_tiny_close((VSTinyASR *)(intptr_t)h);
}

JNIEXPORT jint JNICALL BRIDGE(available)(JNIEnv *env, jobject self) {
    return vs_tiny_available();
}
