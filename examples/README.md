# Examples

Every folder holds the RTL, a `metaguard.yaml` (clocks, resets, inputs) and an `expected.yaml` with
the correct findings. The test suite and CDC-Bench check MetaGuard against these labels.

Run any of them like this:

```bash
metaguard analyze examples/cdc_bugs/cdc_bugs.v -t cdc_bugs -c examples/cdc_bugs/metaguard.yaml
```

## Teaching designs

| Folder | What it is | Expected findings |
|---|---|---|
| `cdc_bugs` | One classic CDC mistake per block | 8: NO_SYNC x2, COMB_BEFORE_SYNC, SYNC_FANOUT, RECONVERGENCE x2, SYNC_DIVERGENCE, MULTIBIT_SYNC |
| `reset_bugs` | Reset mistakes | 5: RESET_DOMAIN_MISMATCH, ASYNC_RESET_UNSYNC x2, RESET_COMB, RDC_CROSSING |
| `reconvergence` | Two bits synchronized separately, then compared | 1: RECONVERGENCE (visible in simulation only with `metaguard sim`) |
| `async_fifo` | Correct FIFO with Gray pointers | None; `--formal` proves both pointers |
| `async_fifo_binary` | The same FIFO with binary pointers (broken) | 2: MULTIBIT_SYNC, which `--formal` turns into GRAY_VIOLATION |
| `handshake` | Correct four-phase handshake | None |
| `pulse_sync` | Correct toggle pulse synchronizer | None; `tb_pulse_sync_fast.v` misuses it on purpose |
| `soc_lite` | Three clocks, only correct crossings | None |

## Two-clock versions of existing designs

| Folder | What it is | Expected findings |
|---|---|---|
| `uart_2clk` | UART with separate system and baud clocks | None |
| `fir_2clk` | FIR filter behind an async FIFO, ADC clock to DSP clock | None; `--formal` proves both pointers |

## Designs written by other people

All are unmodified. Each folder's README gives the source, commit, licence and a verdict on every finding.

| Folder | Author, licence | Expected findings |
|---|---|---|
| `forencich_axis_async_fifo` | Alex Forencich, MIT | None; `--formal` proves both pointers |
| `forencich_eth_mac_1g` | Alex Forencich, MIT | 2 real: CLOCK_MUX, MULTIBIT_SYNC. MetaGuard also raises 6 known false alarms, waived in the config. Needs `--frontend slang` |
| `forencich_uart` | Alex Forencich, MIT | 1: NO_SYNC when `rxd` is wired straight to a pin |
| `nandland_spi_slave` | Russell Merrick, MIT | 2: SYNC_FANOUT, NO_SYNC |
| `dpretet_async_fifo` | Damien Pretet, MIT | None; `--formal` proves both pointers |
| `zipcpu_afifo` | Dan Gisselquist, Apache 2.0 | None; `--formal` proves both pointers |

## `expected.yaml` fields

| Field | Meaning |
|---|---|
| `expected` | Bugs that must be reported |
| `allowed` | Correct warnings that are not bugs, such as Gray pointers before the proof |
| `known_false` | Wrong findings MetaGuard is known to make. They count as false positives in the score |
| `params`, `frontend` | How to elaborate the design |
| `mutate: false` | Do not create benchmark mutants from this design |
