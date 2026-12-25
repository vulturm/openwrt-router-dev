# Runs on the router: writes a tar.gz with its logs to stdout. collect.py starts it.
# Changes nothing, except a temporary directory that it removes again.
# OTHER_PARTITION=yes also takes the crash logs of the firmware that is not running.
# ROOT is for the tests: a directory to use instead of /.
# The list of what is taken is at the end of this file.

umask 077
WORK=$(mktemp -d "$ROOT/tmp/openwrt-router-dev-collect.XXXXXX") || exit 1
FILES=$WORK/files           # what will be sent
MOUNT=$WORK/other           # where the other partition is mounted
mkdir "$FILES" "$MOUNT"

ATTACHED=                   # the mtd number, only if this script attached it
MOUNTED=                    # yes while the other partition is, or may be, mounted

clean_up() {
	release_other_partition
	rm -rf "$FILES"
	rmdir "$MOUNT" "$WORK"      # not rm -r: it must never delete what is mounted there
}
trap clean_up EXIT
trap 'exit 1' HUP INT TERM PIPE

# --- Ordinary files. One that fails must not lose the others. ---

note() { echo "$*" >> "$FILES/notes.txt"; }

save_output() {     # FILE COMMAND...
	file=$1
	shift
	"$@" > "$FILES/$file" 2>/dev/null || note "$file is not complete: '$*' failed"
}

save_file() {       # SOURCE TO
	[ -f "$1" ] || return
	[ ! -L "$1" ] || return     # a link could lead to a file with keys in it
	mkdir -p "$FILES/${2%/*}"
	cat "$1" > "$FILES/$2" 2>/dev/null || note "could not read all of $1"
}

save_directory() {  # SOURCE TO
	[ -d "$1" ] || return
	find "$1" -type f | while IFS= read -r path; do
		save_file "$path" "$2/${path#"$1"/}"
	done
}

save_failed_logs() {    # SOURCE TO
	for path in "$1"/*failed.log; do
		save_file "$path" "$2/${path##*/}"
	done
}

# --- The other partition. ---

mtd_number() {      # NAME, as in /proc/mtd
	sed -n "s/^mtd\([0-9]*\):.* \"$1\"\$/\1/p" "$ROOT/proc/mtd"
}

ubi_device() {      # MTD_NUMBER; prints ubi0, ubi1, ... or nothing when it is not attached
	for device in "$ROOT"/sys/class/ubi/ubi*; do
		[ -f "$device/mtd_num" ] || continue
		[ "$(cat "$device/mtd_num")" = "$1" ] && echo "${device##*/}"
	done
}

is_number() {
	case $1 in
		''|*[!0-9]*) return 1 ;;
	esac
}

# The running firmware has its own partition attached, so the other one is the one that is not.
find_other_partition() {
	first=$(mtd_number rootfs)
	second=$(mtd_number alt_rootfs)
	is_number "$first" && is_number "$second" || return 1

	first_device=$(ubi_device "$first")
	second_device=$(ubi_device "$second")
	if [ -n "$first_device" ] && [ -z "$second_device" ]; then
		echo "$second"
	elif [ -z "$first_device" ] && [ -n "$second_device" ]; then
		echo "$first"
	else
		return 1
	fi
}

deploy_is_running() {
	[ -e "$ROOT/etc/openwrt-router-dev-guard.sh" ] || pidof sysupgrade upgraded >/dev/null
}

save_other_partition() {
	if deploy_is_running; then
		note "skipped the other partition: a deploy is not finished"
		return
	fi
	if ! other=$(find_other_partition); then
		note "skipped the other partition: cannot tell for certain which one it is"
		return
	fi

	# Attaching can write to flash: UBI repairs what an interrupted write left behind, and has
	# no read-only mode. So this runs only for rollback = "linksys-dual-boot".
	if ! ubiattach -m "$other" >/dev/null 2>&1; then
		note "skipped the other partition: could not attach mtd$other"
		return
	fi
	ATTACHED=$other

	MOUNTED=yes     # before the mount, so that an interruption right after it is cleaned up too
	if mount -t ubifs -o ro "$(ubi_device "$other"):rootfs_data" "$MOUNT" 2>/dev/null; then
		save_directory "$MOUNT/upper/root/pstore" other-partition/pstore
		save_failed_logs "$MOUNT/upper/root" other-partition
	else
		MOUNTED=
		note "skipped the other partition: could not mount its rootfs_data"
	fi
	release_other_partition
}

release_other_partition() {
	if [ -n "$MOUNTED" ]; then
		if ! umount "$MOUNT"; then
			note "could not unmount the other partition"
			return
		fi
		MOUNTED=
	fi
	if [ -n "$ATTACHED" ]; then
		ubidetach -m "$ATTACHED" >/dev/null || note "could not detach mtd$ATTACHED"
		ATTACHED=
	fi
}

# --- What is taken. Never /etc/config or anything else that holds keys. ---

save_output dmesg.txt dmesg
save_output logread.txt logread
save_output release.txt cat "$ROOT/etc/openwrt_release"
save_output uptime.txt uptime
save_output memory.txt free
save_output processes.txt ps w
save_output modules.txt cat "$ROOT/proc/modules"
save_directory "$ROOT/sys/fs/pstore" pstore
save_directory "$ROOT/root/pstore" root-pstore
save_failed_logs "$ROOT/root" root
if [ "$OTHER_PARTITION" = yes ]; then
	save_other_partition
fi

tar -C "$FILES" -czf - .
