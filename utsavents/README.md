# Pari's voice for Utsavents (VoiceStudio)

This folder runs VoiceStudio as a **private** voice server for Pari, the Utsavents assistant,
and clones Pari's voice from a recording.

> Voice recordings are **not** stored in this repository (it is public, and `.gitignore` keeps
> audio out). Keep `pari-reference-1.wav` / `pari-reference-2.wav` on your computer.

## What you need

- A Linux server (or the same server as Utsavents) with Docker. An **NVIDIA GPU** is strongly
  recommended so Pari starts speaking quickly; CPU works but is slow.
- About 10 GB of free disk for the voice models.
- Your cleaned recording: `pari-reference-1.wav` (about 20 seconds, clean speech).

## 1. Start VoiceStudio

```bash
cd utsavents
cp .env.example .env
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'   # paste into OMNIVOICE_API_KEY in .env
docker compose --env-file .env up -d
docker compose ps        # wait until "healthy" (first start can take a few minutes)
```

VoiceStudio listens on `127.0.0.1:3900` only: nothing on the internet can reach it.

## 2. Clone Pari's voice

Open VoiceStudio from your own computer through an SSH tunnel:

```bash
ssh -L 3900:127.0.0.1:3900 you@your-server
```

Then open <http://localhost:3900> in your browser and:

1. Go to **Voice cloning** and add `pari-reference-1.wav`.
2. Let it write the transcript (it offers to install Whisper), or type exactly what you said.
3. Allow the voice model download (OmniVoice) when asked.
4. Generate a test line, e.g. `ನಮಸ್ಕಾರ, ನಾನು ಪರಿ. ಹಾಲ್ ಬುಕ್ ಮಾಡೋದು ತುಂಬಾ ಸುಲಭ.` and an English line.
   If it does not sound right, try `pari-reference-2.wav`.
5. **Save the voice profile as `Pari`.**

## 3. Connect Utsavents

On the Utsavents server, set (environment or secret manager):

```
VOICESTUDIO_URL=http://127.0.0.1:3900        # VoiceStudio on the same machine
VOICESTUDIO_API_KEY=<the OMNIVOICE_API_KEY from .env>
VOICESTUDIO_MODEL=omnivoice
```

Leave `ELEVENLABS_API_KEY` and `INWORLD_API_KEY` empty: Utsavents uses ElevenLabs first, then
Inworld, then VoiceStudio. Restart Utsavents.

## 4. Choose the voice and test

1. In the Utsavents admin portal: **Train Pari → Pari's voice**, type `Pari` as the voice
   profile, **Save voice**. The badge shows **VoiceStudio connected**.
2. On the website, open Pari, ask `ಹಾಲ್ ಬುಕ್ ಮಾಡೋದು ಹೇಗೆ?` and tap **Listen**.

If VoiceStudio is down, Pari falls back to the device's own voice; check `docker compose logs`.

## Notes

- Keep port 3900 private and the API key set. Do not put the key in this repository.
- VoiceStudio is AGPL-3.0 (see `../LICENSE`). Using it unchanged as a separate service is the
  intended setup; if you modify VoiceStudio's own code, check the licence terms first.
