# Compile on another machine

A build is slow on a laptop. You can let a faster PC do it and keep everything
else here:

```toml
[build]
host = "user@192.0.2.20"
dir = "work/openwrt-router-dev"
```

`./dev doctor` then checks that machine: login, compilers, disk space.

## What is where

| On the build host, under `dir` | On this machine, under `workspace/` |
|---|---|
| `src/`: one source tree per profile | `images/`: the images you kept |
| `dl/`: downloads, shared by all profiles | `backups/`: router settings and full backups |
| `logs/`: the full build logs | `logs/`: router logs from `./dev collect` |
| | `tools/`: openwrt-router-test |

A relative `dir` starts at the home directory on the build host. You do not
create it, and you do not install this project there.

After a build, three files come back: the image, the `.config` it was built
from and the list of packages. The router is reached from this machine, so the
build host needs no access to it.

## SSH keys

- **From here to the build host.** Your key must work without a password
  prompt. Try `ssh user@192.0.2.20 true`. If it asks for a password, run
  `ssh-copy-id user@192.0.2.20`. If your key has a passphrase, load it with
  `ssh-add` first.
- **From the build host to the git server.** The clone happens there. A public
  `https://` address needs nothing. For a private repository, try on the build
  host: `git ls-remote URL`.

Use a normal user on the build host; OpenWrt refuses to build as root.

## If the connection drops

The build on the other side stops by itself, usually within a minute or two.
Run the same command again and it continues with what was already compiled. So
keep a laptop awake during a build, or run `./dev` on a machine that stays on.

Ctrl-C also stops the build there.
