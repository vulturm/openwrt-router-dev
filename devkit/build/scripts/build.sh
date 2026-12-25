# Runs on the build machine, after source.sh: compiles one OpenWrt tree. watch.sh starts it.
# build.py sets the DEV_* variables. What it should know goes to file 4, all the rest to the log.
#   DEV_KIND  clone:  our clone of the profile's repo
#             source: the user's own tree, where only .config may be written
#             series: our tree for building single commits

main() {
	enter_tree "$DEV_TREE"
	get_source
	name_commit
	if [ "$DEV_KIND" != source ]; then
		share_downloads
	fi
	install_feeds
	configure
	compile
	hand_over_image
}

tell() { printf '::dev %s\n' "$*" >&4; }
fail() { tell fail "$*"; exit 1; }

# try "what it does" COMMAND...
try() {
	what=$1
	shift
	echo "+ $*"
	"$@" 4>&- && return
	show_errors
	fail "$what failed; the whole log is $DEV_LOG"
}

# The first errors in the log are usually the cause, the later ones follow from them.
show_errors() {
	errors=$(grep -nE '(^|[^[:alnum:]_-])(error|ERROR|fatal): |No space left|No rule to make|undefined reference' "$DEV_LOG" | head -n 8)
	[ -n "$errors" ] || errors=$(grep -nE '\*\*\* .*Error [0-9]' "$DEV_LOG" | head -n 4)
	[ -n "$errors" ] || errors=$(tail -n 5 "$DEV_LOG")
	echo "$errors" | cut -c 1-240 | tell_lines
}

tell_lines() {
	while IFS= read -r line; do
		tell detail "$line"
	done
}

# --- source ---

get_source() {
	case $DEV_KIND in
	clone)
		if [ -n "$DEV_UPDATE" ] || ! has_commit; then
			update_clone
		else
			check_origin
		fi ;;
	series)
		check_out_series
		borrow_config ;;
	esac
	[ -f scripts/feeds ] || fail "$DEV_TREE is not an OpenWrt source tree, it has no scripts/feeds"
}

# What the profile does not set comes from the tree that the commit was found in.
borrow_config() {
	for file in .config feeds.conf; do
		if [ ! -f "$DEV_RUN/$file" ] && [ -f "$DEV_HOME/$file" ]; then
			cp "$DEV_HOME/$file" "$DEV_RUN/$file"
		fi
	done
}

name_commit() {
	commit=unknown
	subject=
	changed=
	if is_git; then
		commit=$(git rev-parse --short=12 HEAD) || fail "git cannot read $DEV_TREE; see $DEV_LOG"
		subject=$(git log -1 --format=%s)
		[ -z "$(changes)" ] || changed=+changes
	fi
	tell commit "$commit$changed $subject"
}

# OpenWrt sets DL_DIR itself, whatever the environment says. A link at dl is what it supports.
share_downloads() {
	[ -e dl ] || [ -L dl ] || ln -s ../../dl dl
}

# --- feeds and config ---

install_feeds() {
	if [ "$DEV_KIND" = source ]; then
		[ -d package/feeds ] || run_feeds
		return
	fi
	put_feeds_conf
	wanted="$commit $(cat feeds.conf 2>/dev/null | cksum)"
	if [ ! -d package/feeds ] || [ "$(cat "$DEV_STATE/feeds-installed" 2>/dev/null)" != "$wanted" ]; then
		run_feeds
		echo "$wanted" >"$DEV_STATE/feeds-installed"
	fi
}

put_feeds_conf() {
	if [ -f "$DEV_RUN/feeds.conf" ]; then
		put_file feeds.conf
		cp feeds.conf "$DEV_STATE/feeds.conf"
	elif [ -f "$DEV_STATE/feeds.conf" ]; then
		# The profile no longer sets feeds, so ours must go; one that the user wrote stays.
		cmp -s feeds.conf "$DEV_STATE/feeds.conf" && rm feeds.conf
		rm "$DEV_STATE/feeds.conf"
	fi
}

run_feeds() {
	tell step "updating the feeds"
	try "updating the feeds" ./scripts/feeds update -a
	try "installing the feeds" ./scripts/feeds install -a
}

configure() {
	if [ -f "$DEV_RUN/.config" ]; then
		put_file .config
	elif [ ! -f .config ]; then
		fail "there is no .config in $DEV_TREE; set config in the profile"
	elif [ "$DEV_KIND" = source ] && [ -z "$(ls "$DEV_RUN/before-build")" ]; then
		return
	fi
	run_your_scripts
	try "make defconfig" make defconfig
	cp .config "$DEV_STATE/.config"
	if [ -f "$DEV_RUN/.config" ]; then
		warn_about_lost_options
	fi
}

# With the feeds installed and .config in place, and before make defconfig completes it.
run_your_scripts() {
	for script in "$DEV_RUN"/before-build/*; do
		[ -e "$script" ] || return 0
		tell step "before-build: ${script##*/}"
		try "before-build/${script##*/}" "$script"
	done
}

# Puts $DEV_RUN/FILE in the tree. $DEV_STATE/FILE is how we left it last time: if it
# differs now, someone changed it by hand, and a dated copy stays beside it.
put_file() {
	if [ -f "$1" ] && ! cmp -s "$1" "$DEV_STATE/$1" && ! cmp -s "$1" "$DEV_RUN/$1"; then
		copy=$1.$(date +%Y%m%d-%H%M%S)
		cp -p "$1" "$copy"
		tell warn "$1 was changed by hand in $DEV_TREE; the old one is kept there as $copy"
	fi
	cat "$DEV_RUN/$1" >"$1"
}

# make defconfig drops an option whose package or dependency does not exist, without a word.
warn_about_lost_options() {
	lost=$(tr -d '\r' <"$DEV_RUN/.config" | grep -E '^CONFIG_[^=]+=' | grep -v '=n$' | sort -u | grep -vxFf .config)
	[ -n "$lost" ] || return 0
	tell warn "make defconfig did not keep these lines of your config; a package or a dependency may be missing:"
	echo "$lost" | head -n 20 | tell_lines
	count=$(echo "$lost" | wc -l)
	[ "$count" -le 20 ] || tell detail "and $((count - 20)) more"
}

# --- compile ---

compile() {
	mark_start
	jobs=$DEV_JOBS
	[ "$jobs" -gt 0 ] || jobs=$(getconf _NPROCESSORS_ONLN)
	tell step "compiling with $jobs jobs; log: $DEV_LOG"
	nice make -j"$jobs" 4>&- && return
	show_errors
	tell compile-failed "the compile failed; the whole log is $DEV_LOG. For the full error, on the build machine: cd $DEV_TREE && make -j1 V=s"
	exit 1
}

# Files newer than $DEV_STATE/start belong to this source and config. The mark stays where it
# is when nothing changed, because then make may have nothing left to do.
mark_start() {
	now=$(what_we_compile | cksum)
	if [ "$(cat "$DEV_STATE/compiled" 2>/dev/null)" != "$now" ]; then
		touch "$DEV_STATE/start"
		echo "$now" >"$DEV_STATE/compiled"
	fi
}

what_we_compile() {
	cat .config
	if is_git; then
		git rev-parse 'HEAD^{tree}'
		git diff HEAD
		git ls-files -z --others --exclude-standard | xargs -0 cksum
	fi
}

# --- result ---

# Copied while the tree is still locked, so that the next build cannot change them.
hand_over_image() {
	images=$(built_files "$DEV_IMAGE")
	if [ -z "$images" ]; then
		fail "the build made nothing that matches image = \"$DEV_IMAGE\"; correct it in the profile. It made: $(built_files '*' | names)"
	elif [ "$(echo "$images" | wc -l)" -gt 1 ]; then
		fail "several files match image = \"$DEV_IMAGE\"; narrow it in the profile: $(echo "$images" | names)"
	fi
	cp "$images" "$DEV_RUN/image" || fail "cannot copy the image to $DEV_RUN"
	cp .config "$DEV_RUN/dotconfig" || fail "cannot copy .config to $DEV_RUN"
	copy_manifest
	list_firmware
	sum=$(sha256sum <"$images") || fail "cannot read $images"
	tell image "${sum%% *} $(basename "$images")"
}

built_files() {
	find bin/targets -mindepth 3 -maxdepth 3 -type f -name "$1" -newer "$DEV_STATE/start" | sort
}

names() {
	sed 's|.*/||' | head -n 12 | paste -s -d ' ' -
}

# The list of packages: openwrt-x86-64-generic.manifest goes with openwrt-x86-64-generic-ext4.img.
copy_manifest() {
	found=
	for manifest in "$(dirname "$images")"/*.manifest; do
		case $images in
		"${manifest%.manifest}"*) found="$found$manifest " ;;
		esac
	done
	found=${found% }
	case $found in
	'' | *' '*) : >"$DEV_RUN/manifest" ;;
	*) cp "$found" "$DEV_RUN/manifest" ;;
	esac
}

# What the image itself has in /lib/firmware, for the check before a deploy. The .config and the
# manifest cannot tell: a package can be dropped, or be in the image of one device only.
# The file stays empty for an image that is not a sysupgrade tar with a squashfs.
list_firmware() {
	: >"$DEV_RUN/firmware"
	root=$(tar -tf "$images" 2>/dev/null | grep '/root$') || return 0
	tar -xOf "$images" "$root" >"$DEV_RUN/root" || fail "cannot read the root filesystem in $images"
	if files=$(staging_dir/host/bin/unsquashfs4 -l "$DEV_RUN/root" 2>/dev/null); then
		echo . >"$DEV_RUN/firmware"
		echo "$files" | sed -n 's|^squashfs-root/lib/firmware/|./|p' >>"$DEV_RUN/firmware"
	fi
	rm "$DEV_RUN/root"
}

main
