# Every setting

Your settings go in `config/local/settings.toml`. A setting you do not write keeps
its default, from `config/defaults.toml`. One that is misspelled is an error, not a
surprise later.

The word after the dot in `[routers.lab]` or `[profiles.main]` is a name you
choose: letters, digits, dot, dash and underscore.

## `[build]`

Where to compile. See [Compile on another machine](build-host.md).

| Setting | Default | Meaning |
|---|---|---|
| `host` | empty | the machine that compiles, as `user@address`; empty means this one |
| `dir` | `workspace` | where sources and downloads live on it; a relative path starts at this project, or at the home directory on a build host |
| `jobs` | `0` | how many compile jobs at once; 0 means one per CPU |
| `min_free_gb` | `12` | a build does not start, or stops, when the disk has fewer GB free than this |

## `[routers.NAME]`

A router you deploy to. See [Before the write, and the way back](deploy-safety.md).

| Setting | Default | Meaning |
|---|---|---|
| `host` | required | its SSH address, such as `root@192.0.2.10` |
| `model` | empty | its model as OpenWrt's `.config` writes it, such as `linksys_mx4200v1`; with it, a profile built for another model is refused before the build |
| `rollback` | `none` | what brings the old firmware back when the new one has no network: `none` or `linksys-dual-boot` |
| `power` | empty | your command for its smart plug, see [Power](power.md) |
| `check` | empty | an address the router must reach after a deploy; empty means its default gateway |

## `[profiles.NAME]`

A firmware you build. Give it either `repo` or `source`, not both.
See [Several firmwares side by side](profiles.md).

| Setting | Default | Meaning |
|---|---|---|
| `repo` | empty | the git URL to clone on the build machine |
| `branch` | empty | the branch to build; empty means the default branch of the repo |
| `source` | empty | a source tree that is already on the build machine; it is used as it is and never reset; a relative path starts where `dir` does |
| `config` | empty | a `.config` or diffconfig in this project, or a list of them, each on top of the one before; empty means the one in the source tree, and a fresh clone has none |
| `feeds` | empty | a `feeds.conf` in this project, or a list of them, joined; empty means the one in the source tree; not used together with `source` |
| `hooks` | empty | a folder with [your own scripts](your-own-scripts.md) |
| `image` | `*sysupgrade.bin` | which built file is the image, as a file name pattern; exactly one file must match |
| `router` | empty | the name of the router it goes to; not needed when there is only one |

## `[tools.NAME]`

A helper project, cloned into `workspace/tools/NAME` the first time it is
needed. `config/defaults.toml` has one, `router-test`. See [Testing](testing.md).

| Setting | Default | Meaning |
|---|---|---|
| `repo` | required | the git URL |
| `branch` | `main` | the branch to clone |
