"""Save and load projects as JSON (*.osg.json)."""

import json
from pathlib import Path

from .model import Model

FILE_FILTER = "OpenSees GUI project (*.osg.json);;JSON (*.json)"


def save_model(model: Model, path) -> None:
    Path(path).write_text(json.dumps(model.to_dict(), indent=2), encoding="utf-8")


def load_model(path) -> Model:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != "opensees-gui":
        raise ValueError(f"{path} is not an OpenSees GUI project file.")
    return Model.from_dict(data)
