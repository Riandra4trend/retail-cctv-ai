"""Temporal activity classifier over a 3 s window of per-frame features (PRD model stack: "custom
temporal classifier (PyTorch) over 3 s of keypoints + object-proximity features").

Architecture: per-frame feature normalization → 2 temporal conv blocks (local motion patterns
such as hand-to-mouth) → bidirectional GRU (window context) → attention pooling → logits.
Small enough (~150 k parameters) to run for every tracked person at 1 Hz on the edge GPU or CPU.
"""

from __future__ import annotations

from typing import Any

try:
    import torch
    from torch import nn
except ImportError:  # pragma: no cover - torch is optional for the rest of the repo
    torch = None  # type: ignore[assignment]
    nn = None  # type: ignore[assignment]


def build_model(num_features: int, num_classes: int, hidden: int = 96, dropout: float = 0.2) -> Any:
    if torch is None:
        raise ImportError("PyTorch is required to build the activity model")

    class ActivityNet(nn.Module):  # type: ignore[misc, name-defined]
        def __init__(self) -> None:
            super().__init__()
            self.register_buffer("mean", torch.zeros(num_features))
            self.register_buffer("std", torch.ones(num_features))
            self.conv = nn.Sequential(
                nn.Conv1d(num_features, hidden, kernel_size=3, padding=1),
                nn.BatchNorm1d(hidden),
                nn.GELU(),
                nn.Dropout(dropout),
                nn.Conv1d(hidden, hidden, kernel_size=3, padding=2, dilation=2),
                nn.BatchNorm1d(hidden),
                nn.GELU(),
            )
            self.gru = nn.GRU(hidden, hidden // 2, batch_first=True, bidirectional=True)
            self.attn = nn.Linear(hidden, 1)
            self.head = nn.Sequential(nn.Dropout(dropout), nn.Linear(hidden, num_classes))

        def set_normalization(self, mean: Any, std: Any) -> None:
            self.mean.copy_(torch.as_tensor(mean, dtype=torch.float32))
            self.std.copy_(torch.clamp(torch.as_tensor(std, dtype=torch.float32), min=1e-6))

        def forward(self, x: Any) -> Any:  # x: (B, T, F)
            x = (x - self.mean) / self.std
            h = self.conv(x.transpose(1, 2)).transpose(1, 2)  # (B, T, H)
            h, _ = self.gru(h)
            w = torch.softmax(self.attn(h).squeeze(-1), dim=1)  # (B, T)
            pooled = (h * w.unsqueeze(-1)).sum(dim=1)
            return self.head(pooled)

    return ActivityNet()
