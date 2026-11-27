// Four-phase req/ack handshake moving a 16-bit word from clk_a to clk_b.
// The data bus is NOT synchronized; it is held stable while req is high and
// captured in clk_b only when the synchronized req rises (expected: MUX_SYNC).
module handshake (
  input  wire        clk_a, clk_b, rst_n,
  input  wire        send, input wire [15:0] din,
  output reg  [15:0] dout, output reg dvalid, output wire busy
);
  // clk_a side
  reg req; reg [15:0] hold;
  wire ack_s;
  always @(posedge clk_a or negedge rst_n)
    if (!rst_n) begin req <= 1'b0; hold <= 16'h0; end
    else if (!req && !ack_s && send) begin req <= 1'b1; hold <= din; end
    else if (req && ack_s) req <= 1'b0;
  assign busy = req | ack_s;
  // clk_b side
  reg rq1, rq2, rq3, ack;
  always @(posedge clk_b or negedge rst_n)
    if (!rst_n) begin rq1 <= 0; rq2 <= 0; rq3 <= 0; ack <= 0; dvalid <= 0; dout <= 0; end
    else begin
      rq1 <= req; rq2 <= rq1; rq3 <= rq2;
      ack <= rq2;
      dvalid <= rq2 & ~rq3;
      if (rq2 & ~rq3) dout <= hold;
    end
  // ack back to clk_a
  reg aq1, aq2;
  always @(posedge clk_a or negedge rst_n)
    if (!rst_n) begin aq1 <= 0; aq2 <= 0; end else begin aq1 <= ack; aq2 <= aq1; end
  assign ack_s = aq2;
endmodule
