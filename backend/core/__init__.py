"""Backend core package.

Importing it turns off ONNX Runtime's usage reporting. The official macOS and
Linux builds send a permanent device ID, hardware details and model file names to
Microsoft by default, and the library reads this variable once, when it loads.
Every backend process imports ``core`` first, and engine processes inherit its
environment. The uploader could also abort the process at exit.
"""
import os

os.environ["ORT_DISABLE_TELEMETRY"] = "1"
