import argparse
from pathlib import Path

from huggingface_hub import snapshot_download

DEFAULT_MODEL = "ViT-B-32__openai"
ORGANIZATION = "pix-app"
IGNORED = ["*.armnn", "*.rknn", ".gitattributes", "README*"]


def main() -> None:
    parser = argparse.ArgumentParser(description="One-time download of the CLIP model used for smart search.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--revision", default="main")
    parser.add_argument("--models-dir", type=Path, default=Path(__file__).resolve().parent.parent / "models")
    args = parser.parse_args()

    destination = args.models_dir / args.model
    snapshot_download(
        f"{ORGANIZATION}/{args.model}",
        revision=args.revision,
        local_dir=destination,
        ignore_patterns=IGNORED,
    )
    for required in ("config.json", "visual/model.onnx", "visual/preprocess_cfg.json", "textual/model.onnx", "textual/tokenizer.json"):
        if not (destination / required).is_file():
            raise SystemExit(f"download incomplete: {required} missing")
    print(f"model ready in {destination}")


if __name__ == "__main__":
    main()
