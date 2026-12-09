"""Compare frozen app bytecode with the delivered Python source, including nested code."""
import hashlib
import json
from pathlib import Path
import sys
from types import CodeType

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from muitheu import APP_NAME, __version__


def normalized(code):
    return code.replace(co_filename="", co_consts=tuple(
        normalized(value) if isinstance(value, CodeType) else value
        for value in code.co_consts))


def main():
    binary = ROOT/"dist"/APP_NAME/(APP_NAME+".exe")
    archive = CArchiveReader(str(binary)).open_embedded_archive("PYZ.pyz")
    result = {"version": __version__, "exe_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(), "modules": {}}
    for path in sorted((ROOT/"muitheu").glob("*.py")):
        name = "muitheu" if path.stem=="__init__" else "muitheu."+path.stem
        embedded = archive.extract(name)
        current = compile(path.read_bytes(), str(path), "exec", optimize=0)
        # Code equality compares the line tables, constants and every nested function.
        assert normalized(embedded) == normalized(current), f"Frozen module differs from source: {path.name}"
        result["modules"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    destination=ROOT/f"docs/frozen-source-{__version__}.json"
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(result['modules'])} frozen modules match source; {destination.name}")


if __name__=="__main__": main()
