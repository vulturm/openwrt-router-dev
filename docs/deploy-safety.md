# Before the write, and the way back

Before the first deploy to a router, run `./dev backup` once. It saves every
flash partition here and writes nothing on the router. A deploy saves only the
settings, so this copy is the only one of the firmware that is there now.
See [Full backup](full-backup.md).

To run every check without writing the firmware:

    ./dev deploy --check

## What happens before the write

1. The image file must be the one that was built (its checksum is compared).
2. The router must answer over SSH and be OpenWrt.
3. No other sysupgrade may be running, nor the trial of an earlier deploy.
4. The router must run from the partition its bootloader settings name, if it
   has two. If not, the write could replace the only firmware that works.
5. With a rollback: the return must be possible. The image must contain
   `uboot-envtools`, and the router must reach the test address now.
6. You see what runs now and what will be written, and a warning if there is
   no full backup.
7. Every firmware file the router has now, for its radios for example, must be in
   the image. Without one, WiFi may not start. This looks into the image itself,
   because a package can be dropped from a build without an error.
   `--allow-missing-firmware` skips it.
8. The router must have enough free memory for the image.
9. The router's settings are saved on this machine.
10. The image is copied to the router's memory and its checksum compared.
11. The router checks the image (`sysupgrade -T`), and the image must name this
    router's model.
12. You are asked. `--yes` skips the question; `--check` stops before it.
13. After your answer, the router must not have restarted meanwhile, and the
    checksum is compared once more.

If any step fails, the firmware is untouched and the copied files are removed.
Then the router writes the image, restarts, and you see what it runs. That
takes 5 to 10 minutes. Do not unplug it. Ctrl-C only stops the waiting.

Your settings on the router are kept, as with any normal sysupgrade.

## Going back by itself: `linksys-dual-boot`

```toml
[routers.lab]
host = "root@192.0.2.10"
rollback = "linksys-dual-boot"
check = "192.0.2.1"
```

Some routers have two firmware partitions, and a new image goes to the one not
in use. The old firmware stays on the other one. This setting puts a small
script in the new image that pings `check` (or the default gateway, if you
leave it out) after the first start:

- it answers for a whole minute: the new image stays and the script removes itself;
- it does not within 10 to 12 minutes, or the router restarts three times
  meanwhile: the router goes back to the old firmware.

**Which routers it suits:** those that keep the number of the partition in a
U-Boot variable named `boot_part`, as many Linksys models do. On the router,
this must print 1 or 2, and must change after a sysupgrade:

    fw_printenv -n boot_part

The command comes with the package `uboot-envtools`. The router needs it now,
and so does every image you write, so put this line in your config:

    CONFIG_PACKAGE_uboot-envtools=y

`./dev doctor` checks the number on the router; the deploy checks the image.

**What it cannot do:** the script needs an image that starts. If the kernel does
not start at all, only the bootloader can help. Many of these Linksys models
switch partitions by themselves after a few failed starts; look yours up in the
[OpenWrt list of devices](https://openwrt.org/toh/start).

## Without a rollback

With `rollback = "none"` nothing brings the old firmware back. Before the first
deploy, be sure you can reach the router by hand, and read its page in the
[OpenWrt list of devices](https://openwrt.org/toh/start). In order of effort:

1. **Failsafe mode.** The image starts but its settings lock you out. Press a
   button while it starts, then log in and repair the settings.
   See [failsafe and factory reset](https://openwrt.org/docs/guide-user/troubleshooting/failsafe_and_factory_reset).
2. **TFTP or the bootloader's web page.** The image does not start. The
   bootloader of many routers accepts a new image over the network cable.
   See [flashing over TFTP](https://openwrt.org/docs/guide-user/installation/generic.flashing.tftp).
3. **A serial cable.** The last resort; the router's page says where it goes.
   A [full backup](full-backup.md) made earlier can be needed here.

## Restore the settings

The copies are in `workspace/backups/ROUTER/`, one per deploy, `--check`
included. They hold passwords, so only you can read them. To put one back:

    ssh root@192.0.2.10 'cat > /tmp/settings.tar.gz' < workspace/backups/lab/20260131-120000.tar.gz
    ssh root@192.0.2.10 'sysupgrade -r /tmp/settings.tar.gz && reboot'

To go back to an older image as well: `./dev deploy --image NAME`, with a name
from `./dev images`.
