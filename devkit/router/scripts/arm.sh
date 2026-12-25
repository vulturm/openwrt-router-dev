# Runs on the router: makes rc.local start the guard, and makes sysupgrade carry both
# files into the new image. Running it again gives the same result.
set -e
GUARD=/etc/openwrt-router-dev-guard.sh
KEEP=/lib/upgrade/keep.d/openwrt-router-dev-guard
RC=/etc/rc.local
OLD_FIRMWARE=/lib/upgrade/openwrt-router-dev-guard.old
NEW_RC=/etc/rc.local.openwrt-router-dev-guard

sh -n "$GUARD"
rm -f /etc/openwrt-router-dev-guard.boots      # the count of an earlier trial
[ -e "$RC" ] || echo 'exit 0' > "$RC"

# The first line, because the stock rc.local ends with "exit 0" and anything before that
# may fail. In the background, because the trial takes minutes and must not hold up the boot.
HOOK="[ -x $GUARD ] && $GUARD </dev/null >/dev/null 2>&1 &"
cp -p "$RC" "$NEW_RC"      # keeps the owner and the mode
echo "$HOOK" > "$NEW_RC"
sed '/openwrt-router-dev-guard/d' "$RC" >> "$NEW_RC"
mv "$NEW_RC" "$RC"         # a rename, so a power cut cannot leave half an rc.local

mkdir -p /lib/upgrade/keep.d
echo "$GUARD" > "$KEEP"
echo "$RC" >> "$KEEP"
# Tells the guard that it runs in the old firmware. It must stay behind.
echo "this is the old firmware" > "$OLD_FIRMWARE"

KEPT=$(sysupgrade -l)
if echo "$KEPT" | grep -qxF "$OLD_FIRMWARE"; then
	echo "sysupgrade would keep $OLD_FIRMWARE; remove /lib/upgrade from /etc/sysupgrade.conf" >&2
	exit 1
fi
for file in "$GUARD" "$RC"; do
	if ! echo "$KEPT" | grep -qxF "$file"; then
		echo "sysupgrade would not keep $file" >&2
		exit 1
	fi
done
sync
