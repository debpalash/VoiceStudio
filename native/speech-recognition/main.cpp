// Local worker. The parent sends framed UTF-8 vocabulary and 16 kHz mono floats.
// Keep model tensors resident between utterances. Never write user text to logs.
#include <transcribe.h>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#ifdef _WIN32
#include <filesystem>
#include <fcntl.h>
#include <io.h>
#endif

static void number(uint32_t n) { fwrite(&n, sizeof(n), 1, stdout); }
static void text(const char *s) {
    const auto n = s ? strlen(s) : 0;
    number(n);
    if (n) fwrite(s, 1, n, stdout);
}

#ifdef _WIN32
int wmain(int argc, wchar_t **argv) {
#else
int main(int argc, char **argv) {
#endif
    if (argc != 2) return 2;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    const auto utf8 = std::filesystem::path(argv[1]).u8string();
    const auto *model = reinterpret_cast<const char *>(utf8.c_str());
#else
    const auto *model = argv[1];
#endif
    transcribe_session *session = nullptr;
    if (transcribe_open(model, nullptr, nullptr, &session) != TRANSCRIBE_OK) return 3;
    // Protocol version. 2 adds the segment rows after the words.
    number(2);
    fflush(stdout);
    uint32_t size;
    while (fread(&size, sizeof(size), 1, stdin) == 1) {
        if (size > 65536) return 4;
        std::string hint(size, '\0');
        if (fread(hint.data(), 1, size, stdin) != size) return 4;
        uint32_t count;
        if (fread(&count, sizeof(count), 1, stdin) != 1 || count > 16000 * 3600) return 4;
        std::vector<float> audio(count);
        if (fread(audio.data(), sizeof(float), count, stdin) != count) return 4;
        transcribe_run_params params;
        transcribe_run_params_init(&params);
        if (!hint.empty()) params.prompt = hint.c_str();
        const auto status = transcribe_run(session, audio.data(), count, &params);
        number(status);
        if (status == TRANSCRIBE_OK) {
            text(transcribe_full_text(session));
            text(transcribe_detected_language(session));
            const int words = transcribe_n_words(session);
            number(words);
            for (int i = 0; i < words; ++i) {
                transcribe_word word;
                transcribe_word_init(&word);
                if (transcribe_get_word(session, i, &word) != TRANSCRIBE_OK) return 5;
                number(word.t0_ms);
                number(word.t1_ms);
                text(word.text);
            }
            // Whisper models time segments, not words.
            const int segments = transcribe_returned_timestamp_kind(session) == TRANSCRIBE_TIMESTAMPS_NONE
                ? 0 : transcribe_n_segments(session);
            number(segments);
            for (int i = 0; i < segments; ++i) {
                transcribe_segment segment;
                transcribe_segment_init(&segment);
                if (transcribe_get_segment(session, i, &segment) != TRANSCRIBE_OK) return 5;
                number(segment.t0_ms);
                number(segment.t1_ms);
                text(segment.text);
            }
        }
        fflush(stdout);
    }
    transcribe_close(session);
}
