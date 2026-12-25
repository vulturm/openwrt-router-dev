# Power

A router that hangs needs someone to pull the plug. A smart plug can do that from here.

```toml
[routers.lab]
host = "root@192.0.2.10"
power = "config/power/tplink-hs100 192.0.2.30"
```

    ./dev power status      # on or off, and whether it is blocked
    ./dev power cycle       # off, ten seconds, on
    ./dev power off
    ./dev power on

## When it refuses

A router that loses power while it writes its flash may never start again. `off` and
`cycle` are refused:

- **while another command works on the router**, such as a deploy or a backup;
- **while the power is blocked.** A deploy blocks it before the write and removes the
  block when the router is back, or when it gave up waiting. If you stop the deploy
  with Ctrl-C, the block stays;
- **if the router answers a ping or SSH.** Before it cuts the power, the command waits
  until the router was silent for 10 minutes, because someone may be writing to it from
  another computer.

Then it asks. `--yes` skips the question, nothing else.

To block it yourself, for example while you flash the router in another way:

    ./dev power block
    ./dev power unblock

`unblock` also removes the block of a deploy that was interrupted. First be sure that
the write has ended.

`--even-if-up` is for a router that works, for example to move its plug. It skips the 10
minutes, but it needs SSH, to see that no sysupgrade is running.

`on` is never refused.

**What it cannot know:** the button on the plug, its app and other programs do not ask.
The block is a file in `workspace/power-blocked/` on this machine only. If you deploy
from two machines, only the 10 minutes protect the router.

## Put the plug in the right place

The plug must not get its network from the router it switches. Once the power is off,
nothing could switch it on again.

## Another plug

`power` is any command. It is run in this project with one more word, `on`, `off` or
`status`. It must end with an error if the plug did not do it, and `status` prints `on` or
`off`. `config/power/tplink-hs100` is an example. Keep yours in `config/local/`.
