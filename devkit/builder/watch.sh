# Runs on the build machine: starts the build (build.sh, in $DEV_BUILD_SCRIPT) and watches it.
# It stops the whole build when the disk fills up, and when build.py is gone: then our standard input ends.
# build.py sets the DEV_* variables, and reads the lines that start with "::dev".

main() {
	build_pid=
	helper_pids=
	trap stop HUP INT TERM PIPE
	need_commands
	lock_tree
	need_disk_space
	start_build
	watch_input &
	helper_pids="$helper_pids $!"
	watch_disk &
	helper_pids="$helper_pids $!"
	if [ -n "$DEV_VERBOSE" ]; then
		tail -n +1 -f "$DEV_LOG" 9<&- &
		helper_pids="$helper_pids $!"
	fi
	wait "$build_pid"
	status=$?
	[ -z "$DEV_VERBOSE" ] || sleep 1       # tail needs a moment for the last lines
	kill $helper_pids 2>/dev/null
	exit $status
}

tell() { printf '::dev %s\n' "$*"; }
fail() { tell fail "$*"; exit 1; }

need_commands() {
	for command in git make flock setsid; do
		command -v $command >/dev/null || fail "$command is missing on the build machine; install it"
	done
}

# The lock is on the directory itself. Every process of the build inherits it as file 9,
# so it lasts exactly as long as the build. The helpers close it.
lock_tree() {
	if [ "$DEV_KIND" = source ]; then
		[ -d "$DEV_TREE" ] || fail "there is no source tree at $DEV_TREE"
	else
		mkdir -p "$DEV_TREE" || fail "cannot create $DEV_TREE"
	fi
	exec 9<"$DEV_TREE"
	flock -n 9 || fail "another build is running in $DEV_TREE; wait for it or stop it"
}

# In a process group of its own (setsid), so that stop() reaches every compiler.
start_build() {
	setsid sh -c "$DEV_BUILD_SCRIPT" build.sh 4>&1 </dev/null >"$DEV_LOG" 2>&1 3<&- &
	build_pid=$!
}

stop() {
	trap '' HUP INT TERM PIPE
	if [ -n "$build_pid" ]; then
		kill -TERM "$build_pid" "-$build_pid" 2>/dev/null
		wait_for_the_group_to_end
		kill -KILL "-$build_pid" 2>/dev/null
	fi
	[ -z "$helper_pids" ] || kill $helper_pids 2>/dev/null
	rm -rf "$DEV_RUN"
	exit 130
}

wait_for_the_group_to_end() {
	for _ in 1 2 3 4 5 6 7 8 9 10; do
		kill -0 "-$build_pid" 2>/dev/null || return
		sleep 1
	done
}

# build.py sends an empty line now and then. The time of the file "alive" is the last one.
watch_input() {
	exec 9<&- >/dev/null 2>&1
	while read -r _; do
		: >"$DEV_RUN/alive"
	done
	kill -TERM $$
} <&3

watch_disk() {
	exec 9<&-
	seconds=0
	while sleep "$DEV_DISK_CHECK_SECONDS" >/dev/null 2>&1; do
		problem=$(disk_problem)
		if [ -n "$problem" ]; then
			tell fail "stopped: $problem"
			kill -TERM $$
		elif connection_is_dead; then
			kill -TERM $$
		fi
		seconds=$((seconds + DEV_DISK_CHECK_SECONDS))
		if [ "$seconds" -ge "$DEV_PROGRESS_SECONDS" ]; then
			seconds=0
			[ -n "$DEV_VERBOSE" ] || tell progress "$(last_package)"
		fi
	done
}

# When a network goes away without a word, our input stays open for a long time.
connection_is_dead() {
	[ -n "$DEV_REMOTE" ] && [ -n "$(find "$DEV_RUN/alive" -mmin +1)" ]
}

last_package() {
	tail -n 300 "$DEV_LOG" | sed -n 's/^ *make\[[0-9]*\] -C \([^ ]*\).*/\1/p' | tail -n 1
}

# --- disk space ---

need_disk_space() {
	problem=$(disk_problem)
	[ -z "$problem" ] || fail "$problem"
}

# Says what is wrong, or nothing.
disk_problem() {
	free_gb=$(df -Pk "$DEV_TREE" | awk 'NR == 2 { printf "%d", $4 / 1024 / 1024 }')
	if [ "$free_gb" -lt "$DEV_MIN_FREE_GB" ]; then
		echo "$free_gb GB free at $DEV_TREE, less than min_free_gb = $DEV_MIN_FREE_GB; make room there, then build again"
	elif btrfs_is_full; then
		echo "btrfs at $DEV_TREE has no room left for metadata; make room there or run btrfs balance"
	fi
}

# btrfs can be full while df still shows free space: when less than 2 GB is not allocated
# yet, and less than 1000 MB is left for metadata.
btrfs_is_full() {
	[ "$(stat -f -c %T "$DEV_TREE" 2>/dev/null)" = btrfs ] || return 1
	unallocated_mb=$(btrfs filesystem usage -b "$DEV_TREE" 2>/dev/null |
		awk '/Device unallocated/ { printf "%d", $3 / 1024 / 1024 }')
	metadata_mb=$(btrfs filesystem df -b "$DEV_TREE" 2>/dev/null |
		awk -F '[=,]' '/^Metadata/ { printf "%d", ($3 - $5) / 1024 / 1024; exit }')
	# Empty when the btrfs tools are missing or not permitted.
	[ -n "$unallocated_mb" ] && [ -n "$metadata_mb" ] || return 1
	[ "$unallocated_mb" -lt 2048 ] && [ "$metadata_mb" -lt 1000 ]
}

# A command started with & gets an empty input, so keep the real one as file 3.
exec 3<&0
: >"$DEV_RUN/alive"
main
