"""One-off licence audit for T0.3. Reads installed package metadata only."""
import importlib.metadata as md

PACKAGES = [
    "openwakeword", "faster-whisper", "easyocr", "playwright",
    "onnxruntime", "pydantic", "fastapi", "pywebview", "edge-tts",
    "mss", "sounddevice", "nvidia-riva-client", "python-telegram-bot",
    "send2trash", "keyring", "rapidfuzz",
]

for name in PACKAGES:
    try:
        meta = md.metadata(name)
    except md.PackageNotFoundError:
        print(f"{name:22} | NOT INSTALLED")
        continue
    licence = (meta.get("License") or "").strip()
    classifiers = [c for c in (meta.get_all("Classifier") or []) if c.startswith("License")]
    shown = licence[:45] if licence else (classifiers[0] if classifiers else "(none declared)")
    print(f"{name:22} | {meta.get('Version', '?'):12} | {shown}")
