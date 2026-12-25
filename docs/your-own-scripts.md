# Your own scripts

For what this project does not do: add files to an image, install something after a
deploy, send yourself a message.

    mkdir -p config/local/mx4200v1
    cp -r config/mx4200v1/hooks config/local/mx4200v1/hooks

and in the profile:

```toml
hooks = "config/local/mx4200v1/hooks"
```

The three scripts that come with it only look: the source, the uptime, the health of the
new image. Change them, or add your own next to them.

`config/local/` is not in git, so your scripts stay yours. Each
profile names its own folder; two profiles can name the same one.

| Folder | When | Where |
|---|---|---|
| `before-build/` | the feeds are installed and `.config` is in place, nothing is compiled yet | on the build machine, in the source tree |
| `before-deploy/` | every check passed and you said yes, nothing is written yet | here, in this project |
| `after-deploy/` | the new image runs and has its network | here, in this project |

In each folder the scripts run in the order of their names: `10_files`, then
`20_packages`. Two digits, an underscore, and `chmod +x`. A script with another name is
an error, not skipped. To switch one off, add `.off` to its name.

**A script that fails stops everything.** Before a deploy that leaves the router as it
was. After one, the new image is already running.

## What a script knows

| Variable | Meaning | In `before-build/` too |
|---|---|---|
| `DEV_PROFILE` | the name of the profile | yes |
| `DEV_ROUTER` | the name of the router | no |
| `DEV_ROUTER_HOST` | its SSH address | no |
| `DEV_IMAGE` | the image file | no |

A script that works on the router starts like this:

    ssh "$DEV_ROUTER_HOST" 'uptime'

`before-deploy` and `after-deploy` also run for every image of `./dev bisect`.
`./dev restore` runs none of them.

## Before a build

- An extra package or feed needs no script: use
  [a second config or feeds file](profiles.md#one-config-on-top-of-another).
- Files for the image go to `files/` in the source tree.
- Do not change files that are in the source's git. A clone with changes is refused at
  the next build.
