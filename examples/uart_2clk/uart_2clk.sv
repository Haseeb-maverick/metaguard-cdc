//==============================================================================
// uart_2clk.sv - two-clock version of the EL-409 OEL full-duplex UART.
//
// baud_gen.sv, uart_tx.sv and uart_rx.sv are the author's files, copied unchanged.
// Only this top level is new. The UART engines run on a dedicated baud crystal
// clock (bclk); the host interface runs on the system clock (clk). The clocks are
// asynchronous to each other.
//
//   clk  domain : data_in/tx_start in, tx_busy/tx_done, rx_data/rx_valid/rx_error out
//   bclk domain : baud_gen, uart_tx, uart_rx, tx_serial_out
//   async       : rx_serial_in (synchronized by the 2-FF inside uart_rx), arst
//
// Crossings
//   clk -> bclk : TX request. The host stores the byte in tx_hold and toggles tx_req.
//                 bclk synchronizes tx_req (2 FF + edge flop) and captures tx_hold on
//                 the toggle edge; tx_hold is stable from the toggle until the ack.
//   bclk -> clk : TX acknowledge toggle (tx_ack) when the frame is finished.
//   bclk -> clk : RX byte. rx_hold + rx_tog toggle; clk captures rx_hold on the edge.
//   bclk -> clk : RX error: separate err_tog toggle.
//   arst        : one reset synchronizer per domain (async assert, sync release).
//==============================================================================
`timescale 1ns/1ps

module rst_sync_hi (input logic clk, input logic arst, output logic rst);
    logic r1, r2;
    always_ff @(posedge clk or posedge arst)
        if (arst) begin r1 <= 1'b1; r2 <= 1'b1; end
        else      begin r1 <= 1'b0; r2 <= r1;   end
    assign rst = r2;
endmodule

module uart_2clk #(
    parameter int BCLK_FREQ  = 14_745_600,   // baud crystal: DIVISOR = 8 at 115200 x16
    parameter int BAUD_RATE  = 115_200,
    parameter int OVERSAMPLE = 16
)(
    input  logic       clk,            // system clock
    input  logic       bclk,           // baud / bit clock, asynchronous to clk
    input  logic       arst,           // asynchronous reset, active-high
    // ---- host side (clk) ----
    input  logic [7:0] data_in,
    input  logic       tx_start,       // accepted when !tx_busy
    output logic       tx_busy,
    output logic       tx_done,        // 1-clk pulse when the frame has been sent
    output logic [7:0] rx_data,
    output logic       rx_valid,       // 1-clk pulse: rx_data holds a new byte
    output logic       rx_error,       // 1-clk pulse: framing / false-start error
    // ---- serial side ----
    output logic       tx_serial_out,  // bclk domain
    input  logic       rx_serial_in    // asynchronous
);
    logic rst_c, rst_b;
    rst_sync_hi u_rs_c (.clk(clk),  .arst(arst), .rst(rst_c));
    rst_sync_hi u_rs_b (.clk(bclk), .arst(arst), .rst(rst_b));

    // ------------------------------------------------------------ clk: TX request
    logic       tx_req;
    logic [7:0] tx_hold;
    logic       ack_m, ack_s, ack_d;              // tx_ack synchronizer + edge flop
    assign tx_busy = tx_req ^ ack_s;              // request outstanding
    always_ff @(posedge clk or posedge rst_c) begin
        if (rst_c) begin
            tx_req <= 1'b0; tx_hold <= 8'h00;
        end else if (tx_start && !tx_busy) begin
            tx_hold <= data_in;
            tx_req  <= ~tx_req;
        end
    end

    // ------------------------------------------------------------ bclk: engines
    logic       req_m, req_s, req_d;              // tx_req synchronizer + edge flop
    logic       go;                               // start pulse into uart_tx
    logic [7:0] tx_byte;
    logic       tick, txe_done, txe_busy;
    logic [7:0] rxe_data;
    logic       rxe_done, rxe_err;
    /* verilator lint_off UNUSEDSIGNAL */
    logic       frame_err, start_err;
    /* verilator lint_on UNUSEDSIGNAL */
    logic       tx_ack, rx_tog, err_tog;
    logic [7:0] rx_hold;

    always_ff @(posedge bclk or posedge rst_b) begin
        if (rst_b) begin
            req_m <= 1'b0; req_s <= 1'b0; req_d <= 1'b0;
            go <= 1'b0; tx_byte <= 8'h00;
        end else begin
            req_m <= tx_req;
            req_s <= req_m;
            req_d <= req_s;
            go    <= req_s ^ req_d;
            if (req_s ^ req_d) tx_byte <= tx_hold;   // tx_hold stable since the toggle
        end
    end

    baud_gen #(.CLK_FREQ(BCLK_FREQ), .BAUD_RATE(BAUD_RATE), .OVERSAMPLE(OVERSAMPLE)) u_baud (
        .clk(bclk), .reset(rst_b), .tick(tick));

    uart_tx #(.OVERSAMPLE(OVERSAMPLE)) u_tx (
        .clk(bclk), .reset(rst_b), .tick(tick), .tx_start(go), .data_in(tx_byte),
        .tx_serial_out(tx_serial_out), .tx_done(txe_done), .tx_busy(txe_busy));

    uart_rx #(.OVERSAMPLE(OVERSAMPLE)) u_rx (
        .clk(bclk), .reset(rst_b), .tick(tick), .rx_serial_in(rx_serial_in),
        .rx_data(rxe_data), .rx_done(rxe_done), .error_flag(rxe_err),
        .frame_err(frame_err), .start_err(start_err));

    always_ff @(posedge bclk or posedge rst_b) begin
        if (rst_b) begin
            tx_ack <= 1'b0; rx_tog <= 1'b0; err_tog <= 1'b0; rx_hold <= 8'h00;
        end else begin
            if (txe_done) tx_ack <= ~tx_ack;
            if (rxe_done) begin rx_hold <= rxe_data; rx_tog <= ~rx_tog; end
            if (rxe_err)  err_tog <= ~err_tog;
        end
    end

    // ------------------------------------------------------------ clk: TX ack, RX
    logic rxt_m, rxt_s, rxt_d, err_m, err_s, err_d;
    always_ff @(posedge clk or posedge rst_c) begin
        if (rst_c) begin
            ack_m <= 1'b0; ack_s <= 1'b0; ack_d <= 1'b0;
            rxt_m <= 1'b0; rxt_s <= 1'b0; rxt_d <= 1'b0;
            err_m <= 1'b0; err_s <= 1'b0; err_d <= 1'b0;
            tx_done <= 1'b0; rx_valid <= 1'b0; rx_error <= 1'b0; rx_data <= 8'h00;
        end else begin
            ack_m <= tx_ack;  ack_s <= ack_m;  ack_d <= ack_s;
            rxt_m <= rx_tog;  rxt_s <= rxt_m;  rxt_d <= rxt_s;
            err_m <= err_tog; err_s <= err_m;  err_d <= err_s;
            tx_done  <= ack_s ^ ack_d;
            rx_valid <= rxt_s ^ rxt_d;
            rx_error <= err_s ^ err_d;
            if (rxt_s ^ rxt_d) rx_data <= rx_hold;    // rx_hold stable since the toggle
        end
    end
endmodule
