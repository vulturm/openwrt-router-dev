# Troubleshooting

Start with `./dev doctor`; it finds most problems with settings, SSH and disk.
The full build log is in `logs/PROFILE.log`, under `workspace/` or under `dir`
on the build host. The error message prints the path.

"The source tree" below is `src/PROFILE` next to those logs, or your `source`.

## Building

**"make defconfig did not keep these lines of your config"**
OpenWrt drops an option without an error when its package or something it needs
does not exist. Often the package was renamed or its feed is missing. Search for
it with `make menuconfig` in the source tree (press `/`), then correct your config.

**"less than min_free_gb", or "No space left on device"**
A source tree takes 10 to 30 GB or more. Delete trees you no longer build and
old files in `dl/`. The next build continues where it stopped. `./dev prune`
only removes images, which are small.

**"btrfs ... has no room left for metadata"**
btrfs can be full while `df` shows free space. Delete something large, then run
`sudo btrfs balance start -dusage=20 /the/disk`.

**"Hash mismatch" or "hash of the downloaded file does not match"**
The download was cut short, or a server sent an error page instead. Delete that
file from `dl/` and build again. If it happens again, the file changed at its
source: look for a newer commit that corrects the hash. Do not just paste in
the new hash; you would be trusting an unknown file.

**"make: *** ... Error 2", and nothing useful above it**
Many jobs run at once, so the real error is far above the last line. The first
errors are printed when a build fails. For the complete one, on the build
machine, in the source tree: `make -j1 V=s`.

**A package is missing or too old, "No rule to make target", or a feed does not apply**
The feeds do not match the source. A cloned tree updates them when its commit
changes. In a `source` tree it is your job:
`./scripts/feeds update -a && ./scripts/feeds install -a`.

**An old release fails in `tools/` or `toolchain/` with compiler errors**
The compiler of your distribution is newer than that release knows. Take the
newest point release of that branch first. If it still fails, compile on an
older distribution: a virtual machine works as a [build host](build-host.md).

**A build fails after you changed the target or moved to a very different commit**
Old results are in the way. In the source tree run `make clean`; if that does
not help, `make dirclean`, which rebuilds the compiler too.

**"has uncommitted changes" or "has commits that are not on the remote"**
Someone worked in the cloned tree. Commit and push, or build it as it is with
`./dev build --no-update`. Nothing is deleted for you.

**"several files match image" or "the build made nothing that matches image"**
Set `image` in the profile; see [which file is the image](profiles.md#which-file-is-the-image).

**"another build is running"**
Another terminal builds the same tree. Wait, or stop it there with Ctrl-C.

**"lost the connection"**
The build host stopped the build. Start it again and it continues.

## Deploying

**"its SSH host key changed"**
Normal after a factory reset or a reinstall. If you did neither, find out who
answers at that address first. Then: `ssh-keygen -R 192.0.2.10` and log in once.

**"it answers but refuses your SSH key"**
Add your public key to `/etc/dropbear/authorized_keys` on the router, or in its
web page under System, Administration, SSH Keys.

**"refuses this image; is it built for this model?"**
`sysupgrade -T` found that the image is for another model, or damaged. Compare
the model in `./dev doctor` with the `CONFIG_TARGET_..._DEVICE_...` line in your
config. Some models need a special first step after a large change in OpenWrt;
the router's page in the [OpenWrt list of devices](https://openwrt.org/toh/start)
says so. Do not force it before you know why.

**"the image is for ..." or "does not say which routers it is for"**
The image is for another model, or `image` in the profile picks the wrong file.
Correct the target in your config, or [the image pattern](profiles.md#which-file-is-the-image).

**"the image has no uboot-envtools"**
The automatic return needs it in the new image. Add
`CONFIG_PACKAGE_uboot-envtools=y` to your config and build again.

**"runs from partition ... but its boot_part says ..."**
Usually the bootloader gave up on the last image and started the other one. A
write now would replace the firmware that works. Find out what happened to the
last image, then run the `fw_setenv` command that the message shows.

**"is still trying the image of an earlier deploy"**
The automatic return has not decided yet. Wait 15 minutes and try again.

**"MB of memory free and the image needs"**
The image waits in memory before the write. Restart the router and try at once.

**"cannot ping ... even now"**
The automatic return needs an address that answers a ping. Many gateways do
not. Set `check` for that router to one that does.

**"did not come back in 25 minutes"**
Look for it at another address: the settings may be gone and the router at
192.168.1.1. Connect a cable and try. Then follow
[the way back without a rollback](deploy-safety.md#without-a-rollback).

**"went back to its OLD firmware"**
The new image did not start, or had no network. Get the log it left on
the other partition with `./dev collect --other-partition`.

**"is back but cannot reach"**
The new image runs without its uplink. Read `ssh root@192.0.2.10 logread`, or
write the previous image again: `./dev deploy --image NAME`.
