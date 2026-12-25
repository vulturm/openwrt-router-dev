# Tells ./dev doctor about a router, as key=value lines. Runs in BusyBox ash.
# Prints nothing if it is not OpenWrt.

[ -r /etc/openwrt_release ] || exit 0
. /etc/openwrt_release

echo "openwrt=${DISTRIB_DESCRIPTION:-OpenWrt}"
echo "board=$(cat /tmp/sysinfo/board_name 2>/dev/null)"
echo "boot_part=$(fw_printenv -n boot_part 2>/dev/null)"
