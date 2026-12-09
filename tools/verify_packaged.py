"""Exercise the built Windows runtime with Python removed from its PATH."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from muitheu import APP_NAME, __version__


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=ROOT/"dist"/APP_NAME/(APP_NAME+".exe"))
    parser.add_argument("--output", type=Path, default=ROOT/".runtime"/f"packaged-{__version__}")
    parser.add_argument("--photo", type=Path, help="Optional local texture regression image; never uploaded")
    args = parser.parse_args()
    target, binary = args.output.resolve(), args.exe.resolve()
    target.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['DTEMB_NO_UPDATE']='1'
    env["PATH"] = r"C:\Windows\System32;C:\Windows;C:\Windows\System32\Wbem"
    env["MUITHEU_LOG_DIR"] = str(target/"logs")
    env.pop("QT_QPA_PLATFORM", None)
    summary = {"version": __version__, "isolated_path": env["PATH"], "checks": {}}
    productivity = {'lettering':{'stitches':2444},'vietnamese':{'stitches':4370},'blend':{'stitches':7310}}
    for label, source, count in (
        ("fresh", ROOT/"examples/Huy_hieu_Saigon.png", None),
        ("legacy", ROOT/"examples/legacy/Huy_hieu_Saigon_0.1.2.muitheu", 12364),
        ("advanced", ROOT/"examples/advanced/Huy_hieu_Saigon_nang_cao.muitheu", 16680),
        ("vector-inkstitch", ROOT/"examples/inkstitch/Mang_vector.muitheu",
         3997),
        ("object-editing", ROOT/"examples/objects/Chinh_vung_va_Satin.muitheu",
         9772),
        ("lettering", ROOT/"examples/productivity/Chu_theu_va_phoi_mau.muitheu", productivity["lettering"]["stitches"]),
        ("vietnamese", ROOT/"examples/productivity/Chu_tieng_Viet.muitheu", productivity["vietnamese"]["stitches"]),
        ("blend", ROOT/"examples/productivity/Phoi_hai_mau_thu_nghiem.muitheu", productivity["blend"]["stitches"]),
    ):
        started = time.monotonic()
        out = target/label
        result = subprocess.run([str(binary), str(source), "--smoke-test", str(out)], env=env, cwd=target,
                                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=280)
        assert result.returncode == 0, (label, result.returncode, result.stderr)
        report = json.loads((out/"smoke.json").read_text(encoding="utf-8"))
        assert report["frozen"] and report["ready"] and report["version"] == __version__
        assert report["stitches"] > 0 and report["playback_matches_commands"], report
        if count is not None: assert report["stitches"] == count, report
        if label in {"fresh","vector-inkstitch"}: assert report["engine"]["id"] == "inkstitch"
        if label=="object-editing":
            assert report["engine"]["object_properties"] and report["engine"]["underlay_separated"]
        readback=json.loads(next(Path(p) for p in report['files'] if p.endswith('_report.json')).read_text(encoding="utf-8"))
        assert len({Path(p).parent for p in report['files']})==1 and Path(report['files'][0]).parent.parent==out
        assert len(readback["readback"])==5 and all(r["coordinates_match"] for r in readback["readback"].values())
        if label=="object-editing":
            assert readback["geometry_edited"] and readback["regions"][3]["satin_rails"]
            assert readback["regions"][0]["entry_px"]==[30,30]
        if label in {"lettering", "vietnamese"}:
            assert report["productivity"]["lettering_groups"] == (3 if label=="lettering" else 1)
            assert report["productivity"]["colorways"] == (2 if label=="lettering" else 0)
            assert report["productivity"]["batch_jobs_checked"] == 2
            batches=list((out/"batch").rglob("*_report.json"))
            assert len(batches)==2
            for batch in batches:
                checked=json.loads(batch.read_text(encoding="utf-8"))["readback"]
                assert len(checked)==2 and all(r["coordinates_match"] for r in checked.values())
        if label=="blend": assert report["productivity"]["blend_groups"] == 1
        summary["checks"][label] = {key: report[key] for key in ("frozen", "ready", "stitches", "playback_matches_commands")}
        summary["checks"][label]["engine"] = report["engine"]["id"]
        summary["checks"][label]["readback"] = readback["readback"]
        summary["checks"][label]["productivity"] = report["productivity"]
        print(label, "ok", report["stitches"], round(time.monotonic()-started, 2), flush=True)
    for suffix in ("svg","pdf"):
        out=target/("vector-cli-"+suffix)
        result=subprocess.run([str(binary),str(ROOT/f"examples/import/Mang_vector.{suffix}"),"--cli",
                               "--engine","inkstitch","--output",str(out),"--format","dst","pes","exp","jef","vp3",
                               "--overwrite"],env=env,cwd=target,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=280)
        assert result.returncode==0,(suffix,result.returncode,result.stderr)
        report=json.loads(next(out.rglob("*_report.json")).read_text(encoding="utf-8"))
        assert report["settings"]["width_mm"]==60 and report["vector_preparation"]["direct_geometry"]
        assert len(report["layers"])==3 and report["engine_info"]["id"]=="inkstitch"
        assert len(report["readback"])==5 and all(r["coordinates_match"] for r in report["readback"].values())
        if suffix=="svg": assert set(report["engine_info"]["region_angles"].values())=={0,60,15,-30}
        summary["checks"]["vector_cli_"+suffix]={"stitches":report["stitches"],"colors":len(report["layers"]),
                                                    "readback":report["readback"]}
        print("vector-cli-"+suffix,"ok",report["stitches"],flush=True)
    if args.photo:
        out = target/"fresh-photo-cli"
        result = subprocess.run([str(binary), str(args.photo.resolve()), "--cli", "--colors", "8", "--width", "72",
                                 "--engine", "native", "--connectors", "legacy",
                                 "--hoop", "200", "--output", str(out), "--format", "dst", "pes", "exp", "jef", "vp3",
                                 "--overwrite"], env=env, cwd=target, capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=100)
        assert result.returncode == 0, (result.returncode, result.stderr)
        reports = list(out.rglob("*_report.json"))
        assert len(reports) == 1
        report = json.loads(reports[0].read_text(encoding="utf-8"))
        assert report["version"] == __version__ and report["routing_version"] == 2
        assert report["stitches"] == 15295 and report["jumps"] == 1797
        assert len(report["readback"]) == 5 and all(r["coordinates_match"] for r in report["readback"].values())
        summary["checks"]["fresh_photo_cli"] = {"stitches": report["stitches"], "colors": len(report["layers"]),
                                                   "jumps": report["jumps"], "readback": report["readback"]}
        print("fresh-photo-cli ok; five formats", flush=True)
    (target/"verification.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("All packaged checks passed", flush=True)


if __name__ == "__main__":
    main()
