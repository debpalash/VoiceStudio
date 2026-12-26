# ElevenLabs-compatible API

Apps, SDKs and automations written for ElevenLabs can use VoiceStudio instead by
changing one setting: the base URL. Point them at
`http://<host>:<port>/elevenlabs` (for the desktop app on the same machine,
`http://127.0.0.1:3900/elevenlabs`). Everything runs on your machine; nothing is
sent to ElevenLabs.

```python
import os

from elevenlabs.client import ElevenLabs

client = ElevenLabs(
    base_url="http://127.0.0.1:3900/elevenlabs",
    # The backend's API key when it has one; leave it unset otherwise. A wrong
    # key is refused even where no key is needed (Docker, a trusted network).
    api_key=os.environ.get("OMNIVOICE_API_KEY"),
)
voices = client.voices.search().voices
audio = client.text_to_speech.convert(
    voice_id=voices[0].voice_id,
    text="Hello from VoiceStudio.",
    model_id="eleven_multilingual_v2",
    output_format="mp3_44100_128",
)
with open("hello.mp3", "wb") as f:
    for chunk in audio:
        f.write(chunk)
```

```bash
curl http://127.0.0.1:3900/elevenlabs/v1/text-to-speech/default?output_format=pcm_16000 \
  -H "Content-Type: application/json" \
  -d '{"text":"Hello from VoiceStudio."}' --output hello.pcm
```

Two things the ElevenLabs libraries do on their own:

- The JavaScript library does not start without a key. When your backend has none,
  pass any text, such as `apiKey: 'local'`, from the same machine.
- `convert_realtime` in the Python library always connects with `wss://`. For a
  plain `http://` address, set it back once after creating the client:
  `client.text_to_speech._ws_base_url = "ws://127.0.0.1:3900/elevenlabs"`.

## Endpoints

| Endpoint | Notes |
|---|---|
| `POST /v1/text-to-speech/{voice_id}` | Whole file. |
| `POST /v1/text-to-speech/{voice_id}/stream` | PCM, μ-law and A-law stream sentence by sentence, or chunk by chunk on engines with native streaming. |
| `POST /v1/text-to-speech/{voice_id}/with-timestamps` (and `/stream/with-timestamps`) | Audio as `audio_base64` plus the start and end time of every character, for captions and highlighting. With a speech-recognition model installed, the take is recognized to time the words (`X-OmniVoice-Alignment: recognized`); otherwise the timings are estimated from the speech span (`estimated`). The stream variant sends the same result as short lines of JSON, each with the next piece of audio and the characters that start in it; it starts once the whole take is ready. |
| `WS /v1/text-to-speech/{voice_id}/stream-input` | Input streaming: send text as it is produced, as `{"text": "..."}` messages, and receive `{"audio": base64, "normalizedAlignment": ...}` messages sentence by sentence. A sentence end, about 290 buffered characters, `"flush": true` or the closing `{"text": ""}` triggers speech; the stream ends with `{"isFinal": true}`. Query: `model_id`, `output_format`, `language_code`, `inactivity_timeout`. Timings are estimated from each sentence's speech span. Remote clients send the API key as the `xi-api-key` header. |
| `WS /v1/text-to-speech/{voice_id}/multi-stream-input` | The live connection voice agents use (Pipecat and LiveKit), kept open for a whole conversation. Each reply has its own `context_id`: `{"text": "...", "context_id": "a"}` adds text, `"flush": true` speaks it now, `"close_context": true` ends the reply after its text is spoken, and `"close_socket": true` ends all of them. Answers carry `contextId`, and `isFinal` ends a reply. Replies take turns, so a new one does not wait for the rest of one the listener interrupted. Up to 16 replies at once; more are refused without touching the others. |
| `POST /v1/text-to-dialogue` and `/stream` | Several voices taking turns in one recording: each line is spoken in its `voice_id`, with a short pause between lines. Up to 50 lines and 4,096 characters in total. |
| `POST /v1/speech-to-speech/{voice_id}` | Voice changer: says the uploaded speech in a voice profile's voice, keeping its timing and intonation (the app's Convert → Keep my delivery). Without a voice-conversion engine it transcribes and re-speaks the clip instead and sets `X-OmniVoice-Fallback: respoken`. Also answers at `/v1/voice-changer/{voice_id}` (the path the ElevenLabs SDKs use) and at the `/stream` form of either path. It takes audio; a video file returns `415 unsupported_file_type`. |
| `POST /v1/sound-generation` | Sound effects from a description; needs Tools → Sound effects installed. `prompt_influence` and `loop` are accepted without effect. |
| `POST /v1/speech-to-text` | Uses the active speech-recognition engine; returns `words` with `spacing` items. `diarize=true` adds `speaker_id` to each word; if speaker identification can't run, the transcript comes back without labels and `X-OmniVoice-Diarization-Error` says why. |
| `POST /v1/audio-isolation` | The voice from a recording, with music and background removed (Demucs, as in Dubbing). The request never downloads a model: until vocals have been separated once in the app (Dubbing or Clean audio), it returns `400 audio_isolation_model_missing`. Either Demucs model cache counts: the Hugging Face cache Demucs 4.1 uses, or the torch hub checkpoint older versions use. |
| `POST /v1/dubbing`, `GET /v1/dubbing/{dubbing_id}`, `GET /v1/dubbing/{dubbing_id}/audio/{language_code}`, `DELETE /v1/dubbing/{dubbing_id}` | Dubs an uploaded video into `target_lang` on the app's batch queue, where it also appears on the Batch page. Poll until `status` is `dubbed`, then download the video. Upload the video as `file`; `source_url` links are not fetched. `drop_background_audio=true` replaces the soundtrack instead of keeping the music. Deleting needs administrator access. |
| `GET /v1/history`, `GET /v1/history/{id}`, `GET /v1/history/{id}/audio`, `DELETE /v1/history/{id}` | The takes saved in the app's generation history (newest first, paged with `page_size` and `start_after_history_item_id`, filtered by `voice_id`), their WAV audio, and deletion (administrator access). |
| `GET /v1/voices`, `GET /v2/voices`, `GET /v1/voices/{voice_id}` | Your voice profiles (`cloned`) plus `default`, the active engine's own voice. |
| `POST /v1/voices/add` | Instant voice cloning: saves the recording as a new cloned voice, as adding a voice in the app does, and returns its `voice_id`. VoiceStudio clones from one reference recording, the first file sent; a file that cannot be read as audio is refused with 422 (a compressed file that can't be checked, for example without FFmpeg, is kept). In Python pass an open file (`open("voice.wav", "rb")`), not its path. `labels.language` sets the voice's language. |
| `DELETE /v1/voices/{voice_id}` | Deletes a voice. Remote callers need the API key (administrator access), as in the app. |
| `GET /v1/voices/settings/default`, `GET /v1/voices/{voice_id}/settings` | ElevenLabs' default values, for clients that read them first. |
| `GET /v1/models` | The ElevenLabs model ids below, plus every installed VoiceStudio engine. |

## How requests map

- **Voices:** `voice_id` is a voice-profile id from `GET /v1/voices`, `default`,
  or one of the engine's own voice names. Any other name, including an ElevenLabs
  voice id, returns `404 voice_not_found`. (A custom MLX model receives other names
  as sent, because its voices can't be listed.)
- **Models:** `eleven_*` model ids (`eleven_multilingual_v2`,
  `eleven_flash_v2_5`, `eleven_v3`, …) use the engine that is active in the app.
  A VoiceStudio engine id, such as `voxcpm2`, uses that engine.
- **Output formats:** `mp3_<rate>_<kbps>` (for example `mp3_44100_128` or
  `mp3_22050_32`), `opus_48000_<kbps>`, `wav_<rate>`, `pcm_8000`, `pcm_16000`,
  `pcm_22050`, `pcm_24000`, `pcm_32000`, `pcm_44100`, `pcm_48000`, `ulaw_8000` and
  `alaw_8000`, each delivered at exactly the rate and bitrate it names; other
  combinations return 422. MP3 takes the standard bitrates for its rate: 32–320
  kbps (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320) at 32 kHz
  and above, 32–160 kbps (32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160) below.
  Opus is encoded at a constant bitrate. PCM and WAV are 16-bit; PCM is little-endian mono.
- **Voice settings:** `speed` is applied. `stability`, `similarity_boost`,
  `style` and `use_speaker_boost` have no VoiceStudio equivalent and are
  accepted without effect.
- **Also applied:** `language_code`, `seed`, and your
  [pronunciation dictionary](expressive-speech.md).
- **Limits:** up to 4,096 characters per text-to-speech request (use the
  Long-form page for longer scripts), 2 GB per recording for speech to text and voice isolation, and 64 MB for
  the voice changer. An upload over 2 GB is refused with `413 file_too_large` as it arrives,
  before it is saved.
- **Errors** use ElevenLabs' shape, `{"detail": {"status": "...", "message": "..."}}`.
  Something that is not installed yet (a speech-recognition model, sound effects)
  answers a `POST` with 400, because ElevenLabs' libraries retry a 409 without the
  uploaded file.

Generated audio carries VoiceStudio's AI watermark, as on every other route.

## Authentication

Requests from the same machine need no key. Remote requests need the backend's
API key, sent as `xi-api-key` (what ElevenLabs SDKs send) or as
`Authorization: Bearer <key>`. `xi-api-key` is accepted only on `/elevenlabs`
routes. See [API authentication](api-auth.md).
