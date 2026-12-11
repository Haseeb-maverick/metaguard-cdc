// Frame-mode check of axis_async_fifo. Every word of frame f carries f, so a lost, repeated,
// merged or reordered word is seen. received + dropped (overflow) must equal sent.
`timescale 1ns/1ps
module tb;
  localparam N = 600;
  reg s_clk = 0, m_clk = 0, s_rst = 1, m_rst = 1;
  always #5.0 s_clk = ~s_clk;
  always #6.7 m_clk = ~m_clk;
  reg [7:0] tdata = 0; reg tvalid = 0, tlast = 0;
  wire tready, overflow;
  wire [7:0] odata; wire ovalid, olast; reg oready = 0;
  integer lenof [0:N-1];
  integer f, pos, errors = 0, got = 0, dropped = 0, words = 0, last_id = -1, id, k, stalls = 0;
  integer seed = 7;
  axis_async_fifo dut(
    .s_clk(s_clk), .s_rst(s_rst), .s_axis_tdata(tdata), .s_axis_tkeep(1'b1), .s_axis_tvalid(tvalid),
    .s_axis_tready(tready), .s_axis_tlast(tlast), .s_axis_tid(8'd0), .s_axis_tdest(8'd0),
    .s_axis_tuser(1'b0), .m_clk(m_clk), .m_rst(m_rst), .m_axis_tdata(odata), .m_axis_tvalid(ovalid),
    .m_axis_tready(oready), .m_axis_tlast(olast), .s_pause_req(1'b0), .m_pause_req(1'b0),
    .s_status_overflow(overflow));

  initial begin
    if ($value$plusargs("tb_seed=%d", seed)) ;
    repeat (12) @(posedge s_clk); s_rst <= 0; m_rst <= 0;
    repeat (20) @(posedge s_clk);
    for (f = 0; f < N; f = f + 1) begin
      lenof[f] = 1 + ($unsigned($random(seed)) % 12);
      for (pos = 0; pos < lenof[f]; pos = pos + 1) begin
        tdata <= f[7:0]; tvalid <= 1; tlast <= (pos == lenof[f]-1);
        @(posedge s_clk);
        while (!tready) begin stalls = stalls + 1; @(posedge s_clk); end
        if ($unsigned($random(seed)) % 4 == 0) begin tvalid <= 0; @(posedge s_clk); end
      end
      tvalid <= 0; tlast <= 0;
    end
    repeat (4000) @(posedge m_clk);
    if (got + dropped != N) errors = errors + 1;
    if (errors == 0) $display("TEST PASSED sent=%0d received=%0d dropped=%0d stalls=%0d", N, got, dropped, stalls);
    else $display("TEST FAILED errors=%0d received=%0d dropped=%0d", errors, got, dropped);
    $finish;
  end
  initial begin #2000000; $display("TEST FAILED timeout received=%0d", got); $finish; end
  always @(posedge s_clk) if (overflow) dropped = dropped + 1;
  always @(posedge m_clk) begin
    oready <= ($unsigned($random(seed)) % 3) != 0;
    if (ovalid && oready && !m_rst) begin
      if (words == 0) begin                       // first word: the next id not yet received
        id = last_id + 1;
        while (id < N && id[7:0] !== odata) id = id + 1;
      end else if (odata !== id[7:0]) errors = errors + 1;
      words = words + 1;
      if (olast) begin
        if (id >= N || lenof[id] != words) errors = errors + 1;
        last_id = id; words = 0; got = got + 1;
      end
    end
  end
endmodule
