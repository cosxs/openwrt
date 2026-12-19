#!/bin/sh
# Run inside a throwaway chroot based on the guest's own SquashFS.
set -e
mkdir -p /dev /tmp/.uci /tmp/sysinfo /proc/sys/net/ipv6 /rom/etc/config
touch /dev/null
cp /etc/config/firewall /rom/etc/config/
cp /etc/config/dhcp /tmp/dhcp

check() {
    value=$(uci -q get "$1") || { echo "Missing $1"; exit 1; }
    [ "$value" = "$2" ] || { echo "$1 expected $2, got $value"; exit 1; }
}

generate() {
    rm -rf /sys/class/net
    for n in "$@"; do
        mkdir -p "/sys/class/net/eth$n/device"
        echo 1 > "/sys/class/net/eth$n/type"
    done
    mkdir -p /sys/class/net/eth99
    echo 1 > /sys/class/net/eth99/type
    rm -f /etc/board.json /etc/config/network /etc/config/system
    cp /tmp/dhcp /etc/config/dhcp
    /bin/config_generate >/dev/null
    sh /etc/uci-defaults/15_odhcpd >/dev/null
}

echo 'Single port, multi-port, no eth0 and official board overrides'
generate 0
check network.lan.proto dhcp
check network.lan.device br-lan
check 'network.@device[0].ports' eth0
if uci -q get network.wan; then exit 1; fi
for setting in dhcpv4 dhcpv6 ra; do check dhcp.lan.$setting disabled; done
generate 0 1 10 3
check network.wan.device eth0
check network.wan6.proto dhcpv6
check 'network.@device[0].ports' 'eth1 eth3 eth10'
check network.lan.ipaddr 192.168.72.1/24
for setting in dhcpv4 dhcpv6 ra; do check dhcp.lan.$setting server; done
generate 1 2
check network.lan.ipaddr 192.168.1.1/24
echo pc-engines-apu2 > /tmp/sysinfo/board_name
generate 0 1 2
check network.lan.ipaddr 192.168.1.1/24
check network.wan.device eth0

echo 'DMI placeholders'
boot_hook_add() { :; }
. /lib/preinit/01_sysinfo
. /lib/preinit/01_sysinfo_generic
dmi=/sys/devices/virtual/dmi/id
mkdir -p "$dmi"
echo Default > "$dmi/sys_vendor"
echo Default > "$dmi/product_name"
echo Example > "$dmi/board_vendor"
echo Default > "$dmi/board_name"
fix_generic_dmi
[ "$(cat /tmp/sysinfo/board_name)" = pc-engines-apu2 ]
echo 'Box 1' > "$dmi/board_name"
fix_generic_dmi
[ "$(cat /tmp/sysinfo/board_name)" = example-box-1 ]

echo 'Reapplying defaults preserves keys, credentials and custom settings'
generate 0 1
apply() {
    sh /etc/uci-defaults/90-router
    sh /etc/uci-defaults/91-access
    uci commit
}
apply
check network.wireguard.listen_port 51820
key=$(uci get network.wireguard.private_key)
[ -n "$key" ]
uci set network.lan.ipaddr=192.168.55.1
uci set firewall.wg_access.enabled=0
uci set 'system.@system[0].zonename=UTC'
uci set 'system.@system[0].timezone=GMT0'
uci commit
sed -i 's/^root:[^:]*:/root:!:/' /etc/shadow
apply
grep -q '^root:!:' /etc/shadow
check network.lan.ipaddr 192.168.55.1
check firewall.wg_access.enabled 0
check 'system.@system[0].zonename' UTC
[ "$key" = "$(uci get network.wireguard.private_key)" ]

echo 'A retained configuration can intentionally omit WireGuard'
uci delete network.wireguard
uci commit network
touch /sysupgrade.tgz
apply
if uci -q get network.wireguard; then exit 1; fi

echo 'WAN IPv4 range boundaries'
# Only replace the netifd lookup inside the disposable chroot.
echo 'network_get_subnet() { cidr=$sample; }' > /lib/functions/network.sh
mkdir -p /var/run
export INTERFACE=wan ACTION=ifupdate sample
check_range() {
    sample=$1
    . /etc/hotplug.d/iface/19-wan-admin
    [ "$(cat /var/run/wan-admin-subnet)" = "$2" ]
}
check_range 172.16.100.25/30 172.16.100.24/30
check_range 192.168.2.17/24 192.168.2.0/24
for cidr in 10.0.0.1/23 192.168.1.1/31 172.15.1.1/24 172.32.1.1/24 100.64.1.1/24 203.0.113.1/24; do
    check_range "$cidr" ""
done
