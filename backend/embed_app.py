"""bge-m3 embedder on Modal (L40S), used by the xlang gateway (cloud) and by local development.

  modal deploy embed_app.py
  XL_EMBED_WARM=1 modal deploy embed_app.py     # keep one container warm (demo window, ~$1.95/h)
"""
import os, time

import modal

app = modal.App("xlang-embed")
hf_cache = modal.Volume.from_name("night-hf-cache", create_if_missing=True)  # bge-m3 weights already cached here
image = (modal.Image.debian_slim(python_version="3.12")
         .pip_install("torch", "sentence-transformers", "numpy")
         .env({"HF_HOME": "/hf"}))


@app.cls(image=image, gpu="L40S", volumes={"/hf": hf_cache}, timeout=600, scaledown_window=600,
         min_containers=int(os.environ.get("XL_EMBED_WARM", "0")), region="us-east")
@modal.concurrent(max_inputs=8)
class Embedder:
    @modal.enter()
    def load(self):
        import torch
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer("BAAI/bge-m3", device="cuda", model_kwargs={"torch_dtype": torch.float16})
        self.model.max_seq_length = 384
        self.model.encode(["warm up"], normalize_embeddings=True)

    @modal.method()
    def encode(self, texts: list) -> dict:
        import numpy as np

        t = time.time()
        E = self.model.encode(texts, normalize_embeddings=True, batch_size=64, convert_to_numpy=True).astype(np.float32)
        return {"E": E.tobytes(), "n": len(texts), "secs": time.time() - t}
