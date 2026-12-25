# Save the whole flash

    ./dev backup

Do this before the first write to a router, and above all **before you unlock it
or replace the vendor's firmware**. Afterwards it is too late: some of what the
flash holds exists only on your device.

It only reads. It copies every flash partition to
`workspace/backups/ROUTER/TIME-flash/`, compares checksums with the router, and
reads the files again from your disk. A folder that ends in `.incomplete` is not
a full backup: read what failed, then run it again.

Then **make a second copy somewhere else, and keep it private**. It holds
passwords, keys and certificates.

## What cannot be downloaded again

A vendor's firmware file never contains these. The names differ per model:

| What | Often named |
|---|---|
| Radio calibration, measured in the factory | `ART`, `factory`, `caldata` |
| MAC addresses and serial number | `devinfo`, `factory`, or in U-Boot's variables |
| Certificates and keys of this device | differs a lot |
| U-Boot's variables | `u_env`, `APPSBLENV`, `u-boot-env` |

Without the calibration, WiFi works badly or not at all.

## What a backup cannot hold

- **eFuses.** These are bits in the chip that can be set once and never cleared.
  If unlocking changes the secure boot state there, no backup brings it back.
- **Keys inside the chip**, a TPM, and the RPMB area of an eMMC.
- **The spare (OOB) bytes of NAND**, where error correction data and bad block
  marks are. They are not in the copy.

So a backup does not prove that you can return to the original firmware. Before
you unlock, ask the vendor whether that is possible, and what the unlock changes.

## The vendor's firmware is still on it

The command works there too, if it lets you log in as root over SSH. It needs only
`sh`, `cat` and `sha256sum` or `md5sum`. Set `host` as for any router.

<details>
<summary>It accepts only a password</summary>

`./dev` never asks for one. Open a shared connection by hand first, and leave it
open. In `~/.ssh/config`:

```
Host 192.0.2.10
    ControlMaster auto
    ControlPath ~/.ssh/%C
```

Then run `ssh root@192.0.2.10` in another terminal.

</details>

<details>
<summary>It gives no root login at all</summary>

This command cannot help. What is left is a serial console, if its bootloader or
system gives you a prompt, or reading the flash chip with an external programmer.
Do not unlock the device just to make a backup: the unlock may already change
what you wanted to save.

</details>

## Reading the result

`manifest.json` lists each file with its source, size, checksum and state:

- `ok`: the copy and the router agree;
- `changed`: the running system wrote to it meanwhile. Normal for the partition
  that holds the settings, but parts of that copy may not fit together;
- `failed`: do not rely on it. Its name ends in `.partial`.

To check the files again later, in that folder: `sha256sum -c SHA256SUMS`

<details>
<summary>Bad blocks, read errors and overlaps</summary>

- NAND may have bad blocks. A bad block keeps its place in the copy, with whatever
  the chip returned for it, so everything after it is still at the right offset.
- When error correction fails, Linux still hands out the wrong bytes and only counts
  the error. The command watches that counter (`ecc_failures`). If it goes up on a
  partition without bad blocks, the copy is marked `failed`. With bad blocks it
  cannot tell where the errors were, and only warns.
- Partitions can overlap, for example `rootfs` inside `kernel`. Both are saved, and
  `overlaps` in the manifest says so when the kernel gives the positions.
- An eMMC is saved as one whole disk, with its boot areas next to it.

</details>

## Putting something back

There is no command for this, on purpose. The right way depends on the model and
on the partition, and a wrong write can leave a router that never starts again.

**Never write a raw NAND copy straight back.** The chip may have other bad blocks
by then, which moves or breaks the data. UBI also keeps its own records in each
block. And a boot partition may need another error correction layout than the one
Linux writes with.

| What | How |
|---|---|
| Firmware (kernel, rootfs) | the vendor's own image, with the vendor's recovery; not this copy |
| Settings | the backup that OpenWrt makes itself |
| U-Boot variables | one at a time with `fw_setenv`, from `u-boot-environment.txt` |
| Calibration, device data | only if you know it is damaged, from OpenWrt, following instructions for exactly your model |
| Bootloader and what starts before it | only the vendor's recovery or an external programmer |

If you are not sure, stop and ask in the [OpenWrt forum](https://forum.openwrt.org)
with the model and `proc-mtd.txt`. Do not post the copies themselves.
