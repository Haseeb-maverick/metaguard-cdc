//==============================================================================
// File        : uart_tx.sv
// Project     : UART Transmitter / Receiver / Full-Duplex System (EL-409 OEL)
// Description : UART transmitter, 8-N-1 frame (1 start, 8 data LSB-first,
//               no parity, 1 stop).
//
//   Frame on tx_serial_out:
//      idle(1) | start(0) | D0 D1 D2 D3 D4 D5 D6 D7 | stop(1) | idle(1)
//
//   Design choices
//   * Parallel-to-serial conversion with a right-shift register (LSB first).
//   * tx_serial_out is driven straight from a flip-flop -> no glitches on line.
//   * A SYNC state waits for the next baud tick before the start bit, so every
//     bit (including the start bit) is exactly OVERSAMPLE ticks long.
//   * data_in is latched when tx_start is accepted, so the user may change
//     data_in immediately afterwards.
//   * tx_start is ignored while a frame is in progress (tx_busy = 1).
//   * tx_done is a one-clock pulse at the end of the stop bit.
//==============================================================================
`timescale 1ns/1ps

module uart_tx #(
    parameter int OVERSAMPLE = 16
)(
    input  logic       clk,
    input  logic       reset,          // asynchronous, active-high
    input  logic       tick,           // OVERSAMPLE x baud tick from baud_gen
    input  logic       tx_start,       // request to send data_in
    input  logic [7:0] data_in,        // parallel byte to send
    output logic       tx_serial_out,  // serial line (idle high)
    output logic       tx_done,        // 1-clock pulse: frame finished
    output logic       tx_busy         // high while a frame is in progress
);
    typedef enum logic [2:0] {IDLE, SYNC, START, DATA, STOP} tx_state_e;

    localparam int TCW = $clog2(OVERSAMPLE);

    tx_state_e      state;
    logic [TCW-1:0] tick_cnt;          // ticks inside current bit (0..15)
    logic [2:0]     bit_idx;           // which data bit is on the line (0..7)
    logic [7:0]     shreg;             // parallel-to-serial shift register

    wire bit_end = tick && (tick_cnt == TCW'(OVERSAMPLE - 1));

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state         <= IDLE;
            tick_cnt      <= '0;
            bit_idx       <= '0;
            shreg         <= '0;
            tx_serial_out <= 1'b1;     // line idles high
            tx_done       <= 1'b0;
            tx_busy       <= 1'b0;
        end else begin
            tx_done <= 1'b0;           // default: pulse lasts one clock

            // tick counter runs only while a bit is being sent
            if (tick && (state == START || state == DATA || state == STOP))
                tick_cnt <= bit_end ? '0 : tick_cnt + 1'b1;

            unique case (state)
                //--------------------------------------------------------------
                IDLE: begin
                    tx_serial_out <= 1'b1;
                    if (tx_start) begin
                        shreg   <= data_in;     // latch the byte
                        tx_busy <= 1'b1;
                        state   <= SYNC;
                    end
                end
                //--------------------------------------------------------------
                SYNC: begin                     // align start bit to a tick
                    if (tick) begin
                        tx_serial_out <= 1'b0;  // START bit
                        tick_cnt      <= '0;
                        state         <= START;
                    end
                end
                //--------------------------------------------------------------
                START: begin
                    if (bit_end) begin
                        tx_serial_out <= shreg[0];   // D0 (LSB first)
                        bit_idx       <= '0;
                        state         <= DATA;
                    end
                end
                //--------------------------------------------------------------
                DATA: begin
                    if (bit_end) begin
                        if (bit_idx == 3'd7) begin
                            tx_serial_out <= 1'b1;   // STOP bit
                            state         <= STOP;
                        end else begin
                            tx_serial_out <= shreg[1];
                            shreg         <= shreg >> 1;
                            bit_idx       <= bit_idx + 1'b1;
                        end
                    end
                end
                //--------------------------------------------------------------
                STOP: begin
                    if (bit_end) begin
                        tx_done <= 1'b1;
                        tx_busy <= 1'b0;
                        state   <= IDLE;
                    end
                end
                //--------------------------------------------------------------
                default: state <= IDLE;
            endcase
        end
    end

endmodule
