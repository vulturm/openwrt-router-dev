# Finding the commit that broke it

An example from start to end. Last week the router was fine. After today's
`./dev up`, the uplink drops.

## 1. Save the logs

Before anything restarts the router:

    ./dev collect

The logs go to `workspace/logs/ROUTER/TIME/`, and lines that look like a crash
are printed. If a crash names the driver at fault, you may be done.

It reads and never copies `/etc/config`, but logs can hold names and addresses,
so look before you share them.

A failed image leaves its log on the other partition. To get that too, with
`rollback = "linksys-dual-boot"`:

    ./dev collect --other-partition

Use it after a failed image, not as a habit: opening a partition can write to
it, because the system repairs what a power cut left behind.

## 2. See what changed

    ./dev images
    ./dev compare 20260124-0910-1a2b3c4d5e6f 20260131-1200-6f5e4d3c2b1a

This lists the commits, packages, `.config` lines and size that differ. If only
the `.config` differs, put the old line back and stop here.

## 3. Be sure the old one is good

    ./dev deploy --image 20260124-0910-1a2b3c4d5e6f
    ./dev test

If it fails too, the cause is not in the source: think of the settings, the
cable or the other side.

## 4. Pick a check that tells them apart

The good commit must pass and the bad one must fail. If some other check always
fails on your router, choose only the one that matters. This lists the names:

    ./dev test --suite list

## 5. Halve the commits

    ./dev bisect --good 1a2b3c4d5e6f --bad 6f5e4d3c2b1a --only uplink

It tries both ends first, then the commit in the middle, then the middle of the
half that is left. A hundred commits take about nine tries. Each one is a build,
a **write to the router's flash** and a test run.

You are asked once, before the start. After that it writes by itself, also bad
images. Do this only with a [rollback](deploy-safety.md), or next to the router.

You can stop it with Ctrl-C; the same command continues where it was. It ends with:

    OK    the first bad commit is 0a1b2c3d4e5f ath11k: change the queue size

A commit that does not compile is skipped. If that hides the answer, you get a
short list of commits instead of one.

## 6. Look at that commit

It prints the `compare` command for the last good image and the first bad one.
On the build machine, `git show 0a1b2c3d4e5f` in the source tree shows the change.

## When it does not even compile

No router is needed to find the commit that broke the build:

    ./dev bisect --good 1a2b3c4d5e6f --bad 6f5e4d3c2b1a --build-only

Before you send a series of your own, check that every commit compiles, not
just the last:

    ./dev each --range origin/main~5..origin/main

It goes on after a failure and ends with a table.

## Good to know

- Both work in a source tree of their own, `src/PROFILE.series`. Your normal
  tree is left alone.
- Their images are named `series-COMMIT` and used again next time. After you
  change the profile's `config` or `feeds`, delete `workspace/images/PROFILE/series-*`
  and `workspace/bisect/PROFILE`, or you get the old results.
