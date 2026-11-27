// A collection of classic CDC mistakes, one per sub-block. Every bug is tagged
// "BUG:<RULE>" and listed in expected.yaml (ground truth for the test suite).
module cdc_bugs (
  input  wire       clk_a, clk_b, rst_n,
  input  wire [7:0] a_in,
  input  wire       ext_async,          // asynchronous to both clocks
  output reg  [7:0] b_out0, b_out1, b_out2, b_out3, b_out4, b_out5, b_out6,
  output wire       b_comb
);
  // ---------------- source registers in clk_a
  reg [7:0] a_reg, a_cnt;
  reg [5:0] fl;   // independent single-bit flags, one per sub-block
  always @(posedge clk_a or negedge rst_n)
    if (!rst_n) begin a_reg <= 0; a_cnt <= 0; fl <= 0; end
    else begin a_reg <= a_in; a_cnt <= a_cnt + 1'b1; fl <= a_in[5:0] ^ fl; end

  // 1) BUG:NO_SYNC  - bus sampled directly by clk_b
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) b_out0 <= 0; else b_out0 <= a_reg;

  // 2) BUG:COMB_BEFORE_SYNC - logic in front of the first synchronizer flop
  reg c_s1, c_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin c_s1 <= 0; c_s2 <= 0; end
    else begin c_s1 <= fl[0] & fl[1]; c_s2 <= c_s1; end
  assign b_comb = c_s2;

  // 3) BUG:SYNC_FANOUT - metastable first stage used by logic
  reg f_s1, f_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin f_s1 <= 0; f_s2 <= 0; b_out1 <= 0; end
    else begin f_s1 <= fl[2]; f_s2 <= f_s1; b_out1 <= {7'd0, f_s1 ^ f_s2}; end

  // 4) BUG:RECONVERGENCE - two separately synchronized flags combined
  reg r1_s1, r1_s2, r2_s1, r2_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin r1_s1 <= 0; r1_s2 <= 0; r2_s1 <= 0; r2_s2 <= 0; b_out2 <= 0; end
    else begin
      r1_s1 <= fl[3];  r1_s2 <= r1_s1;
      r2_s1 <= fl[4]; r2_s2 <= r2_s1;
      b_out2 <= {6'd0, r1_s2 & r2_s2, r1_s2};
    end

  // 5) BUG:SYNC_DIVERGENCE - same source synchronized twice (plus the copies reconverge)
  reg d1_s1, d1_s2, d2_s1, d2_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin d1_s1 <= 0; d1_s2 <= 0; d2_s1 <= 0; d2_s2 <= 0; b_out3 <= 0; end
    else begin
      d1_s1 <= fl[5]; d1_s2 <= d1_s1;
      d2_s1 <= fl[5]; d2_s2 <= d2_s1;
      b_out3 <= {7'd0, d1_s2 ^ d2_s2};
    end

  // 6) BUG:MULTIBIT_SYNC - binary counter synchronized bit by bit
  reg [7:0] m_s1, m_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin m_s1 <= 0; m_s2 <= 0; b_out4 <= 0; end
    else begin m_s1 <= a_cnt; m_s2 <= m_s1; b_out4 <= m_s2; end

  // 7) BUG:NO_SYNC - asynchronous input used directly
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) b_out5 <= 0; else if (ext_async) b_out5 <= b_out5 + 1'b1;

  // 8) correct: async input through a 2-flop synchronizer
  reg e_s1, e_s2;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin e_s1 <= 0; e_s2 <= 0; b_out6 <= 0; end
    else begin e_s1 <= ext_async; e_s2 <= e_s1; b_out6 <= {7'd0, e_s2}; end
endmodule
