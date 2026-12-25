# Runs on the router: prints what the image in /tmp says about itself, as JSON.
# Prints nothing if it says nothing.
fwtool -q -i /tmp/openwrt-router-dev.meta /tmp/openwrt-router-dev.bin
cat /tmp/openwrt-router-dev.meta 2>/dev/null
rm -f /tmp/openwrt-router-dev.meta
