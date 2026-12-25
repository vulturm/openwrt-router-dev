# How it works

For changing this project. To use it, you do not need this page.

## The modules

`dev` reads the command line and calls one function per command.

`devkit/` has one folder per subject. Each may use `core/`, and `workflow/` uses all of them.
`doctor/` also asks `router/power.py` about the plug.

| Folder | File | What it does |
|---|---|---|
| `core/` | `config.py` | reads `config/defaults.toml` and `config/local/settings.toml`, checks them |
| | `match.py` | which profile fits which router |
| | `hooks.py` | runs your own scripts |
| | `machine.py` | runs a command here or over SSH, with the same calls |
| | `lock.py` | one command at a time on a router |
| | `say.py` | prints steps, warnings and questions |
| `doctor/` | `doctor.py`, `checks.py` | `init` and `doctor` |
| `build/` | `build.py` | sends the build scripts, shows progress, brings the image back |
| | `images.py` | keeps images and finds them again |
| | `compare.py` | what differs between two images |
| | `patches.py` | tries the patches on fresh sources |
| | `prune.py` | deletes old images |
| `router/` | `deploy.py` | the whole procedure up to the write; start reading here |
| | `preflight.py` | checks before the write that can stop a deploy |
| | `rollback.py` | the automatic return |
| | `restart.py` | after the write: waits for the router and finds out what it runs |
| | `facts.py` | asks a router what it runs |
| | `backup.py`, `flash.py` | save every flash partition of a router |
| | `snapshot.py` | saves the running system, and restores it through `deploy.py` |
| | `layout.py` | where a router keeps the firmware it runs |
| | `firmware.py` | the formats inside an image |
| | `power.py` | switches a smart plug, and refuses when that could cut a write |
| | `collect.py` | copies a router's logs |
| `workflow/` | `tools.py` | clones and runs openwrt-router-test |
| | `series.py` | `each`: compiles every commit of a range |
| | `bisect.py` | `bisect`: finds the commit that broke something |

A `scripts/` folder holds what runs on another machine: in `build/` and `doctor/`
a POSIX shell on the build machine, in `router/` BusyBox `ash`.

## The workspace

Everything the tool makes is in `workspace/`, which git ignores:

    workspace/
      images/PROFILE/NAME/    the image, .config, packages.manifest, image.json
      backups/ROUTER/         settings saved before each deploy
      backups/ROUTER/TIME-flash/   from ./dev backup
      snapshots/ROUTER/NAME/  from ./dev snapshot
      logs/ROUTER/TIME/       from ./dev collect
      tools/router-test/      openwrt-router-test
      bisect/PROFILE/         progress of a search
      locks/                  one deploy at a time per router
      power-blocked/          routers whose power must stay on

The machine that compiles has these. They are in `workspace/` too, or under
`dir` on a build host:

    src/PROFILE/              the clone
    src/PROFILE.series/       the tree of each and bisect
    dl/                       downloads, shared by every profile
    logs/PROFILE.log          the last build
    state/                    what was done in each tree
    run/                      files of the build that is running

## Why it is this way

- **Python standard library only.** Nothing to install before the first run.
- **No Docker.** OpenWrt builds its own compiler, so the result hardly depends
  on your distribution. A container would solve one problem: an old release that
  does not compile with today's host compiler. A virtual machine used as build
  host solves it too.
- **Images are always kept on this machine.** The router is reached from here,
  and an old image must be at hand when the build host is off.
- **Never discard work in a source tree.** A tree with changes is refused, not
  reset. An hour of someone's work costs more than an error message.
- **The build stops when the connection does.** No forgotten build keeps a disk
  or a CPU busy.
- **The image is checked on the router before the write.** Up to that point,
  every failure leaves the firmware as it was.

## Add a rollback method

A method answers two questions: where the old firmware stays, and how to start
it again. Look at how `linksys-dual-boot` does it, then:

1. Add the name to `ROLLBACKS` in `core/config.py`.
2. In `router/rollback.py`, let `plan()` say what will happen and refuse a router that
   does not fit. `arm()` and `disarm()` install and remove the guard.
3. `router/scripts/guard.sh` switches back by setting `boot_part`. Another kind of
   router needs its own way there.
4. `router/scripts/facts.sh` reports the running partition, and `restart.py` compares it
   with the plan after the write. Report yours the same way.
5. Add a check to `doctor/checks.py`, so that `./dev doctor` finds a wrong setting.
6. Add tests to `selftests/test_rollback.py`, and a paragraph to
   [deploy-safety.md](deploy-safety.md).

Then try it on a router you can reach by hand, with an image that has no network.

## Test this project

    make selftest

It needs no router, no network and no build. `selftests/test_docs.py` compares
these pages with the code: links, commands, options and settings.
