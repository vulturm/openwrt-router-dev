# Runs on the build machine, after source.sh: prints the commits $DEV_FROM..$DEV_TO, or only
# $DEV_TO, oldest first, as "COMMIT SUBJECT". build.py sets the DEV_* variables.

main() {
	if [ "$DEV_KIND" = clone ]; then
		mkdir -p "$DEV_TREE"
	fi
	enter_tree "$DEV_TREE"
	if [ "$DEV_KIND" = clone ]; then
		get_new_commits
	fi
	to=$(find_commit "$DEV_TO") || exit 1
	if [ -n "$DEV_FROM" ]; then
		from=$(find_commit "$DEV_FROM") || exit 1
		git log --reverse --abbrev=12 --format='%h %s' "$from..$to"
	else
		git log -1 --abbrev=12 --format='%h %s' "$to"
	fi
}

tell() { :; }
fail() { echo "$*" >&2; exit 1; }
try() {
	what=$1
	shift
	output=$("$@" 2>&1) || fail "$what failed: $(echo "$output" | tail -n 1)"
}

get_new_commits() {
	if has_commit; then
		check_origin
		fetch_clone
	else
		exec 9<.
		flock -n 9 || fail "a build is cloning into $DEV_TREE; wait for it"
		update_clone
	fi
}

find_commit() {
	git rev-parse -q --verify "$1^{commit}" || fail "there is no commit $1 in $DEV_TREE"
}

main
