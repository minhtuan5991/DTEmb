"""Create a CRC-checked portable ZIP and a SHA-256 receipt for the built app."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from muitheu import APP_NAME, __version__


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    folder = ROOT/"dist"/APP_NAME
    manifest={'version':__version__,'files':{p.relative_to(folder).as_posix():digest(p)
              for p in sorted(folder.rglob('*')) if p.is_file() and p.name!='installed-files.json'}}
    (folder/'installed-files.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    critical = (APP_NAME+".exe", "_internal/muitheu/vendor/zigzag/zigzag-cli.exe",
                "licenses/ZigZag/LICENSE", "README.md", "source/muitheu/segmentation.py",
                "source/muitheu/coverage.py", "source/tests/test_color_quality.py",
                "docs/UPDATES.md", "source/muitheu/stitches.py",
                "source/muitheu/project.py", "source/muitheu/models.py", "source/muitheu/preview.py")
    critical += ("_internal/muitheu/vendor/inkstitch/runtime/bin/inkstitch.exe",
                 "_internal/muitheu/vendor/inkstitch/ORIGIN.json", "licenses/InkStitch/LICENSE",
                 "source/third_party/InkStitch/inkstitch-3.3.0-source.zip",
                 "source/muitheu/vector_import.py", "source/muitheu/pdf_import.py", "source/muitheu/inkstitch_engine.py",
                 "examples/import/Mang_vector.svg", "examples/import/Mang_vector.pdf")
    critical += ("source/muitheu/editor.py","source/muitheu/edit_canvas.py","source/muitheu/object_engine.py",
                 "source/muitheu/object_ops.py","source/muitheu/object_ui.py","source/muitheu/preflight.py",
                 "source/tests/test_object_editing.py","source/tests/test_object_ui.py",
                 "examples/objects/Chinh_vung_va_Satin.muitheu")
    critical += ("source/muitheu/lettering.py", "source/muitheu/productivity.py", "source/muitheu/product_ui.py",
                 "source/muitheu/product_window.py", "source/muitheu/effects.py", "source/muitheu/effects_ui.py",
                 "source/tests/test_productivity.py", "source/tests/test_productivity_ui.py", "source/tests/test_effects.py",
                 "examples/productivity/Chu_theu_va_phoi_mau.muitheu", "examples/productivity/Chu_tieng_Viet.muitheu",
                 "examples/productivity/Phoi_hai_mau_thu_nghiem.muitheu", "examples/productivity/Danh_sach_ten.csv")
    critical += tuple("_internal/muitheu/vendor/inkstitch/runtime/fonts/src/"+font+"/LICENSE"
                      for font in ("glacial_tiny", "excalibur_KOR", "montecarlo", "neon_blinking"))
    for name in critical:
        assert (folder/name).is_file(), f"Portable file missing: {name}"
    assert digest(folder/"_internal/muitheu/vendor/zigzag/zigzag-cli.exe") == "ea61958aadcb8e56ee75616ee5dd2570484e0a8010c030afd1683d41692140bb"
    assert digest(folder/"_internal/muitheu/vendor/inkstitch/runtime/bin/inkstitch.exe") == "81cfcaae81598171b3889c28dd51322e510cf87a6ff81906af36e2ce5c0b3a8f"
    critical += ("source/muitheu/selection.py", "source/muitheu/placement.py", "source/muitheu/plan_cache.py",
                 "source/tests/test_workspace_upgrade.py", "source/tests/test_plan_cache.py")
    critical += ('installed-files.json','source/muitheu/updater.py','source/muitheu/update_ui.py',
                 '_internal/muitheu/assets/apply-update.ps1','source/tools/bootstrap_vendor.py',
                 'source/.github/workflows/release.yml','source/tests/test_updater.py')
    for name in critical:assert (folder/name).is_file(),f'Portable file missing: {name}'
    target = ROOT/f"release/{APP_NAME}-{__version__}-Windows-x64.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".zip.partial")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            archive.write(path, APP_NAME+'/'+path.relative_to(folder).as_posix())
    with zipfile.ZipFile(temporary) as archive:
        assert archive.testzip() is None
        for name in critical:
            assert APP_NAME+'/'+name in archive.namelist()
    temporary.replace(target)
    receipt = {"version": __version__, "archive": target.name, "bytes": target.stat().st_size,
               "files": len(files), "zip_crc_ok": True,
               "sha256": digest(target), "critical_files": {name: digest(folder/name) for name in critical}}
    (target.parent/f"SHA256SUMS-{__version__}.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    (target.parent/'update.json').write_text(json.dumps({'version':__version__,
        'url':f'https://github.com/minhtuan5991/DTEmb/releases/download/v{__version__}/'+target.name,
        'sha256':receipt['sha256'],'size':receipt['bytes']},indent=2),encoding='utf-8')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
