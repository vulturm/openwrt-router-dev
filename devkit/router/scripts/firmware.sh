# Runs on the router: where the firmware that runs now is, one name=value per line.
# PARTITION is set by layout.py: 1, or 2 for the alt_ names.
case $PARTITION in
1) prefix= ;;
2) prefix=alt_ ;;
*) exit 1 ;;
esac
number_of() { sed -n "s/^mtd\([0-9]*\): .* \"$1\"\$/\1/p" /proc/mtd; }

rootfs_mtd=$(number_of "${prefix}rootfs")
for volume in /sys/class/ubi/ubi*_*; do
	device=${volume%_*}
	[ "$(cat "$device/mtd_num")" = "$rootfs_mtd" ] || continue
	[ "$(cat "$volume/name")" = rootfs ] && echo "rootfs=/dev/${volume##*/}"
done
echo "kernel=/dev/mtd$(number_of "${prefix}kernel")ro"
echo "compat_version=$(uci -q get system.@system[0].compat_version)"
