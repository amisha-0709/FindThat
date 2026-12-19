"""Tests run offline: no model downloads unless a test passes its own fake."""

import os

os.environ.setdefault("FINDTHAT_EMBEDDER", "hash")
os.environ.setdefault("FINDTHAT_IMAGE_MODEL", "0")
os.environ.setdefault("FINDTHAT_RERANK", "0")
