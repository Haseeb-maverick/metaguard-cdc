# uart_2clk — two-clock version of the EL-409 OEL UART

`baud_gen.sv`, `uart_tx.sv` and `uart_rx.sv` are the project author's own files, copied
**unchanged** from `UART_QuestaSim OELFINAL/UART_QuestaSim/rtl` (md5 4339504b, 2d7eadcf,
f23a6fed). The original design uses one clock; `uart_2clk.sv` is a new top level that gives
it a realistic clock structure:

| Domain | Clock | Contents |
|---|---|---|
| CLK | `clk` (50 MHz system clock) | host interface: `data_in`, `tx_start`, `tx_busy`, `tx_done`, `rx_data`, `rx_valid`, `rx_error` |
| BCLK | `bclk` (14.7456 MHz baud crystal, DIVISOR 8 -> 115200 baud x16) | `baud_gen`, `uart_tx`, `uart_rx`, `tx_serial_out` |
| async | — | `rx_serial_in` (2-FF synchronizer inside `uart_rx`), `arst` |

Crossings: toggle request + held data (host -> TX), toggle acknowledge (TX -> host),
held byte + toggle (RX -> host), separate error toggle, one reset synchronizer per domain.

Expected MetaGuard result: **no findings**, 9 safe structures (see `expected.yaml`).

```bash
F="baud_gen.sv uart_tx.sv uart_rx.sv uart_2clk.sv"
metaguard analyze $F -t uart_2clk -c metaguard.yaml -o out --formal --sva
metaguard sim $F -t uart_2clk -c metaguard.yaml --tb tb_uart_2clk.sv --seeds 20 --sim iverilog   # or questa
```

`tb_uart_2clk.sv` is full duplex: 12 host bytes out through `tx_serial_out` (decoded in real
time) and 12 bytes in from an independent sender 0.4 % faster than nominal with random gaps.
