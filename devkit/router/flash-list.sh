# Runs on the router: prints what flash it has, for backup.py. Only reads, and only
# from /proc and /sys. A vendor's firmware may have very few commands, so this uses
# nothing but the shell itself.
# Each line is KEY|VALUE. For a file the key is its path, once for every line in it.
# ROOT is for the tests: a directory to use instead of /.

show() {            # FILE...; those that are missing or cannot be read are left out
	for file in "$@"; do
		[ -f "$file" ] || continue
		while read -r line || [ -n "$line" ]; do
			echo "${file#"$ROOT"}|$line"
		done < "$file"
	done 2>/dev/null
}

show_names() {      # KEY PATH...
	key=$1
	shift
	for path in "$@"; do
		[ -e "$path" ] && echo "$key|${path#"$ROOT"}"
	done
}

show "$ROOT/proc/self/status"       # holds the user number; not every firmware has "id"
for tool in sha256sum md5sum; do
	type "$tool" >/dev/null 2>&1 && echo "sum|$tool"
done
show_names node "$ROOT"/dev/mtd[0-9]* "$ROOT"/dev/mmcblk*

# NAND and NOR
show "$ROOT/proc/mtd"
for mtd in "$ROOT"/sys/class/mtd/mtd[0-9]*; do
	show "$mtd/type" "$mtd/offset" "$mtd/erasesize" "$mtd/writesize" "$mtd/oobsize"
	show "$mtd/bad_blocks" "$mtd/corrected_bits" "$mtd/ecc_failures"
	show_names nested "$mtd"/mtd[0-9]*
done

# eMMC and other disks
show_names disk "$ROOT"/sys/block/*
for disk in "$ROOT"/sys/block/mmcblk*; do
	show "$disk/size" "$disk/device/type"
	for part in "$disk"/mmcblk*p[0-9]*; do
		show "$part/start" "$part/size" "$part/uevent"
	done
done

# What is in use
show "$ROOT"/sys/class/ubi/ubi*/mtd_num
show "$ROOT/proc/mounts"

echo "end|"         # without this line the list was cut
