# Runs on the build machine: functions that get the source and move it to the right commit.
# build.sh and resolve.sh use them; those define tell, fail and try. Nothing here throws away
# someone's work: a tree with changes or commits of its own is refused.

enter_tree() {
	cd "$1" || fail "cannot enter $1"
	# Without this, git would take a tree that has no .git for a part of a repository above it.
	GIT_CEILING_DIRECTORIES=$(dirname "$(pwd -P)")
	export GIT_CEILING_DIRECTORIES
}

is_git() { [ -e .git ]; }
has_commit() { is_git && git rev-parse -q --verify HEAD >/dev/null; }
changes() { git status --porcelain --untracked-files=no; }

# --- the clone of a profile ---

update_clone() {
	if has_commit; then
		check_origin
		finish_interrupted_checkout
		refuse_changes
		fetch_clone
	else
		start_clone
	fi
	branch=${DEV_BRANCH:-$(default_branch)}
	git rev-parse -q --verify "refs/remotes/origin/$branch" >/dev/null || fail "$DEV_REPO has no branch named $branch"
	refuse_local_commits
	# OpenWrt's getver.sh needs a local branch that tracks the remote one.
	check_out -B "$branch" --track "origin/$branch"
	git update-ref refs/dev/last-checkout HEAD
}

# In steps instead of "git clone", so that one that was cut short can go on.
start_clone() {
	is_git || [ -z "$(ls -A)" ] || fail "$PWD is not empty and is not a git clone; move it away"
	tell step "cloning $DEV_REPO"
	try "git init" git init -q .
	git config --get remote.origin.url >/dev/null || git remote add origin "$DEV_REPO"
	check_origin
	try "cloning $DEV_REPO" git fetch --filter=blob:none origin
}

fetch_clone() {
	tell step "fetching $DEV_REPO"
	try "fetching $DEV_REPO" git fetch --prune origin
}

check_origin() {
	origin=$(git config --get remote.origin.url)
	[ "$origin" = "$DEV_REPO" ] ||
		fail "the clone in $PWD comes from $origin, not from $DEV_REPO; move it away or correct repo in the profile"
}

default_branch() {
	git remote set-head origin -a >/dev/null
	git symbolic-ref --short refs/remotes/origin/HEAD | sed 's|^origin/||'
}

refuse_changes() {
	[ -z "$(changes)" ] ||
		fail "$PWD has uncommitted changes; commit and push them, or build them as they are with --no-update"
}

refuse_local_commits() {
	mine=
	for ref in HEAD "refs/heads/$branch"; do
		git rev-parse -q --verify "$ref" >/dev/null && mine="$mine $ref"
	done
	[ -n "$mine" ] || return 0
	# The last checkout is not local work, also when the remote branch was rewritten since.
	last=$(git rev-parse -q --verify refs/dev/last-checkout)
	[ -z "$(git rev-list -n 1 $mine --not --remotes $last)" ] ||
		fail "$PWD has commits that are not on the remote; push them, or build them as they are with --no-update"
}

# --- the tree for single commits ---

# Moves the series tree to $DEV_REF, which is looked up in $DEV_HOME: the clone or the source tree.
# A clone lends its history through a git worktree. A source tree must not be written to, so it is cloned.
check_out_series() {
	commit=$(git -C "$DEV_HOME" rev-parse -q --verify "$DEV_REF^{commit}") || fail "there is no commit $DEV_REF in $DEV_HOME"
	if ! is_git && [ -n "$DEV_REPO" ]; then
		touch "$DEV_STATE/checkout-started"
		try "git worktree add" git -C "$DEV_HOME" worktree add --force --detach "$PWD" "$commit"
	elif ! is_git; then
		try "git init" git init -q .
	fi
	if [ -z "$DEV_REPO" ]; then
		try "copying $commit from $DEV_HOME" git fetch "$(cd "$DEV_HOME" && pwd -P)" "$commit"
	fi
	finish_interrupted_checkout
	refuse_changes
	check_out --detach "$commit"
}

# --- checkouts ---

# A checkout that is stopped halfway looks like uncommitted changes. The mark tells the two apart.
check_out() {
	force=
	[ -f "$DEV_STATE/checkout-started" ] && force=-f
	touch "$DEV_STATE/checkout-started"
	try "git checkout" git checkout -q $force "$@"
	rm "$DEV_STATE/checkout-started"
}

finish_interrupted_checkout() {
	[ -f "$DEV_STATE/checkout-started" ] && has_commit && [ -n "$(changes)" ] || return 0
	tell warn "the last checkout in $PWD was interrupted; what it left is in git stash"
	try "git stash" git stash push -q
}
