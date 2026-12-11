# dpretet_async_fifo

Cummings-style asynchronous FIFO by Damien Pretet, unmodified.

- Source: https://github.com/dpretet/async_fifo, `rtl/`, commit `606b27ebf9e3c754205d5b6b044c027cd2e84f14`
- Licence: MIT (`LICENSE`)

`wrst_n` and `rrst_n` are separate resets for the two domains, so the config says they are
synchronized outside the block.

Expected: no bug. Two MULTIBIT_SYNC warnings (the Gray pointers), both PROVEN by `--formal`.
