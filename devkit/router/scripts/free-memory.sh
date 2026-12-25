# Runs on the router: how many KB a file in /tmp can take.
# /tmp is memory, and its own limit can be higher than the memory that is really free.
in_tmp=$(df -k /tmp | tail -n 1 | awk '{print $(NF-2)}')
in_memory=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)
if [ "$in_memory" -lt "$in_tmp" ]; then echo "$in_memory"; else echo "$in_tmp"; fi
