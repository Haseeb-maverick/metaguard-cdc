// Two "mode" bits that always change together in clk_a are synchronized by two
// separate 2-flop synchronizers. In zero-delay RTL simulation they always arrive
// in the same clk_b cycle, so the bug is invisible. In silicon one synchronizer can
// resolve a cycle later: for one cycle clk_b sees an illegal mode (01 or 10).
// MetaGuard reports RECONVERGENCE; metastability-injection simulation shows it.
module reconv (
  input  wire clk_a, clk_b, rst_n,
  input  wire toggle,              // clk_a: flip both mode bits
  output reg  illegal              // clk_b: sticky flag, mode bits disagreed
);
  reg [1:0] mode_a;                // 2'b00 or 2'b11 only
  always @(posedge clk_a or negedge rst_n)
    if (!rst_n) mode_a <= 2'b00; else if (toggle) mode_a <= ~mode_a;

  reg m0_s1, m0_s2, m1_s1, m1_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin m0_s1 <= 0; m0_s2 <= 0; m1_s1 <= 0; m1_s2 <= 0; illegal <= 0; end
    else begin
      m0_s1 <= mode_a[0]; m0_s2 <= m0_s1;
      m1_s1 <= mode_a[1]; m1_s2 <= m1_s1;
      if (m0_s2 != m1_s2) illegal <= 1'b1;
    end
endmodule
