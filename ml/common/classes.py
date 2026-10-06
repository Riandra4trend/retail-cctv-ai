"""Canonical detector classes. The order defines class ids in exported models; the edge agent
reads ``<model>.classes.json`` written by ``ml/detector/export_onnx.py`` with this list."""

from __future__ import annotations

CANONICAL_CLASSES: list[str] = [
    "person",
    "phone",
    "cup",
    "glass",
    "plate",
    "food",
    "tray",
    "bag",
    "laptop",
    "packaging",
    "tablet",
]

# Label names people actually type in CVAT (and COCO names) mapped to canonical classes.
ALIASES: dict[str, str] = {
    "person": "person",
    "people": "person",
    "orang": "person",
    "employee": "person",
    "customer": "person",
    "phone": "phone",
    "cell phone": "phone",
    "cellphone": "phone",
    "mobile phone": "phone",
    "smartphone": "phone",
    "hp": "phone",
    "ponsel": "phone",
    "cup": "cup",
    "mug": "cup",
    "paper cup": "cup",
    "gelas kertas": "cup",
    "glass": "glass",
    "wine glass": "glass",
    "gelas": "glass",
    "plate": "plate",
    "bowl": "plate",
    "piring": "plate",
    "food": "food",
    "sandwich": "food",
    "pizza": "food",
    "donut": "food",
    "cake": "food",
    "hot dog": "food",
    "banana": "food",
    "apple": "food",
    "orange": "food",
    "pastry": "food",
    "makanan": "food",
    "tray": "tray",
    "nampan": "tray",
    "bag": "bag",
    "handbag": "bag",
    "backpack": "bag",
    "suitcase": "bag",
    "tas": "bag",
    "laptop": "laptop",
    "packaging": "packaging",
    "store packaging": "packaging",
    "kemasan": "packaging",
    "tablet": "tablet",
    "pos tablet": "tablet",
    "order tablet": "tablet",
}


def canonical_name(label: str) -> str | None:
    """Map a free-form label to a canonical class, or ``None`` to drop it."""
    return ALIASES.get(label.strip().lower())
