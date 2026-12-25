# Snapshot and restore

    ./dev snapshot                    # save what the router runs now
    ./dev restore --list              # the snapshots you have
    ./dev restore NAME --check        # every check, no write
    ./dev restore NAME                # write it back, after asking

A snapshot is the running system as one thing: the kernel, the root filesystem, the
settings, and every file or package added since. You do not need the image it was
installed from, nor its source.

**Keep it private.** It holds passwords and keys.

## What it is good for

- Before you try something on a router that works: take one, then go back to it.
- To keep a system whose image you no longer have.

It is not a full backup. The bootloader, the calibration and the serial number are
not in it, and `./dev restore` does not touch them. [Full backup](full-backup.md)
saves those.

## How a restore works

It is a normal [deploy](deploy-safety.md): the same checks, the same question, and
with `rollback` set the same automatic return. The only difference is that the new
system gets the settings from the snapshot, not those the router has now.

## Which routers

The flash layout is recognised from the router itself; there is nothing to set. Known
now: Linksys models with two firmware partitions. Any other layout is refused.

`./dev restore` also refuses to write on a model where nobody has restored a snapshot
yet, even when the layout is known. `--check` works on all of them. The list is
`restored_on` in `devkit/router/layout.py`.

## What can go wrong

- The kernel is compared with the checksums inside it, and both parts are read twice.
  If something differs, nothing is kept.
- Files in `/tmp` are not saved; they are lost at every restart anyway.
- A file with an unusual name that you had deleted from the original system will be
  there again after a restore. You get a warning with its name.
- A service that writes while the snapshot is taken may have one file half old, half
  new. Stop a database before you take one.
