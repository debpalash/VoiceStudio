# Caramel-2

In the Model Catalogue, download **Caramel-2** (about 2.4 GB) and choose **Use**.
Pick `caramel-2-female` (default) or `caramel-2-male` for English speech.
Both presets work offline and produce 48 kHz mono audio. Voice cloning and
voice design are unavailable.

Use short sentences and spell out numbers. For example, try
`Wait a second. <p:500> I think I found it!` The pause length is approximate.
A different seed gives you another take.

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
