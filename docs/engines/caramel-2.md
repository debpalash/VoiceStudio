# Caramel-2

In the Model Catalogue, download **Caramel-2** (about 2.4 GB) and choose **Use**.
Pick `caramel-2-female` (default) or `caramel-2-male` for English speech.
Both presets work offline and produce 48 kHz mono audio. Voice cloning and
voice design are unavailable.

Use short sentences and spell out numbers. For example, try
`Wait a second. <p:500> I think I found it!` The pause length is approximate.
A different seed gives you another take.

VoiceStudio uses PyTorch on Windows, Linux and macOS. It selects CUDA
(including compatible ROCm builds), Apple MPS or CPU using the app's device
settings. CPU generation can take longer. If files are missing, repair
the download in the Model Catalogue.

[Caramel-2](https://huggingface.co/naklecha/caramel-2) was developed by
[Cloudy](https://cloudy.so) and distilled from VoxCPM2 by OpenBMB.
The inference code adapts the [PyTorch port](https://github.com/sanjeevafk/caramel-2-torch/tree/22ec0c6609e78f2d3fd9ad9d6b336f2b4432227a).
See the [Apache licence](../../backend/services/caramel2/LICENSE) and
[NOTICE](../../backend/services/caramel2/NOTICE).
