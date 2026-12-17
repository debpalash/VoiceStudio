# Caramel-2

In **Settings → Models → TTS**, download **Caramel-2** (about 2.4 GB) and choose **Select**.
Open **Voice → Clone** to go straight to the script editor.
Pick `caramel-2-female` (default) or `caramel-2-male` for English speech.
Both presets work offline and produce 48 kHz mono audio. Voice cloning and
voice design are unavailable.

## Try the demo

Selecting Caramel-2 fills an empty script editor with a short sample.
Caramel-2 speaks English only and offers two voices and six tones.
Choose **Hear demo** to play the selected voice’s recording offline.
Use **Load sample** to replace an existing draft after confirmation.
Switching engines clears only the unedited example.

Both examples were rendered locally with Caramel-2 in VoiceStudio. The
recordings use separate takes for the two paragraphs. Choose **Synthesize
audio** to hear the script with your current tone, seed and speed.

## Direct the performance

In **Emotion**, choose Normal, Thinking, Happy, Excited, Serious or Shout
for the whole take. Try Thinking with `Well, um, <p:500> I... I think so.`
Then try Excited with `Wait, you got the tickets? That is amazing!`

Use **Insert** to add a short, medium or long pause hint (`<p:200>`,
`<p:500>`, `<p:900>`) or a hesitation. Timing varies. Write stutters as
spoken. Laughter and breaths can emerge from the wording. Caramel-2 has
no dedicated tags for them. Keep turns short and spell out numbers.

**Takes** controls how many candidates the model compares for each chunk.
Four is the default. One is faster and skips ranking. A blank **Seed**
varies each render. Enter a number to reuse a seed. **Advanced → CFG**
selects the guidance schedule. The quality panel defaults to 16 steps.
Try 10 for a faster draft. Higher step counts and more takes can push a
render past five minutes. VoiceStudio extends the time limit while the
engine keeps completing audio patches, up to the backend’s hard limit.
Cancelling a render stops synthesis at the next patch boundary.

## API

`POST /generate` accepts `engine=caramel-2`, `preset_voice`, `emotion`
(lowercase tone name), `seed`, `num_step` (2–64), `caramel_best_of` (1–4)
and `caramel_schedule` (`cosine125_180`, `cosine130_185`, `linear120_185`
or `flat125`). For live speech, use `/ws/tts` or request PCM with
`stream_format=audio` on `/v1/audio/speech`. Native streaming at normal
speed uses a single take with seven steps by default. Set `num_step` on
`/v1/audio/speech` to override it. VoiceStudio converts the 48 kHz
output to the streaming API's 24 kHz PCM.

## Hardware

On Apple Silicon, VoiceStudio automatically uses MLX on Metal when the
app selects the Mac GPU. If MLX is missing, it uses PyTorch MPS. Both paths
use the same download. Selecting CPU bypasses MLX. Windows and Linux use
PyTorch with CUDA, compatible ROCm builds or CPU. CPU generation can take longer.
If files are missing, repair the download in the Model Catalogue.
Speed changes use FFmpeg to preserve pitch.

[Caramel-2](https://huggingface.co/naklecha/caramel-2) was developed by
[Cloudy](https://cloudy.so) and distilled from VoxCPM2 by OpenBMB.
The inference code adapts the [original MLX implementation](https://github.com/naklecha/caramel-2/tree/f44268ee688ffb1d857c65905e0e35a5e5dd30f8)
and the [PyTorch port](https://github.com/sanjeevafk/caramel-2-torch/tree/22ec0c6609e78f2d3fd9ad9d6b336f2b4432227a).
See the [Apache licence](../../backend/services/caramel2/LICENSE) and
[NOTICE](../../backend/services/caramel2/NOTICE).
