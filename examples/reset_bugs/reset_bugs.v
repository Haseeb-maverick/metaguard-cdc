// Reset-domain mistakes. Tags "BUG:<RULE>" are listed in expected.yaml.
module rsync (input wire clk, input wire arst_n, output reg q);
  reg m;
  always @(posedge clk or negedge arst_n)
    if (!arst_n) begin m <= 1'b0; q <= 1'b0; end else begin m <= 1'b1; q <= m; end
endmodule

module reset_bugs (
  input  wire clk_a, clk_b, por_n, soft_rst_n,
  input  wire [3:0] din,
  output reg  [3:0] qa, qb, qc, qd,
  output wire [3:0] qe_o
);
  wire rst_a, rst_b;
  rsync u_ra (.clk(clk_a), .arst_n(por_n), .q(rst_a));
  rsync u_rb (.clk(clk_b), .arst_n(por_n), .q(rst_b));

  // correct: clk_a flops reset by the clk_a-synchronized reset
  always @(posedge clk_a or negedge rst_a) if (!rst_a) qa <= 0; else qa <= din;

  // BUG:RESET_DOMAIN_MISMATCH - clk_b flops reset by the clk_a reset synchronizer
  reg [3:0] b_tmp;
  always @(posedge clk_b or negedge rst_a) if (!rst_a) b_tmp <= 0; else b_tmp <= b_tmp + 1'b1;
  always @(posedge clk_b or negedge rst_b) if (!rst_b) qb <= 0; else qb <= b_tmp;

  // BUG:ASYNC_RESET_UNSYNC - raw external reset used directly
  always @(posedge clk_a or negedge soft_rst_n) if (!soft_rst_n) qc <= 0; else qc <= din;

  // BUG:RESET_COMB - reset built from logic (can glitch)
  wire comb_rst_n = rst_a & soft_rst_n;
  reg [3:0] qe;
  assign qe_o = qe;
  always @(posedge clk_a or negedge comb_rst_n) if (!comb_rst_n) qe <= 0; else qe <= din;

  // BUG:RDC_CROSSING - qc (reset by soft_rst_n) feeds qd (reset only by rst_a)
  always @(posedge clk_a or negedge rst_a) if (!rst_a) qd <= 0; else qd <= qc ^ qe;
endmodule
