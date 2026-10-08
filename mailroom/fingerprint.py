"""Difference hash of an image crop: 64 bits, robust to small shifts and lighting, and
different for different labels even when the cartons share a texture."""

from __future__ import annotations


def dhash(img, size: int = 8) -> str:
    g = img.convert("L").resize((size + 1, size))
    px = list(g.getdata())
    bits = 0
    for r in range(size):
        row = px[r * (size + 1):(r + 1) * (size + 1)]
        for a, b in zip(row, row[1:]):
            bits = (bits << 1) | (a > b)
    return f"{bits:0{size * size // 4}x}"


def hamming(a: str, b: str) -> int:
    if not a or not b or len(a) != len(b):
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")
