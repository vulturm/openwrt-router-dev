# How it works

For changing this project. To use it, you do not need this page.

## The modules

`dev` reads the command line and calls one function per command.

| File in `devkit/` | What it does |
|---|---|
| `config.py` | reads `dev.toml` and `dev.local.toml`, checks them |
| `machine.py` | runs a command here or over SSH, with the same calls |
| `say.py` | prints steps, warnings and questions |
| `doctor.py`, `checks/` | `init` and `doctor` |
| `build.py`, `builder/` | sends the build scripts, shows progress, brings the image back |
| `images.py` | keeps images and finds them again |
| `facts.py` | asks a router what it runs |
| `preflight.py` | checks before the write that can stop a deploy |
| `deploy.py` | the whole procedure up to the write |
| `restart.py` | after the write: waits for the router and finds out what it runs |
| `rollback.py`, `router/` | the scripts that run on the router, such as the automatic return |
| `tools.py` | clones and runs openwrt-router-test |
| `series.py` | `each`: compiles every commit of a range |
| `bisect.py` | `bisect`: finds the commit that broke something |
| `patches.py`, `patches.sh` | tries the patches on fresh sources |
| `compare.py` | what differs between two images |
| `backup.py` | saves every flash partition of a router |
| `collect.py` | copies a router's logs |
| `prune.py` | deletes old images |

Scripts in `builder/` run on the build machine in a POSIX shell. Those in
`router/` run in BusyBox `ash`.

## The workspace

Everything the tool makes is in `workspace/`, which git ignores:

    workspace/
      images/PROFILE/NAME/    the image, .config, packages.manifest, image.json
      backups/ROUTER/         settings saved before each deploy
      backups/ROUTER/TIME-flash/   from ./dev backup
      logs/ROUTER/TIME/       from ./dev collect
      tools/router-test/      openwrt-router-test
      bisect/PROFILE/         progress of a search
      locks/                  one deploy at a time per router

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

1. Add the name to `ROLLBACKS` in `config.py`.
2. In `rollback.py`, let `plan()` say what will happen and refuse a router that
   does not fit. `arm()` and `disarm()` install and remove the guard.
3. `router/guard.sh` switches back by setting `boot_part`. Another kind of
   router needs its own way there.
4. `router/facts.sh` reports the running partition, and `restart.py` compares it
   with the plan after the write. Report yours the same way.
5. Add a check to `checks/`, so that `./dev doctor` finds a wrong setting.
6. Add tests to `selftests/test_rollback.py`, and a paragraph to
   [deploy-safety.md](deploy-safety.md).

Then try it on a router you can reach by hand, with an image that has no network.

## Test this project

    make selftest

It needs no router, no network and no build. `selftests/test_docs.py` compares
these pages with the code: links, commands, options and settings.
