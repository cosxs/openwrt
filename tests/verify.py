"""Run as root in an isolated Linux network namespace with TAP and WireGuard."""
from contextlib import contextmanager
import gzip
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time

LAN = "192.168.72.1"
WG = "10.66.66.1"
TAP = "owrt-lan"
WAN = "owrt-wan"
WAN_IP = "10.0.2.15"
CLIENT = "owrt-wg"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, **kwargs):
    return sp.run(args, check=True, **kwargs)


def output(*args, **kwargs):
    return sp.check_output(args, text=True, **kwargs).strip()


def wait_for(description, predicate, seconds=90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := predicate():
            return result
        time.sleep(2)
    raise TimeoutError(description)


def ssh(command, **kwargs):
    return sp.run(["sshpass", "-e", "ssh", "-F", "/dev/null", "-o", "ConnectTimeout=5",
                   "-o", "LogLevel=ERROR", "-o", "StrictHostKeyChecking=no",
                   "-o", "UserKnownHostsFile=/dev/null", "-o", "PubkeyAuthentication=no",
                   "root@" + LAN, command], stdout=sp.PIPE, timeout=180, **kwargs)


def guest(command):
    return ssh("set -e\n" + command, check=True).stdout.decode().strip()


def boot(vm, log, previous=""):
    def ready():
        require(vm.poll() is None, "QEMU exited")
        if log.exists():
            for line in log.read_bytes().splitlines():
                if b"BdsDxe: failed to load" in line and b"QEMU NVMe" in line:
                    raise RuntimeError(f"UEFI could not boot the NVMe disk: {line.decode(errors='replace')}")
        result = ssh("cat /proc/sys/kernel/random/boot_id", stderr=sp.DEVNULL)
        boot_id = result.stdout.decode().strip()
        if result.returncode == 0 and boot_id != previous:
            return boot_id
    return wait_for("OpenWrt SSH boot", ready, 360)


def disk_layout(disk):
    table = json.loads(output("sfdisk", "--json", disk))["partitiontable"]
    require(table["label"] == "gpt" and table["sectorsize"] == 512, "expected GPT")
    return {int(p["node"].removeprefix(str(disk))): p for p in table["partitions"]}


def unpack(image, disk, config):
    print("Checking GPT and image geometry")
    # Leave the zero padding sparse so OVMF does not compete with a large
    # writeback on the runner. Preserve the exact length even for a zero tail.
    zeros = bytes(1024 * 1024)
    with gzip.open(image, "rb") as source, disk.open("wb") as dest:
        while chunk := source.read(len(zeros)):
            if chunk == zeros:
                dest.seek(len(chunk), os.SEEK_CUR)
            else:
                dest.write(chunk)
        dest.truncate()
    parts = disk_layout(disk)
    require(set(parts) == {1, 2, 128}, "unexpected factory partitions")
    for n, size in [(1, "KERNEL_PARTSIZE"), (2, "ROOTFS_PARTSIZE")]:
        require(parts[n]["size"] == int(config[size]) * 2048, f"incorrect {size}")
    with disk.open("r+b") as f:
        f.seek(parts[2]["start"] * 512)
        require(f.read(4) == b"hsqs", "missing SquashFS")
        f.truncate(disk.stat().st_size + 2 * 1024**3)
        os.fsync(f.fileno())
    print(f"Synced NVMe test disk: {disk.stat().st_blocks // 2048} MiB allocated")
    return parts


@contextmanager
def tap(name, address):
    run("ip", "tuntap", "add", "name", name, "mode", "tap")
    try:
        run("ip", "address", "add", address, "dev", name)
        run("ip", "link", "set", name, "up")
        yield
    finally:
        run("ip", "tuntap", "del", "name", name, "mode", "tap")


@contextmanager
def machine(disk, log, single=False):
    firmware = Path("/usr/share/OVMF")
    variables = disk.with_suffix(".fd")
    shutil.copyfile(firmware / "OVMF_VARS_4M.fd", variables)
    with tap(TAP, "192.168.72.2/24"), tap(WAN, "10.0.2.2/24"):
        interface, lease = (TAP, LAN) if single else (WAN, WAN_IP)
        dhcp = ["dnsmasq", "-d", "-p", "0", "--conf-file=/dev/null", "--bind-interfaces",
                "--interface=" + interface, f"--dhcp-range={lease},{lease},255.255.255.0",
                f"--dhcp-leasefile={disk}.leases"]
        # Keep the virtual CPU independent of the runner's nested KVM support.
        print(output("qemu-system-x86_64", "--version").splitlines()[0], "TCG, q35, NVMe")
        args = ["qemu-system-x86_64", "-nodefaults", "-display", "none", "-machine", "q35",
                "-accel", "tcg", "-cpu", "max",
                "-m", "1024", "-smp", "2", "-serial", f"file:{log}",
                "-drive", f"if=pflash,format=raw,readonly=on,file={firmware}/OVMF_CODE_4M.fd",
                "-drive", f"if=pflash,format=raw,file={variables}",
                "-drive", f"file={disk},if=none,id=disk,format=raw",
                "-device", "nvme,drive=disk,serial=OWRT"]
        for port in ([TAP] if single else [WAN, TAP]):
            args += ["-netdev", f"tap,id={port},ifname={port},script=no,downscript=no",
                     "-device", f"e1000,netdev={port},romfile="]
        log.write_bytes(b"")  # Do not read a previous run's boot errors while QEMU starts.
        with sp.Popen(args) as vm, sp.Popen(dhcp) as server:
            try:
                yield vm
            finally:
                server.terminate()
                vm.terminate()
                vm.wait(timeout=30)


def check_manifest(folder, pins):
    manifest, = folder.glob("*.manifest")
    packages = dict(line.split(" - ") for line in manifest.read_text().splitlines())
    installed = guest("awk '/^P:/{p=substr($0,3)} /^V:/{print p,substr($0,3)}' /rom/lib/apk/db/installed")
    actual = dict(line.split() for line in installed.splitlines())
    require(packages == actual, f"manifest mismatch {packages.items() ^ actual.items()}")
    for line in (folder / "profiles/packages.txt").read_text().splitlines():
        name = line.partition("#")[0].strip()
        if name:
            require((name.lstrip("-") in packages) != name.startswith("-"), name)
    for name in ("firewall4", "kmod-wireguard", "wireguard-tools", "ttyd", "luci-app-ttyd", "luci-theme-bootstrap"):
        require(name in packages, name)
    require(not any(p.startswith(("smartdns", "ddns-scripts", "kmod-amneziawg")) for p in packages),
            "unexpected optional packages")
    require(guest(". /etc/openwrt_release; echo $DISTRIB_RELEASE") == pins["OPENWRT_VERSION"], "release")
    print(f"Matched {len(actual)} installed packages")


def defaults():
    print("Testing factory settings in a disposable guest overlay")
    command = """set -e
d=$(mktemp -d)
mkdir "$d/root" "$d/work" "$d/upper"
mount -t overlay overlay -o "lowerdir=/rom,upperdir=$d/upper,workdir=$d/work" "$d/root"
trap 'umount "$d/root" && rm -rf "$d"' EXIT
chroot "$d/root" /bin/sh -e"""
    result = ssh(command, input=Path("tests/defaults.sh").read_bytes())
    print(result.stdout.decode())
    result.check_returncode()
    guest("""
test -d /sys/firmware/efi
grep -q ' /rom squashfs ' /proc/mounts
grep -q ' /data ext4 rw,' /proc/mounts
test "$(wc -l < /proc/swaps)" -eq 1
test "$(uci get network.lan.ipaddr)" = 192.168.72.1/24
test "$(uci get network.wan.device)" = eth0
test "$(uci get system.@system[0].zonename)" = Asia/Shanghai
test "$(uci get system.ntp.server)" = 'ntp.aliyun.com ntp.tencent.com ntp.tuna.tsinghua.edu.cn time.ustc.edu.cn'
test "$(uci get luci.main.lang)" = auto
test "$(uci get luci.main.mediaurlbase)" = /luci-static/bootstrap
test "$(uci get ttyd.@ttyd[0].interface)" = @lan
test "$(sysctl -n net.ipv4.tcp_congestion_control)" = bbr
test "$(sysctl -n net.core.netdev_max_backlog)" = 4000
test "$(wg show wireguard listen-port)" = 51820
test -z "$(wg show wireguard peers)"
test "$(ubus call luci.wireguard getWgInstances | jsonfilter -e '@.wireguard.listen_port')" = 51820
pub=$(ubus call luci.wireguard generateKeyPair | jsonfilter -e '@.keys.pub')
test "${#pub}" -eq 44
nft list ruleset > /tmp/fw
grep -q 'flow add @ft' /tmp/fw
grep -q 'ipv4 udp dport 51820 .* accept' /tmp/fw
if grep -q syn_flood /tmp/fw; then exit 1; fi
""")


def http(host, port):
    connection = HTTPConnection(host, port, timeout=5)
    try:
        connection.request("GET", "/")
        with connection.getresponse() as response:
            return 200 <= response.status < 400 and bool(response.read(1))
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def check_terminal_blocked(host):
    # A login page or an HTTP error still means the port is reachable.
    try:
        with socket.create_connection((host, 7681), 5):
            raise RuntimeError(f"ttyd exposed on {host}")
    except (ConnectionRefusedError, socket.timeout):
        pass


def wan_access():
    print("Testing LAN and private WAN management")
    wait_for("private WAN subnet", lambda: "10.0.2.0/24" in guest("nft list set inet fw4 wan_admin_subnet"))
    for addr, port in [(LAN, 80), (LAN, 7681), (WAN_IP, 80)]:
        require(http(addr, port), f"{addr}:{port} inaccessible")
    with socket.create_connection((WAN_IP, 22), 5) as client:
        require(client.recv(32).startswith(b"SSH-"), "no SSH banner")
    check_terminal_blocked(WAN_IP)
    require(":443 " not in guest("netstat -lnt"), "unexpected HTTPS listener")
    guest("ifdown wan")
    wait_for("WAN exception not removed", lambda: "elements" not in guest("nft list set inet fw4 wan_admin_subnet"))
    guest("ifup wan")
    wait_for("WAN exception not restored", lambda: http(WAN_IP, 80))


def connect_wg():
    print("Checking WireGuard over the WAN")
    server = guest("wg show wireguard public-key")
    # Keep the ephemeral key in pipes. Ubuntu's wg profile restricts reads from /tmp.
    key = output("wg", "genkey") + "\n"
    public = output("wg", "pubkey", input=key)
    guest(f"""
uci set network.test=wireguard_wireguard
uci set network.test.public_key='{public}'
uci add_list network.test.allowed_ips='10.66.66.2/32'
uci set system.@system[0].hostname=retained
uci commit
ifup wireguard
""")
    run("wg", "set", CLIENT, "private-key", "/dev/stdin", "peer", server, "allowed-ips",
        WG + "/32", "endpoint", f"{WAN_IP}:51820", "persistent-keepalive", "2", input=key, text=True)
    run("ip", "address", "add", "10.66.66.2/24", "dev", CLIENT)
    run("ip", "link", "set", CLIENT, "up")
    wait_for("WireGuard handshake", lambda: http(WG, 80))
    require(int(output("wg", "show", CLIENT, "latest-handshakes").split()[1]) > 0, "no handshake")
    check_terminal_blocked(WG)
    return server, public


def upgrade(vm, image, initial_id, server, peer):
    print("Testing a same-image sysupgrade with retained settings")
    uuid = guest("uci get fstab.data.uuid")
    guest("""
echo retained > /data/marker
# Simulate a power cut after mkfs but before committing fstab. A failed
# probe must stop initialization. A good one must reuse the filesystem.
uci get fstab.data.uuid > /etc/.data-pending
touch /etc/.data-pending.started
uci delete fstab.data
uci commit fstab
if (blkid() { return 2; }; . /rom/etc/uci-defaults/92-data); then exit 1; fi
if uci -q get fstab.data; then exit 1; fi
sh /rom/etc/uci-defaults/92-data
test ! -e /etc/.data-pending
test "$(cat /data/marker)" = retained
touch /unpreserved
sync
""")
    with image.open("rb") as f:
        ssh("cat > /tmp/test.img.gz", stdin=f, check=True)
    checksum = hashlib.sha256(image.read_bytes()).hexdigest()
    guest(f"echo '{checksum}  /tmp/test.img.gz' | sha256sum -c -; sysupgrade -T /tmp/test.img.gz")
    # procd disconnects SSH and ubus. Verify the actual reboot and overlay
    # replacement, independently of when the control connection is torn down.
    guest("(trap '' HUP; sleep 1; exec sysupgrade -v /tmp/test.img.gz) </dev/null >/dev/console 2>&1 &")
    boot(vm, image.parent / "serial.log", initial_id)
    guest("""
test ! -e /unpreserved
test "$(uci get system.@system[0].hostname)" = retained
grep -q ' /data ext4 rw,' /proc/mounts
test "$(cat /data/marker)" = retained
""")
    require(guest("uci get fstab.data.uuid") == uuid, "data UUID changed")
    # Start a fresh client session after the router discarded its runtime state.
    run("ip", "link", "set", CLIENT, "down")
    run("ip", "link", "set", CLIENT, "up")
    wait_for("WireGuard after upgrade", lambda: http(WG, 80))
    require(guest("wg show wireguard public-key") == server, "server key changed")
    require(guest("wg show wireguard peers") == peer, "peer changed")


def single_port(image, disk, folder, config, first_key):
    print("Testing a single NIC and an unknown third partition")
    unpack(image, disk, config)
    run("sfdisk", "-q", "--no-reread", "--no-tell-kernel", "-N", "3", disk,
        input=b"type=linux,name=owrt-data\n")
    before = disk_layout(disk)
    offset = before[3]["start"] * 512
    marker = os.urandom(4096)
    with disk.open("r+b") as f:
        f.seek(offset)
        f.write(marker)
    log = folder / "single-serial.log"
    with machine(disk, log, single=True) as vm:
        boot(vm, log)
        guest("""
test "$(uci get network.lan.proto)" = dhcp
test "$(uci get dhcp.lan.dhcpv4)" = disabled
test "$(uci get dhcp.lan.dhcpv6)" = disabled
test "$(uci get dhcp.lan.ra)" = disabled
if uci -q get network.wan || uci -q get fstab.data || grep -q ' /data ' /proc/mounts; then exit 1; fi
""")
        second_key = guest("wg show wireguard public-key")
        require(second_key and second_key != first_key, "WireGuard key reused")
    require(disk_layout(disk) == before, "modified unknown GPT")
    with disk.open("rb") as f:
        f.seek(offset)
        require(f.read(len(marker)) == marker, "overwrote existing data")


def verify(folder, tmp):
    def config(filename):
        return dict(line.split("=", 1) for line in (folder / "profiles" / filename).read_text().splitlines())

    pins = config("versions.env")
    image, = folder.glob("*-generic-squashfs-combined-efi.img.gz")
    run("sha256sum", "-c", "sha256sums", cwd=folder)
    disk = tmp / "openwrt.raw"
    layout = config("build.env")
    original = unpack(image, disk, layout)
    os.environ["SSHPASS"] = "159357"
    run("ip", "link", "set", "lo", "up")
    log = folder / "serial.log"
    with machine(disk, log) as vm:
        initial_id = boot(vm, log)
        check_manifest(folder, pins)
        defaults()
        wan_access()
        run("ip", "link", "add", CLIENT, "type", "wireguard")
        try:
            server, peer = connect_wg()
            upgrade(vm, image, initial_id, server, peer)
        finally:
            run("ip", "link", "del", CLIENT)
    parts = disk_layout(disk)
    require(set(parts) == {1, 2, 3, 128}, "unexpected final layout")
    for n in original:
        require(original[n] == parts[n], f"partition {n} changed")
    require(parts[3]["size"] >= 2097152 and
            parts[3]["start"] + parts[3]["size"] == disk.stat().st_size // 512 - 33,
            "data partition size")
    disk.unlink()
    single_port(image, tmp / "single.raw", folder, layout, server)
    print("All firmware tests passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmpdir:
        verify(Path(sys.argv[1]).resolve(), Path(tmpdir))
