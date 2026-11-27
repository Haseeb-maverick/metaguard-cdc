// Toggle-based pulse synchronizer: a one-cycle pulse in clk_a becomes a one-cycle
// pulse in clk_b. Correct design (expected: SYNC_OK only).
module pulse_sync (
  input  wire clk_a, rst_a_n, pulse_a,
  input  wire clk_b, rst_b_n,
  output wire pulse_b
);
  reg tog_a;
  always @(posedge clk_a or negedge rst_a_n)
    if (!rst_a_n) tog_a <= 1'b0; else if (pulse_a) tog_a <= ~tog_a;
  reg s1, s2, s3;
  always @(posedge clk_b or negedge rst_b_n)
    if (!rst_b_n) begin s1 <= 1'b0; s2 <= 1'b0; s3 <= 1'b0; end
    else begin s1 <= tog_a; s2 <= s1; s3 <= s2; end
  assign pulse_b = s2 ^ s3;
endmodule
