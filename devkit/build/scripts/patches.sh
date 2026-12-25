# shellcheck shell=sh
# Applies OpenWrt's patches to fresh sources in a temporary directory, one patch at a time.
#
# Runs on the build machine, inside the source tree. patches.py sets TEMP_PARENT
# before this text and adds the check_kernel and check_package calls after it.
# What it prints is read by patches.py:
#   SOURCE <name>        the patches that follow belong to this source
#   UNUSABLE <archive>   it could not be unpacked
#   PATCH <path>         then what patch said, indented, then
#   EXIT <code>          the exit code of patch

export LC_ALL=C                              # the order OpenWrt applies patches in, and English messages
export PATH="$PWD/staging_dir/host/bin:$PATH"   # the tools OpenWrt itself uses, when they are built

# A closed connection or Ctrl-C ends the script at its next step, and leaving always cleans up.
TEMP=
trap 'trap "" HUP INT TERM PIPE; rm -rf "$TEMP"' EXIT
trap 'exit 1' HUP INT TERM PIPE

command -v patch > /dev/null || { echo "patch is not installed on the build machine" >&2; exit 1; }
TEMP=$(mktemp -d "$TEMP_PARENT/patches.XXXXXX") || exit 1
SOURCE=$TEMP/source

# check_kernel <version> <major.minor> <target> <archive>
check_kernel() {
	echo "SOURCE kernel $1"
	unpack "$4" || return
	generic=target/linux/generic
	target=target/linux/$3
	for files in $generic/files "$generic/files-$2" "$target/files" "$target/files-$2"; do
		copy_files "$files"
	done
	for patches in $generic/backport $generic/pending $generic/hack "$target/patches"; do
		apply_directory "$(for_version "$patches" "$2")"
	done
}

# check_package <package directory> <archive> <patch directory>...
check_package() {
	package=$1
	echo "SOURCE $package"
	unpack "$2" || return
	shift 2
	copy_files "$package/src"
	for patches in "$@"; do
		apply_directory "$package/$patches"
	done
}

unpack() {
	rm -rf "$SOURCE"
	mkdir "$SOURCE" || exit 1
	tar -xf "$1" -C "$SOURCE" --strip-components=1 && return
	echo "UNUSABLE $1"
	return 1
}

copy_files() {
	[ -d "$1" ] || return 0
	cp -fpR "$1/." "$SOURCE/" || exit 1
}

# for_version <directory> <major.minor>: the directory of that kernel, or the one for every kernel
for_version() {
	if [ -d "$1-$2" ]; then echo "$1-$2"; else echo "$1"; fi
}

# Like OpenWrt: the files named in "series", or else every file, but no subdirectory.
apply_directory() {
	[ -d "$1" ] || return 0
	if [ -s "$1/series" ]; then
		names=$(sed 's/#.*//' "$1/series")
	else
		names=$(ls "$1")
	fi
	for name in $names; do
		[ -d "$1/$name" ] || apply_patch "$1/$name"
	done
}

apply_patch() {
	echo "PATCH $1"
	patch -f -p1 -d "$SOURCE" < "$1" > "$TEMP/said" 2>&1
	code=$?
	sed 's/^/  /' "$TEMP/said"
	echo "EXIT $code"
}
