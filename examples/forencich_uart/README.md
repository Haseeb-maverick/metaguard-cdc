# forencich_uart

UART by Alex Forencich, unmodified.

- Source: https://github.com/alexforencich/verilog-uart, `rtl/`, commit `1b867e53af738e4a8bc7c839ca2f1c07f40382dc`
- Licence: MIT (`COPYING`)

The core takes `rxd` through a single flop (`uart_rx.v`, `rxd_reg <= rxd`). The author's own board
examples put a `sync_signal` synchronizer in front of it, so the core is correct when used that
way. This case models the integration mistake of wiring `rxd` straight to a pin (`rxd: async` in
the config), which MetaGuard must report as NO_SYNC.
