"""GitHub Actions steps that need runner or repository state."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from build import github_output, run_logged
import versions


def check():
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], check=True)
    before = versions.PINS.read_bytes()
    run_logged([sys.executable, "scripts/versions.py", "update"], Path("versions.log"))
    github_output("changed", "true" if before != versions.PINS.read_bytes() else "false")


def prepare():
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        sys.exit("环境准备仅适用于 GitHub 托管运行器")
    if shutil.disk_usage(".").free < 12 * 1024**3:
        for directory in ("/usr/share/dotnet", "/usr/local/lib/android", "/opt/ghc"):
            if Path(directory).is_dir():
                subprocess.run(["sudo", "rm", "-r", directory], check=True)
    subprocess.run(["sudo", "apt-get", "update"], check=True)
    subprocess.run(["sudo", "apt-get", "install", "-y", "--no-install-recommends",
                    "qemu-system-x86", "ovmf", "sshpass", "wireguard-tools", "dnsmasq-base", "fdisk"],
                   check=True)


def head():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def verify():
    folder = Path(os.environ["DIR"])
    run_logged(["sudo", "unshare", "--net", "python3", "-u", "tests/verify.py", folder],
               folder / "test.log")
    if versions.PINS.read_bytes() != (folder / versions.PINS).read_bytes():
        sys.exit("验收版本和构建记录不一致")
    github_output("pins", json.dumps(versions.read(), separators=(",", ":")))
    github_output("sha", head())


def commit():
    ref = os.environ["GITHUB_REF"]
    if not ref.startswith("refs/heads/") or head() != os.environ["TESTED_SHA"]:
        sys.exit("检出的分支或提交与构建基准不匹配")
    if not os.access("scripts/pre-push", os.X_OK):
        sys.exit("缺少远程分支校验钩子")
    versions.write(versions.validate(json.loads(os.environ["TESTED_PINS"]), versions.read()))
    subprocess.run(["git", "-c", "user.name=github-actions[bot]", "-c",
                    "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                    "commit", "-m", "Update tested firmware versions", "--", versions.PINS], check=True)
    subprocess.run(["git", "-c", "core.hooksPath=scripts", "push", "origin", f"HEAD:{ref}"], check=True)


def summary():
    result = os.environ["RESULT"]
    logs = [Path("versions.log")]
    if os.getenv("DIR"):
        folder = Path(os.environ["DIR"])
        names = ("build.log", "test.log") if result == "failure" else ("sha256sums",)
        logs.extend(folder / name for name in names)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
        print(f"## OpenWrt · {result}", os.environ["STEPS"], "~~~", sep="\n", file=stream)
        for log in logs:
            if log.is_file():
                print(*log.read_text(errors="replace").splitlines()[-12:], sep="\n", file=stream)
        if result == "success" and not os.getenv("DIR"):
            print("固定版本未变化，跳过定时构建。", file=stream)
        print("~~~", file=stream)


if __name__ == "__main__":
    steps = {"check": check, "prepare": prepare, "verify": verify, "commit": commit, "summary": summary}
    steps[sys.argv[1]]()
