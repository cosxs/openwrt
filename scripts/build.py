"""Build a pinned firmware image or resolve its package manifest."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys

import versions
from image import checksums


def github_output(key, value):
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
            print(f"{key}={value}", file=stream)


def run_logged(command, path):
    with path.open("wb") as log, subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as process:
        for chunk in iter(lambda: process.stdout.read1(65536), b""):
            log.write(chunk)
            log.flush()
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        if process.wait():
            raise subprocess.CalledProcessError(process.returncode, command)


def build(manifest_only):
    pins = versions.read()
    inputs = {"image.py": "scripts/image.py", "files": "files",
              "packages.txt": "profiles/packages.txt"}
    args = ["--platform", "linux/amd64", "--env-file", "profiles/build.env"]
    for name, path in inputs.items():
        args.extend(["-v", f"{Path(path).resolve()}:/input/{name}:ro"])
    args.extend([pins["IMAGEBUILDER_IMAGE"], "python3", "/input/image.py"])
    if manifest_only:
        subprocess.run(["docker", "run", "--rm", *args, "manifest"], check=True)
        return

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path("artifacts") / pins["OPENWRT_VERSION"] / timestamp
    out.mkdir(parents=True)
    shutil.copytree("profiles", out / "profiles")
    print(f"Output directory: {out}", flush=True)
    github_output("dir", out)

    # Copy out after the build so the container user never needs host write access.
    cid = subprocess.check_output(["docker", "create", *args, "build"], text=True).strip()
    try:
        run_logged(["docker", "start", "-a", cid], out / "build.log")
        subprocess.run(["docker", "cp", f"{cid}:/builder/output/.", out], check=True)
    finally:
        subprocess.run(["docker", "rm", "-fv", cid], check=True, stdout=subprocess.DEVNULL)
    if checksums(out) != (out / "sha256sums").read_text():
        raise ValueError("构建产物 SHA256 校验失败")
    print(f"Verified: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-only", action="store_true", help="仅输出软件包清单")
    os.chdir(Path(__file__).resolve().parents[1])
    build(parser.parse_args().manifest_only)
