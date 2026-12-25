# Runs on the router: what it runs now, one name=value per line.
. /etc/openwrt_release
echo "revision=$DISTRIB_REVISION"
echo "kernel=$(uname -r)"
echo "kernel_build=$(uname -v)"
echo "board=$(cat /tmp/sysinfo/board_name 2>/dev/null)"
echo "uptime_s=$(cut -d. -f1 /proc/uptime)"
echo "boot_id=$(cat /proc/sys/kernel/random/boot_id)"

# Only on routers with two partitions; empty elsewhere.
echo "boot_part=$(fw_printenv -n boot_part 2>/dev/null)"
echo "guard=$([ -e /etc/openwrt-router-dev-guard.sh ] && echo installed)"
echo "verdict=$(cat /tmp/openwrt-router-dev.verdict 2>/dev/null)"

# To compare boot_part with what really runs; facts.py turns the first two into "partition".
echo "cmdline=$(cat /proc/cmdline 2>/dev/null)"
echo "mtd=$(tr '\n' ';' < /proc/mtd 2>/dev/null)"
echo "root=$(awk '$2 == "/" {device = $1} END {print device}' /proc/mounts)"
