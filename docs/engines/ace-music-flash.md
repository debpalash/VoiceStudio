# ACE Music v1 Flash

[ACE Music](https://acemusic.ai) generates original songs or instrumental
tracks in the desktop app. It runs locally under VoiceStudio’s backend.
The tool has no voice cloning, audio upload or cover controls.

## First track

1. Choose **Make Music** from Home or the Music menu. Read **Model terms**, then choose **Install**.
   Review the licence dialog. If prompted, choose Install again after accepting.
2. Choose Jazz, Synthwave, Ambient or Soul to load a prompt, then edit it.
   Click the selected preset again to restore your previous custom prompt.
   The tempo is a suggestion to the model.
   For an instrumental, include “instrumental” and leave the lyrics blank.
   For vocals, describe the singer and add your own lines. Use the buttons to insert section tags such as
   `[Verse]` and `[Chorus]`. Both fields together allow 4,096 characters.
3. Set a target duration from 1 to 600 seconds. Open **Advanced** to reuse a seed or enable ABC.
   Leave the seed blank for a new variation. The ABC option asks
   the model to plan a score internally before rendering.
4. Choose **Generate**. Play or save the finished stereo 48 kHz WAV.
   Actual duration can vary. The take is also saved in local history.

## Music gallery

Open **Music → Gallery** to play, star or save songs created on this backend.
An empty gallery links to **Make Music**. The player keeps the original prompt when you switch pages.
The list includes older tracks still in local history. Star tracks to protect them
from automatic history pruning. Clearing history also clears the gallery.

## Switching tabs

You can leave Music while a track renders. Open **Notifications** to check
the install or active generation, cancel a render or return to **Make Music**. Return to see your draft, settings and finished audio, or
choose **Cancel** to stop the render. Sound Effects, A/B Voice Comparison
and Convert also keep running across tab changes. Keep the app open until
the job finishes. Drafts and running jobs live in the current window.

## Runtime

The optional installer uses Python 3.12 in a separate environment. Apple
Silicon uses the 4-bit MLX language model and MLX audio workers (about
7.8 GB of weights). Intel Macs lack a compatible PyTorch build.
Other supported hosts use the BF16 Transformers model and PyTorch
(about 10.6 GB of weights). Allow extra space for dependencies
and temporary files. CPU generation can take a long time.

The size beside the model name covers weights only. A fresh installation
checks for 18 GiB free on Apple Silicon or 26 GiB elsewhere, including
5 GiB of headroom. If space runs short, the warning shows the additional
space needed. Choose **Open Storage**, free space on the drive holding
VoiceStudio’s data, then return to ACE Music and choose **Retry**.

VoiceStudio starts the language model and audio stages in sequence.
It skips the optional speculative drafter. Generation runs offline.
No separate ACE server, account or API key is required.

The desktop backend exposes `GET /api/music/status` and
`POST /api/music/generate`. The latter accepts `prompt`, optional `lyrics`,
`seed`, `duration` and `score`. It returns a local audio URL, ID, seed and duration.

## Terms and upstream

Review the [Community License and acceptable use policy](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/24af681c6be59f85cca8213a898de2e0b854ea04/LICENSE)
before use, including restrictions on training, hosting and commercial use.
The [upstream software](https://github.com/ACE-Music/ACE-Music-V1-Flash/tree/929bfb7546387d5b4a5ef3135612af0c768a3977)
has a separate Apache 2.0 licence. VoiceStudio does not bundle the model weights.
