# 5-minute demo

Run everything in Git Bash from the repository folder. Rehearse once beforehand.

**Setup, before the audience arrives:**

```bash
export PATH="/c/Users/<user>/AppData/Local/Programs/Python/Python311/Scripts:/c/Users/<user>/AppData/Local/Programs/Python/Python311:/c/oss-cad-suite/bin:/c/oss-cad-suite/lib:$PATH"
```

## 0:00 The problem

> "Two clocks that aren't related. If a signal changes just as the other clock samples it, the flip-flop can
> settle to either value. Simulation never shows this, and hardware shows it rarely. MetaGuard finds these bugs in the source code."

## 0:30 A bug that simulation misses

Open `examples/reconvergence/reconv.v`. Two bits always change together, and each has its own correct synchronizer.

```bash
metaguard sim examples/reconvergence/reconv.v -t reconv -c examples/reconvergence/metaguard.yaml \
    --tb examples/reconvergence/tb_reconv.v --seeds 20 -o out_sim
```

Expected: `baseline PASS; METASTABILITY_SENSITIVE: 20/20 injected seeds fail`.

> "The normal simulation passes. With realistic synchronizer delays, every run fails."

## 1:30 MetaGuard finds it without simulating

```bash
metaguard analyze examples/cdc_bugs/cdc_bugs.v -t cdc_bugs -c examples/cdc_bugs/metaguard.yaml -o out
start out/report.html
```

Expected: 4 errors and 4 warnings. Open one finding in the report and read its explanation and suggested fix.

## 2:30 Proving a design correct

```bash
metaguard analyze examples/async_fifo/async_fifo.v -t async_fifo -c examples/async_fifo/metaguard.yaml -o out_fifo --formal
```

Expected: both pointers `PROVEN`.

> "A FIFO pointer crosses as several bits, which is safe only if one bit changes at a time. This is a proof, not a test."

Then the broken version, with binary pointers:

```bash
metaguard analyze examples/async_fifo_binary/async_fifo_binary.v -t async_fifo_binary \
    -c examples/async_fifo_binary/metaguard.yaml -o out_bin --formal
```

Expected: `GRAY_VIOLATION` twice, each with a waveform of the failure.

## 3:45 Someone else's code

```bash
metaguard analyze examples/nandland_spi_slave/SPI_Slave.v -t SPI_Slave \
    -c examples/nandland_spi_slave/metaguard.yaml -o out_spi
```

Expected: 3 errors.

> "This is a public SPI slave. Its first synchronizer flip-flop drives logic directly, so it has one stage of protection instead of two."

## 4:30 How good is it?

> "On a benchmark with 82 labelled bugs it finds all 82, with 7 false alarms. Quartus's built-in checker finds 66,
> with 47 false alarms. I wrote most of the labels, so the fairer number is on six designs by other people:
> all 5 real issues, with 7 false alarms."

## If something breaks

- `metaguard: command not found`, or Yosys not found: run the setup line again.
- No time for formal: skip the binary FIFO.
- Everything fails: show `docs/img/report.png`.
