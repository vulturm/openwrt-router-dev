#!/bin/sh
# Runs on the router, from rc.local, at the first start of a new image.
# Network fine for a whole minute: keep the image. Not fine within 10 to 12
# minutes: go back to the old firmware, which is still on the other partition.
# rollback.py fills in the first two values below.
OLD=@OLD@
CHECK=@CHECK@
GUARD=/etc/openwrt-router-dev-guard.sh
BOOTS=/etc/openwrt-router-dev-guard.boots
OLD_FIRMWARE=/lib/upgrade/openwrt-router-dev-guard.old     # see arm.sh
VERDICT=/tmp/openwrt-router-dev.verdict     # deploy.py reads it: kept, failed or old

say() { logger -t openwrt-router-dev "$*"; }

# The guard file goes last: deploy.py takes its absence as "decided".
remove_guard() {
	sed -i '/openwrt-router-dev-guard/d' /etc/rc.local
	rm -f /lib/upgrade/keep.d/openwrt-router-dev-guard "$BOOTS" "$OLD_FIRMWARE"
	rm -f "$GUARD"
	sync
}

go_back() {
	say "$1, going back to partition $OLD"
	echo failed > "$VERDICT"
	{ logread; dmesg; } > /root/openwrt-router-dev-failed.log 2>&1
	sync
	tries=0
	until fw_setenv boot_part "$OLD" && [ "$(fw_printenv -n boot_part)" = "$OLD" ]; do
		tries=$((tries+1))
		# Without the switch a reboot only starts this image again. The guard stays
		# installed, so the next power cycle tries once more.
		if [ $tries -ge 5 ]; then
			say "could not switch the partition"
			exit 1
		fi
		sleep 10
	done
	remove_guard
	reboot
	exit 0
}

# Already on the old firmware: the write never happened, or we are back from a bad image.
# An unreadable boot_part is not a reason to skip the trial.
boot_part=$(fw_printenv -n boot_part)
if [ -e "$OLD_FIRMWARE" ] || [ "$boot_part" = "$OLD" ]; then
	# The bootloader may fall back without changing boot_part. Then the next start would
	# try the bad image again, and the next sysupgrade would overwrite this firmware.
	if [ "$boot_part" != "$OLD" ]; then fw_setenv boot_part "$OLD"; fi
	echo old > "$VERDICT"
	remove_guard
	exit 0
fi

# An image that crashes in its first minute would restart this trial forever.
boots=$(cat "$BOOTS" 2>/dev/null)
boots=$((${boots:-0}+1))
echo $boots > "$BOOTS"
sync
if [ $boots -gt 3 ]; then go_back "restarted 3 times during the trial"; fi

i=0
good=0
while [ $i -lt 60 ]; do
	# Six in a row: one lucky answer from a link that keeps dropping is not enough.
	if ping -c1 -W2 "$CHECK" >/dev/null 2>&1; then
		good=$((good+1))
	else
		good=0
	fi
	if [ $good -ge 6 ]; then
		say "$CHECK answers, keeping this image"
		echo kept > "$VERDICT"
		remove_guard
		exit 0
	fi
	i=$((i+1))
	sleep 10
done
go_back "$CHECK does not answer"
