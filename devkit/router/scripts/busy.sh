# Runs on the router: prints what is at work that a deploy must not disturb.
# Only the start of a command line counts, because this very script is part of one.
for process in /proc/[0-9]*/cmdline; do
	command=$(tr '\0' ' ' 2>/dev/null < "$process")
	case "$command" in
	"/bin/sh /sbin/sysupgrade "* | "/bin/sh /lib/upgrade/"* | "/sbin/upgraded"*)
		echo sysupgrade ;;
	"/bin/sh /etc/openwrt-router-dev-guard.sh"*)
		echo guard ;;
	esac
done
