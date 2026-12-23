# Features and engines

Engine availability depends on installed models, hardware, and configured providers.

## Features

- **Voice Cloning** - [Audio quality, export precision, and local checks](audio-quality.md)
- **Voice Design**
- **Video Dubbing**
- **Dictation Widget**
- **Vocal Isolation**
- **Speaker Diarization**
- **Batch Queue**
- **MCP Server**
- **AI Watermark**
- **Local-first**
- **GPU Auto-Detect**
- **Remote Model Downloads**
- **Extensible**

## Speech generation

- **VoiceStudio** (default, powered by k2-fsa/OmniVoice)
- omnivoice-subprocess — [Guide](engines/omnivoice-subprocess.md)
- CosyVoice 3 — [Guide](engines/cosyvoice.md)
- KittenTTS
- MLX-Audio
- VoxCPM2
- MOSS-TTS-Nano
- gpt-sovits
- sherpa-onnx
- **IndexTTS 2.5** ⚡ — [Guide](engines/indextts.md)
- omnivoice-gguf
- supertonic3
- **MOSS-TTS-v1.5** — [Guide](engines/moss-tts-v15.md)
- **dots.tts** — [Guide](engines/dots-tts.md)
- **Confucius4-TTS** — [Guide](engines/confucius4-tts.md)
- ming-tts — [Guide](engines/ming-tts.md)
- zonos3-small — [Guide](engines/zonos3-small.md)
- pockettts
- audiocpp — [Guide](engines/audio-cpp.md)
- audiocpp-dots — [Guide](engines/audio-cpp.md)
- audiocpp-drama3 — [Guide](engines/audio-cpp.md)
- CosyVoice 3 GGUF — [Vulkan setup](engines/cosyvoice-gguf.md)

## Transcription

- **WhisperX** (default)
- Faster-Whisper
- MLX Whisper
- PyTorch Whisper
- Parakeet TDT
- Parakeet TDT v3 (MLX)
- Moonshine
- FunASR
- **Cohere Transcribe 2 (Nano)** ([Guide](engines/cohere-transcribe-nano.md)), 14 languages; does not report the detected one, so pin the language for dubs and use another engine for batch jobs
- **sherpa-onnx** (live dictation)
- **OpenAI-compatible** ⚠️ configured server
