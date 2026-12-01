import json
import threading
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime
import pyvips
from tokenizers import Tokenizer

CPU_PROVIDER = "CPUExecutionProvider"
RAW_PIXEL_INPUT = "tensor(uint8)"


class ModelUnavailable(RuntimeError):
    pass


def _session(path: Path, threads: int) -> onnxruntime.InferenceSession:
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    return onnxruntime.InferenceSession(str(path), sess_options=options, providers=[CPU_PROVIDER])


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm else vector


def to_pgvector(vector: np.ndarray) -> str:
    return "[" + ",".join(f"{value:.7g}" for value in vector.tolist()) + "]"


class ClipModel:
    def __init__(self, model_dir: Path, threads: int) -> None:
        self.model_dir = model_dir
        self.threads = threads
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return (self.model_dir / "visual" / "model.onnx").is_file() and (self.model_dir / "textual" / "model.onnx").is_file()

    def _require(self) -> None:
        if not self.available:
            raise ModelUnavailable(f"CLIP model files not found in {self.model_dir}")

    @cached_property
    def config(self) -> dict[str, Any]:
        return json.loads((self.model_dir / "config.json").read_text())

    @property
    def dimensions(self) -> int:
        return int(self.config["embed_dim"])

    @cached_property
    def _preprocess(self) -> dict[str, Any]:
        return json.loads((self.model_dir / "visual" / "preprocess_cfg.json").read_text())

    @cached_property
    def _visual(self) -> onnxruntime.InferenceSession:
        self._require()
        return _session(self.model_dir / "visual" / "model.onnx", self.threads)

    @cached_property
    def _textual(self) -> onnxruntime.InferenceSession:
        self._require()
        return _session(self.model_dir / "textual" / "model.onnx", self.threads)

    @cached_property
    def _tokenizer(self) -> Tokenizer:
        textual_dir = self.model_dir / "textual"
        pad_token = json.loads((textual_dir / "tokenizer_config.json").read_text())["pad_token"]
        context_length = int(self.config.get("text_cfg", {}).get("context_length", 77))
        tokenizer = Tokenizer.from_file(str(textual_dir / "tokenizer.json"))
        pad_id = tokenizer.token_to_id(pad_token)
        if pad_id is None:
            raise ModelUnavailable(f"pad token {pad_token!r} missing from tokenizer")
        tokenizer.enable_padding(length=context_length, pad_token=pad_token, pad_id=pad_id)
        tokenizer.enable_truncation(max_length=context_length)
        return tokenizer

    def _pixels(self, image_path: Path) -> np.ndarray:
        size = self._preprocess["size"]
        side = size[0] if isinstance(size, list) else int(size)
        image = pyvips.Image.thumbnail(str(image_path), side, height=side, crop="centre")
        if image.hasalpha():
            image = image.flatten(background=[0, 0, 0])
        if image.interpretation not in ("srgb", "rgb"):
            image = image.colourspace("srgb")
        if image.bands == 1:
            image = image.bandjoin([image, image])
        image = image.cast("uchar")
        return np.ndarray(buffer=image.write_to_memory(), dtype=np.uint8, shape=(image.height, image.width, 3))

    def encode_image(self, image_path: Path) -> np.ndarray:
        rgb = self._pixels(image_path)
        session = self._visual
        graph_input = session.get_inputs()[0]
        if graph_input.type == RAW_PIXEL_INPUT:
            feed = rgb[None]
        else:
            mean = np.array(self._preprocess["mean"], dtype=np.float32)
            std = np.array(self._preprocess["std"], dtype=np.float32)
            feed = ((rgb.astype(np.float32) / 255.0 - mean) / std).transpose(2, 0, 1)[None]
        with self._lock:
            output = session.run(None, {graph_input.name: feed})[0][0]
        return _unit(output.astype(np.float32))

    def encode_text(self, text: str) -> np.ndarray:
        cleaned = " ".join(text.split())
        tokens = np.array([self._tokenizer.encode(cleaned).ids], dtype=np.int32)
        session = self._textual
        feeds = {graph_input.name: tokens for graph_input in session.get_inputs()}
        with self._lock:
            output = session.run(None, feeds)[0][0]
        return _unit(output.astype(np.float32))
