# Runs on the router: writes everything that differs from the read-only system to standard
# output, as a tar file. Only the marks of deleted files are left out; snapshot.py lists those.
UPPER=/overlay/upper
MARKS=/tmp/openwrt-router-dev-marks.$$
trap 'rm -f "$MARKS"' EXIT
cd "$UPPER" || exit 1
# overlayfs marks a deleted file with a character device of the same name.
find . -type c | sed 's/[][*?\\]/\\&/g' > "$MARKS"
echo ./etc/urandom.seed >> "$MARKS"         # must never be used twice
tar -c -X "$MARKS" .
