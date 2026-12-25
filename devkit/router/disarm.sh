# Runs on the router: removes everything arm.sh installed. Does nothing if there is nothing.
if grep -q openwrt-router-dev-guard /etc/rc.local 2>/dev/null; then
	sed -i '/openwrt-router-dev-guard/d' /etc/rc.local
fi
rm -f /etc/rc.local.openwrt-router-dev-guard
rm -f /lib/upgrade/keep.d/openwrt-router-dev-guard
rm -f /lib/upgrade/openwrt-router-dev-guard.old
rm -f /etc/openwrt-router-dev-guard.boots
rm -f /etc/openwrt-router-dev-guard.sh
sync
