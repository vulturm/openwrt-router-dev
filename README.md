# openwrt-router-dev

Builds an OpenWrt image from any git repository, writes it to your router and
tests it. You put a URL and an address in one file; the commands do the rest.

The tests are a project of their own,
[openwrt-router-test](https://github.com/vulturm/openwrt-router-test). `./dev test`
fetches it by itself. It also works alone, on a router you flashed in another way.

**New.** `backup`, `deploy`, `restore` and the automatic return were tried on one real
router, a Linksys MX4200v1. With any other model, use a router you can recover by hand.

## Quick start

You need Python 3.11 or newer, git, the packages OpenWrt needs to compile, and a router
that already runs OpenWrt and accepts your SSH key.

    ./dev init                        # writes config/local/settings.toml
    nano config/local/settings.toml   # fill in the repo and the router
    ./dev doctor                      # says what is missing, changes nothing
    ./dev backup                      # once, before the first deploy: saves the router's whole flash here
    ./dev up                          # builds, deploys and tests

The smallest useful `config/local/settings.toml`:

```toml
[routers.lab]
host = "root@192.0.2.10"

[profiles.mx4200]
repo = "https://github.com/vulturm/openwrt-ppe-nss"
branch = "mx4200-atf-kernel-7.3-20261221"
config = ["config/mx4200v1/base.config", "config/mx4200v1/hk212.config"]
feeds = "config/mx4200v1/feeds.conf"
```

This one is for a Linksys MX4200v1. For another router, set your own `repo` and make
your own `.config`: the first lines of `config/mx4200v1/base.config` say how. The first build is slow, often over an hour.

`config/` has a folder for each router model, and one for smart plugs:

    config/
      mx4200v1/          base.config, hk212.config, feeds.conf, hooks/
      power/             commands for smart plugs
      local/             yours, not in git
        settings.toml    your routers and firmwares
        MODEL/           your .config files, feeds and scripts for that model

An update never touches `config/local/`. Copy it somewhere to keep it.

## Commands

| Command | What it does | Does it touch the router? |
|---|---|---|
| `./dev init` | writes `config/local/settings.toml` | no |
| `./dev doctor` | checks the settings, the machines and the disk | reads |
| `./dev backup` | saves every flash partition here, see [Full backup](docs/full-backup.md) | reads |
| `./dev build` | fetches the source, compiles it, keeps the image | no |
| `./dev deploy` | writes the newest image and waits for the router | **writes the firmware**, after asking |
| `./dev test` | runs [openwrt-router-test](docs/testing.md) | reads |
| `./dev up` | build, deploy and test | **writes the firmware**, after asking |
| `./dev images` | lists the images you kept | no |

For later, when something broke or the disk fills up:

| Command | What it does | Does it touch the router? |
|---|---|---|
| `./dev snapshot` | saves the running system with its settings, see [Snapshot](docs/snapshot.md) | only reads |
| `./dev restore` | writes a snapshot back | **writes the firmware**, after asking |
| `./dev each` | compiles every commit of a series on its own | no |
| `./dev bisect` | finds the commit that broke something | **writes the firmware many times**, asks once |
| `./dev compare` | shows what differs between two images | no |
| `./dev collect` | copies the router's logs here | only reads |
| `./dev power` | switches the router's [smart plug](docs/power.md) | **cuts its power**, after asking |
| `./dev patches` | checks that every patch applies exactly | no |
| `./dev prune` | deletes old images, after asking | no |

`./dev COMMAND --help` explains one command.

## If the new image has no network

On a Linksys router with two firmware partitions, set `rollback = "linksys-dual-boot"`
and it goes back to the old firmware by itself. On any other router you bring it
back by hand, so read [how](docs/deploy-safety.md) before the first deploy.

## Read more when you need it

- [Compile on another machine](docs/build-host.md): a faster PC builds, the image comes back here
- [Several firmwares side by side](docs/profiles.md): forks, branches, your own source tree, old images
- [Full backup](docs/full-backup.md): what `./dev backup` saves and what you can do with it
- [Snapshot and restore](docs/snapshot.md): save a system that works and go back to it
- [Before the write, and the way back](docs/deploy-safety.md): the checks, the settings backup, the rollback
- [Power](docs/power.md): restart a router that hangs, with a smart plug
- [Testing](docs/testing.md): other suites, its own settings
- [Finding the commit that broke it](docs/finding-a-bug.md): a worked example
- [Patches and fuzz](docs/patches.md): when a patch applies, but not where you think
- [Your own scripts](docs/your-own-scripts.md): something extra before a build or after a deploy
- [Every setting](docs/settings.md): the reference table
- [Troubleshooting](docs/troubleshooting.md): what the error means and what to do
- [How it works](docs/how-it-works.md): for changing this project
