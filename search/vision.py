"""Local image understanding for screenshots and photos (CLIP, on this computer).

Screenshots are read with OCR, which finds nothing in a photo of a coffee
cup. CLIP puts images and text in one vector space, so

* each image gets a vector, and a search for "the image with coffee on it"
  compares the query's text vector with it (the image retriever);
* each image gets a few labels ("coffee", "cup") from a fixed vocabulary,
  stored as tags, so keyword search, entity links and the "why" line work.

Nothing leaves the computer. The model (CLIP ViT-B/32 as ONNX, about 350 MB)
downloads on first use. `FINDTHAT_IMAGE_MODEL=0` turns this off; without
fastembed installed it is off too, and screenshots keep OCR and colours only.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

IMAGE_MODEL = "Qdrant/clip-ViT-B-32-vision"
TEXT_MODEL = "Qdrant/clip-ViT-B-32-text"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
MAX_LABELS = 3
LABEL_MIN_SHARE = 0.12   # a label needs this share of the softmax over the vocabulary
LOGIT_SCALE = 100.0      # CLIP's own temperature

# Everyday things people photograph or screenshot. Short, so they make good tags.
VOCABULARY = """
coffee, tea, cup, mug, latte, cappuccino, espresso, coffee beans, cafe, breakfast, cake, dessert,
pizza, burger, sandwich, salad, pasta, noodles, sushi, rice, curry, biryani, dosa, bread, fruit,
vegetables, ice cream, chocolate, juice, wine, beer, cocktail, water bottle, restaurant, menu,
kitchen, cooking, recipe, food, drink, cat, dog, bird, horse, cow, fish, flowers, plant, tree,
garden, forest, mountain, beach, sea, lake, river, waterfall, desert, snow, sky, sunset, sunrise,
clouds, rain, night sky, city, street, building, skyscraper, bridge, temple, church, mosque, monument,
road, traffic, car, bike, motorcycle, bus, train, airplane, airport, boat, ship, map, ticket,
boarding pass, passport, hotel room, bedroom, living room, office, desk, laptop, computer, phone,
tablet, keyboard, monitor, headphones, camera, watch, television, game controller, book, notebook,
newspaper, magazine, document, receipt, invoice, bill, letter, form, certificate, id card, credit card,
money, cash, coins, chart, graph, diagram, table, spreadsheet, slide, presentation, whiteboard,
handwriting, sticky note, calendar, clock, code, terminal, website, app screen, chat, message,
email, social media post, meme, logo, poster, advertisement, sign, label, qr code, barcode,
person, selfie, group photo, family, baby, child, wedding, party, birthday, concert, festival,
sports, football, cricket, basketball, gym, running, yoga, cycling, swimming, hiking, camping,
shoes, clothes, dress, shirt, jacket, bag, glasses, jewellery, makeup, furniture, chair, sofa,
bed, lamp, window, door, house, apartment, shop, shopping, groceries, market, painting, drawing,
art, sculpture, museum, music, guitar, piano, microphone, video call, screenshot, x-ray, medicine,
hospital, school, classroom, university, library, stadium, park, playground, zoo, aquarium
"""
LABELS = [w.strip() for w in VOCABULARY.replace("\n", " ").split(",") if w.strip()]


class ImageModel:
    """CLIP image and text encoders plus zero-shot labels; thread-safe."""

    name = "clip-ViT-B-32"

    def __init__(self) -> None:
        from fastembed import ImageEmbedding, TextEmbedding

        self._image = ImageEmbedding(IMAGE_MODEL)
        self._text = TextEmbedding(TEXT_MODEL)
        self._lock = threading.Lock()
        self._label_vecs = self.encode_text([f"a photo of {label}" for label in LABELS])

    @staticmethod
    def _unit(vectors) -> np.ndarray:
        arr = np.asarray(list(vectors), dtype=np.float32)
        return arr / np.maximum(np.linalg.norm(arr, axis=1, keepdims=True), 1e-9)

    def encode_images(self, paths: list[str]) -> np.ndarray:
        with self._lock:
            return self._unit(self._image.embed([str(p) for p in paths]))

    def encode_text(self, texts: list[str]) -> np.ndarray:
        with self._lock:
            return self._unit(self._text.embed(texts))

    def labels(self, vector: np.ndarray) -> list[str]:
        logits = LOGIT_SCALE * (self._label_vecs @ vector)
        probs = np.exp(logits - logits.max())
        probs /= probs.sum()
        best = np.argsort(-probs)[:MAX_LABELS]
        return [LABELS[i] for i in best if probs[i] >= LABEL_MIN_SHARE]


def is_image(path: str) -> bool:
    return bool(path) and Path(path).suffix.lower() in IMAGE_SUFFIXES and Path(path).is_file()


@lru_cache(maxsize=1)
def get_image_model() -> ImageModel | None:
    """The shared model, or None when turned off or not installed."""
    if os.environ.get("FINDTHAT_IMAGE_MODEL", "1") == "0":
        return None
    if importlib.util.find_spec("fastembed") is None:
        return None
    try:
        return ImageModel()
    except Exception as exc:  # no network on first use, damaged download...
        log.warning("Image model unavailable, screenshots use OCR only (%s)", exc)
        return None
