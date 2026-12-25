# Several firmwares side by side

A profile is one firmware you build. Each has its own source tree and its own
list of images, so they do not disturb each other.

```toml
[profiles.main]
repo = "https://github.com/openwrt/openwrt"
branch = "main"
config = "config/local/my-router.config"

[profiles.fork]
repo = "https://git.example.org/me/openwrt"
branch = "wifi-fixes"
config = "config/local/my-router.config"
```

With more than one profile, name the one you mean:

    ./dev up fork

If they go to different routers, add `router = "lab"` to each.

## Several router models

Give each router its `model`, and each profile a `.config` for one model:

```toml
[routers.attic]
host = "root@192.0.2.10"
model = "linksys_mx4200v1"

[routers.garage]
host = "root@192.0.2.11"
model = "linksys_mx5300"

[profiles.stable-mx4200]
repo = "https://github.com/openwrt/openwrt"
branch = "openwrt-25.12"
config = "config/local/mx4200.config"

[profiles.fork-mx4200]
repo = "https://git.example.org/me/openwrt"
config = "config/local/mx4200.config"

[profiles.stable-mx5300]
repo = "https://github.com/openwrt/openwrt"
branch = "openwrt-25.12"
config = "config/local/mx5300.config"
```

The model is the text after `_DEVICE_` in the `.config`. `./dev doctor` lists which
profile fits which router, and `./dev up stable-mx5300 attic` stops before the build.

## Your own .config

In any OpenWrt source tree, run `make menuconfig`, pick the router and the
packages, then:

    ./scripts/diffconfig.sh > my-router.config

Put that file in `config/local/` and name it in the profile. If OpenWrt drops one of
its lines during the build, you get a warning with that line.

## Your own feeds

Put a `feeds.conf` in `config/local/` and name it in the profile:

```toml
[profiles.fork]
repo = "https://git.example.org/me/openwrt"
config = "config/local/my-router.config"
feeds = "config/local/fork.feeds.conf"
```

It replaces the feeds of the source tree, so start from a copy of its
`feeds.conf.default`.

## One config on top of another

`config` and `feeds` can be lists. Keep what is common in one file, and what is only
yours in a small one:

```toml
[profiles.fork]
repo = "https://git.example.org/me/openwrt"
config = ["config/local/my-router.config", "config/local/my-extras.config"]
feeds = ["config/local/fork.feeds.conf", "config/local/my-extras.feeds.conf"]
```

When two files set the same option, the later one wins.

## A source tree you already have

Use `source` instead of `repo`:

```toml
[profiles.mine]
source = "~/src/openwrt"
```

The tree must be on the machine that compiles. It is built as it is, with your
uncommitted changes: nothing is fetched, reset or checked out. If you also set
`config`, that file replaces the tree's `.config`; one you changed by hand is
kept next to it with a date in its name. `feeds` is not used with `source`.

## Changes in a cloned tree

The clone of a `repo` profile is in `workspace/src/PROFILE` on this machine, or
`src/PROFILE` under `dir` on the [build host](build-host.md). If you edit it,
the next build stops instead of throwing your changes away. Commit and push
them, or build them as they are:

    ./dev build main --no-update

## Which file is the image

A build can make several files. By default the image is the one that ends in
`sysupgrade.bin`. If several match, or none does, the error lists the files;
pick one in the profile:

```toml
[profiles.x86]
repo = "https://github.com/openwrt/openwrt"
config = "config/local/x86.config"
image = "*-generic-ext4-combined.img.gz"
```

## Two builds at once

Run them in two terminals:

    ./dev build main
    ./dev build fork

Both use every CPU, so set `jobs` in `[build]` to about half of them. Two
builds of the same profile cannot run together; the second one says so.

## The images you kept

Every build keeps its image on this machine, with its `.config` and its list of
packages. Give the important ones a name:

    ./dev build main --name before-wifi-change
    ./dev images main
    ./dev deploy main --image before-wifi-change

Without `--name`, the name is the date, the time and the commit.

When the disk fills up:

    ./dev prune --keep 3

It lists the older images, asks, then deletes them. The newest 3 of each
profile stay (5 if you do not say), and so does every image you named. It
cannot know which image a router runs now, so look at the list before you
answer. It does not touch source trees or downloads, which take much more
space; `workspace/src/PROFILE` can be deleted by hand if you have no work in it.
