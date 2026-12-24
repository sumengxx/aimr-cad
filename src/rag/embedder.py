# -*- coding: utf-8 -*-
"""BGE-small-zh-v1.5（ONNX）中文向量化，离线运行。

模型来源：ModelScope 的 ``Xenova/bge-small-zh-v1.5``（MIT），只取
``model_quantized.onnx`` + ``tokenizer.json`` 放在 ``models/bge-small-zh-v1.5/``。
用 CLS 池化（BGE 系列约定），再 L2 归一化，余弦相似度 = 点积。

查询侧按 BGE 的 s2p 建议加指令前缀；文档侧不加。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

PROJECT = Path(__file__).resolve().parents[2]
MODEL_DIR = PROJECT / "models" / "bge-small-zh-v1.5"
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


class BGEEmbedder:
    def __init__(self, model_dir: Path | str = MODEL_DIR, threads: int = 4):
        import onnxruntime as ort

        model_dir = Path(model_dir)
        model_path = model_dir / "model_quantized.onnx"
        tok_path = model_dir / "tokenizer.json"
        if not model_path.exists() or not tok_path.exists():
            raise FileNotFoundError(
                f"缺少向量模型：{model_dir}\n"
                "重新获取：python -m src.rag.embedder --download")
        from tokenizers import Tokenizer

        self.tok = Tokenizer.from_file(str(tok_path))
        self.tok.enable_truncation(max_length=512)
        self.tok.enable_padding(pad_id=0, pad_token="[PAD]")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(str(model_path), sess_options=opts,
                                         providers=["CPUExecutionProvider"])
        self.dim = 512

    def encode(self, texts: list[str], batch_size: int = 16, is_query: bool = False) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        payload = [QUERY_INSTRUCTION + t for t in texts] if is_query else list(texts)
        out = []
        for i in range(0, len(payload), batch_size):
            batch = payload[i:i + batch_size]
            enc = self.tok.encode_batch(batch)
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask,
                    "token_type_ids": np.zeros_like(ids)}
            hidden = self.sess.run(["last_hidden_state"], feed)[0]
            cls = hidden[:, 0, :]  # BGE: CLS 池化
            norm = np.linalg.norm(cls, axis=1, keepdims=True)
            out.append(cls / np.clip(norm, 1e-12, None))
        return np.vstack(out).astype(np.float32)

    def encode_one(self, text: str, is_query: bool = False) -> list[float]:
        return self.encode([text], is_query=is_query)[0].tolist()


def download() -> None:
    """从 ModelScope 拉取模型文件（国内可达）。"""
    import urllib.request

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    base = "https://www.modelscope.cn/api/v1/models/Xenova/bge-small-zh-v1.5/repo?Revision=master&FilePath="
    for name in ("onnx/model_quantized.onnx", "tokenizer.json", "config.json"):
        dest = MODEL_DIR / Path(name).name
        if dest.exists() and dest.stat().st_size > 1000:
            continue
        print(f"下载 {name} ...")
        urllib.request.urlretrieve(base + name, dest)
        print(f"  -> {dest} ({dest.stat().st_size} B)")


if __name__ == "__main__":
    import sys
    if "--download" in sys.argv:
        download()
    else:
        e = BGEEmbedder()
        v = e.encode(["M6 螺栓的通孔直径是多少", "R5 圆角是否符合推荐值"], is_query=True)
        print("shape", v.shape, "norm", np.linalg.norm(v, axis=1))
