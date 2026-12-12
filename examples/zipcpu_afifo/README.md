# zipcpu_afifo

Asynchronous FIFO by Dan Gisselquist (Gisselquist Technology), unmodified.

- Source: https://github.com/ZipCPU/wb2axip, `rtl/afifo.v`, commit `2e8d3bc2d26ddc33d1881022a2a2b9d3f0c16b9b`
- Licence: Apache 2.0, stated in the header of `afifo.v` and in the wb2axip README ("This repository is licensed
  under the Apache 2 license"). The upstream repository has no licence file of its own, so `LICENSE` here is the
  standard Apache 2.0 text, added for convenience. `afifo.v` is byte-identical to upstream.

`i_wr_reset_n` and `i_rd_reset_n` are separate resets for the two domains, so the config says
they are synchronized outside the block.

Expected: no bug. Two MULTIBIT_SYNC warnings (the Gray pointers), both PROVEN by `--formal`.
