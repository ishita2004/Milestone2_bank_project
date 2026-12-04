"""Copy services/_shared/common.py into every service so each service stays a self-contained codebase.
Run after editing the shared file:  python scripts/sync_common.py"""
import pathlib, shutil
root = pathlib.Path(__file__).resolve().parent.parent
src = root / "services" / "_shared" / "common.py"
for svc in sorted((root / "services").iterdir()):
    if svc.is_dir() and not svc.name.startswith("_"):
        shutil.copyfile(src, svc / "common.py"); print("synced", svc.name)
