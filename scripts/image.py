"""Run in /builder inside the official ImageBuilder container."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

INPUT = Path("/input")


def prepare_image(config):
    kernel = int(os.environ["KERNEL_PARTSIZE"])
    root = int(os.environ["ROOTFS_PARTSIZE"])
    # ImageBuilder exposes only the rootfs size as a make parameter.
    index, = (i for i, line in enumerate(config) if line.startswith("CONFIG_TARGET_KERNEL_PARTSIZE="))
    config[index] = f"CONFIG_TARGET_KERNEL_PARTSIZE={kernel}"
    skip = {"CONFIG_TARGET_ROOTFS_EXT4FS=y", "CONFIG_TARGET_ROOTFS_TARGZ=y", "CONFIG_GRUB_IMAGES=y"}
    Path(".config").write_text("".join(line + "\n" for line in config if line not in skip))

    overlay = Path("overlay")
    shutil.copytree(INPUT / "files", overlay, symlinks=True)
    # board_detect runs before the normal module pass. Reuse the stock NIC definitions.
    early = overlay / "etc/modules-boot.d"
    early.mkdir(exist_ok=True)
    for module in ("12-amazon-ena", "35-amd-xgbe", "35-e1000", "35-ixgbe", "45-dwmac-intel", "bnx2", "forcedeth"):
        (early / module).symlink_to("../modules.d/" + module)
    data = overlay / "etc/uci-defaults/92-data"
    data.write_text(data.read_text().replace("@KERNEL_SECTORS@", str(kernel * 2048))
                    .replace("@ROOT_SECTORS@", str(root * 2048)))
    return [f"FILES={overlay.resolve()}", f"ROOTFS_PARTSIZE={root}"]


def checksums(folder):
    return "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                   for pattern in ("*.img.gz", "*.manifest") for path in folder.glob(pattern))


def main(mode):
    config = Path(".config").read_text().splitlines()
    if "CONFIG_SIGNATURE_CHECK=y" not in config:
        raise RuntimeError("ImageBuilder 未启用签名校验")
    lines = (INPUT / "packages.txt").read_text().splitlines()
    packages = " ".join(name for line in lines if (name := line.partition("#")[0].strip()))
    args = ["PROFILE=" + os.environ["OPENWRT_PROFILE"], "PACKAGES=" + packages]
    if mode == "manifest":
        text = subprocess.check_output(["make", "-s", "manifest", *args], text=True)
        manifest = [line for line in text.splitlines() if re.fullmatch(r"\S+ - \S+", line)]
        if not manifest:
            raise ValueError("ImageBuilder 返回了空清单")
        print("\n".join(manifest))
        return

    subprocess.run(["make", "image", *args, *prepare_image(config)], check=True)
    target = Path("bin/targets") / os.environ["OPENWRT_TARGET"]
    listing, = target.glob("*.manifest")
    firmware, = target.glob("*-generic-squashfs-combined-efi.img.gz")
    out = Path("output")
    out.mkdir()
    for path in (firmware, listing):
        path.rename(out / path.name)
    (out / "sha256sums").write_text(checksums(out))


if __name__ == "__main__":
    main(sys.argv[1])
