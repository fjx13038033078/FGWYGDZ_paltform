"""Atomically publish review results, including when Windows briefly locks a file."""
import json
import tempfile
import time
from pathlib import Path


def write_json(path, value, *, indent=None):
    path = Path(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix=path.stem+'.', suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=indent)
        for attempt in range(16):
            try:
                temp.replace(path)
                temp = None
                return
            except PermissionError:
                if attempt == 15:
                    raise
                time.sleep(.1 + attempt * .02)
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
