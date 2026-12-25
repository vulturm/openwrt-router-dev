# Testing a router

    ./dev test

This runs [openwrt-router-test](https://github.com/vulturm/openwrt-router-test)
against the router: it logs in over SSH, asks short questions and prints a
table. The default suite changes nothing on the router.

## Where it lives

The first run clones it into `workspace/tools/router-test`. After that it is
yours: it is never updated for you. When there are newer commits, `./dev test`
says so and prints the command that gets them.

To use your own fork, put this in `config/local/settings.toml` before the first run (or
move the old directory away):

```toml
[tools.router-test]
repo = "https://git.example.org/me/openwrt-router-test"
branch = "main"
```

## Its own settings

The router's address comes from `config/local/settings.toml`. Everything else, such as
thresholds or a phone that helps with a test, goes in
`workspace/tools/router-test/devtest.local.toml`. That project's README and
its `docs/` directory explain what you can write there.

## Other suites

A suite is a target of that project's Makefile:

    ./dev test --suite active

| Suite | Do clients notice? |
|---|---|
| `test` | no |
| `active` | short stalls |
| `crash` | yes, Wi-Fi goes away several times |
| `soak` | no, it watches the memory for 30 minutes |

A wrong name prints the full list. Before a suite that disturbs clients you
get a warning, but no question. Run those only on a router you can reach by hand.

With several routers or profiles, say which: `./dev test main --router lab`.

The exit code is 0 when nothing failed, so you can use it in a script.
