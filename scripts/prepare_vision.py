"""Download the baseline model once. Runtime inference only reads local weights."""
from pathlib import Path


def main():
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit("Install requirements-vision.txt before preparing weights.") from exc
    directory = Path(__file__).resolve().parents[1] / "data" / "models"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "yolo11n.pt"
    model = YOLO(str(path), task="detect")
    print(f"Ready: {path} ({len(model.names)} generic classes)")
    print("Industrial defects require a dedicated dataset and trained weights.")


if __name__ == "__main__":
    main()
