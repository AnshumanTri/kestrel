"""CLIP (open_clip ViT-B-32, LAION-2B weights, MIT licence): image embeddings for entity re-ID and
image-text similarity for caption checking (drop captions that do not match their frame)."""
import cv2
import numpy as np
import open_clip
import torch
from PIL import Image


class Clipper:
    def __init__(self, arch="ViT-B-32", pretrained="laion2b_s34b_b79k"):
        self.model, _, self.pre = open_clip.create_model_and_transforms(arch, pretrained=pretrained)
        self.model.eval(); self.tok = open_clip.get_tokenizer(arch)

    @torch.inference_mode()
    def embed_image(self, bgr):
        x = self.pre(Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))).unsqueeze(0)
        e = self.model.encode_image(x)[0]
        return (e / e.norm()).numpy().astype(np.float32)

    @torch.inference_mode()
    def embed_text(self, texts):
        e = self.model.encode_text(self.tok(texts))
        return (e / e.norm(dim=-1, keepdim=True)).numpy().astype(np.float32)

    def caption_score(self, bgr, caption, distractors):
        """Rank of the caption among distractor captions for this image (LAVAD-style check).
        Returns (similarity, margin over best distractor)."""
        img = self.embed_image(bgr)
        txt = self.embed_text([caption] + list(distractors))
        sims = txt @ img
        return float(sims[0]), float(sims[0] - sims[1:].max()) if len(distractors) else 0.0
