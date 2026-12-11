# Interview notes: CDC, RDC and MetaGuard

## Concepts

**1. What is metastability?**
If data changes inside a flip-flop's setup or hold window, its output can hover between 0 and 1 before
settling. It settles to either value, after an unpredictable time.

**2. Why do two flip-flops help?**
The first may go metastable. It then has almost a full clock period to settle before the second samples it.
This does not make failure impossible, only very rare. The mean time between failures (MTBF) grows
exponentially with the settling time.

**3. When would you use three flip-flops?**
At high clock frequencies, where there is little time to settle, or in safety-critical designs.

**4. Why can't you synchronize a bus with a two-flop synchronizer per bit?**
Each bit can arrive one cycle earlier or later than the others, so the receiver can see a value that was never
sent. It is safe only if at most one bit changes at a time, as in Gray code. Otherwise use a handshake or an
asynchronous FIFO.

**5. Why do asynchronous FIFOs use Gray-coded pointers?**
Only one bit changes per increment, so the other side sees either the old or the new pointer. An old pointer is
safe: the FIFO just looks fuller or emptier than it is for a moment.

**6. How do you send a one-cycle pulse from a fast clock to a slow one?**
Turn it into a level change (a toggle), synchronize the toggle, and detect the change on the other side. Pulses
must be far enough apart, or you need an acknowledge.

**7. What is reconvergence?**
Two signals are synchronized separately and then combined. Each can be a cycle late on its own, so the
combination can be wrong for a cycle. Combine them before the crossing, or send them together with a handshake.

**8. Why is combinational logic before a synchronizer a problem?**
Logic can glitch while its inputs change. The other clock can capture the glitch as a real value. Register the
signal in its own domain first.

**9. What is an RDC bug, and how do you release a reset safely?**
Asserting a reset asynchronously is fine. Releasing it close to a clock edge can cause metastability. Use a
reset synchronizer: asynchronous assertion, synchronous release. An RDC bug also appears when one register is
reset while another, on the same clock but a different reset, is still sampling it.

**10. Why doesn't simulation or static timing analysis catch CDC bugs?**
RTL simulation has no setup or hold times. Timing analysis cannot check paths between unrelated clocks, so
designers exclude them.

## MetaGuard

**11. How does it recognise a synchronizer?**
It looks for a flip-flop fed by a direct wire from another clock domain, followed by flip-flops of the same
domain connected D to Q, where the early stages drive nothing else.

**12. What does the formal part prove?**
That at most one bit of a synchronized bus changes at a time, for all time, using ABC PDR. It assumes that the
register is reset first and that the clocks keep running. A cover check confirms that the bus really changes.

**13. What does the AI do?**
Very little, on purpose. Clustering groups similar findings. An optional LLM explains them and suggests fixes.
It never decides whether a crossing is safe, and each fix is re-analysed before it is accepted.

**14. How accurate is it, and can you trust that number?**
On 82 labelled bugs it finds all of them, with 6 false alarms. Most labels are mine, and the mutants break
structures the tool looks for, so that is optimistic. On six designs by other people it found all 5 real
issues, again with 6 false alarms. I have not compared it with a mature dedicated CDC tool. The open-source
cdc-auto-tool, which reads the source with regular expressions, found 3 to 7 of the 82 on the same benchmark.

**15. What was the hardest bug you found in your own tool?**
A correct handshake was reported as an error, but only with one of the two Verilog frontends. The result
depended on the order of cells in the netlist: the data register was checked before the synchronizer that protects it. The fix came
with a test that reverses the cell order and expects the same findings.
