# dpretet_async_fifo

Cummings-style asynchronous FIFO by Damien Pretet, unmodified.

- Source: https://github.com/dpretet/async_fifo, `rtl/`, commit `606b27ebf9e3c754205d5b6b044c027cd2e84f14`
- Licence: MIT. Each file header says "distributed under the mit license". `LICENSE` is byte-identical to upstream;
  it is the MIT text without a copyright line, so no copyright holder is named.

`wrst_n` and `rrst_n` are separate resets for the two domains, so the config says they are
synchronized outside the block.

Expected: no bug. Two MULTIBIT_SYNC warnings (the Gray pointers), both PROVEN by `--formal`.
