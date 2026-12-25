# Tells ./dev doctor about the machine that compiles, as key=value lines.
# Expects $dir, the build directory, which may not exist yet. Writes nothing.

for command in gcc g++ make git python3 perl unzip rsync patch tar gawk flex bison file wget flock; do
    command -v "$command" >/dev/null 2>&1 || echo "missing=$command"
done

if command -v gcc >/dev/null 2>&1; then
    for header in ncurses.h zlib.h; do
        echo "#include <$header>" | gcc -E - >/dev/null 2>&1 || echo "missing=$header"
    done
fi

echo "uid=$(id -u)"
echo "dir=$dir"

# From here on, the nearest directory that exists.
while [ ! -d "$dir" ]; do dir=$(dirname "$dir"); done
echo "free_kb=$(df -Pk "$dir" | awk 'NR == 2 { print $4 }')"

inode() {
    ls -di "$1" 2>/dev/null | awk '{ print $1 }'
}

# Does the disk ignore case? Look up a name that is there with its case swapped.
for existing in "$dir"/* "$dir"; do
    [ -e "$existing" ] || continue
    name=$(basename "$existing")
    swapped=$(echo "$name" | tr 'a-zA-Z' 'A-Za-z')
    [ "$swapped" != "$name" ] || continue
    if [ "$(inode "$existing")" = "$(inode "$(dirname "$existing")/$swapped")" ]; then
        echo "ignores_case=1"
    fi
    break
done
