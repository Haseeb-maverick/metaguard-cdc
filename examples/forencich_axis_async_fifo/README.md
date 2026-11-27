Third-party, production-quality design used as a real-world test case.
`axis_async_fifo.v` is from https://github.com/alexforencich/verilog-axis
(MIT license, copyright Alex Forencich; the license text is in the file header).
Unmodified. Expected MetaGuard result: only the two Gray-pointer MULTIBIT_SYNC
warnings, which `--formal` proves (both PROVEN with ABC PDR).
