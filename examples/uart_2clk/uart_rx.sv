//==============================================================================
// File        : uart_rx.sv
// Project     : UART Transmitter / Receiver / Full-Duplex System (EL-409 OEL)
// Description : UART receiver, 8-N-1, 16x oversampling with majority voting.
//
//   Robustness features
//   * 2-flip-flop synchronizer on rx_serial_in (input is asynchronous to clk,
//     prevents metastability from reaching the FSM).
//   * 16x oversampling: falling edge of the start bit is found within 1/16 bit.
//   * Each bit is sampled THREE times (ticks 7, 8, 9 of 16 = bit centre) and a
//     2-out-of-3 majority vote decides the value -> a short noise spike that
//     corrupts one sample is rejected.
//   * False-start rejection: if the start bit is not still low at its centre,
//     the event is treated as a glitch (sampling error), not a frame.
//   * Framing error: if the stop bit is sampled low, the byte is discarded,
//     error_flag pulses, and the receiver waits for the line to return high
//     (WAIT_IDLE) so a long low / break cannot be mistaken for a new start bit.
//   * Returns to IDLE at the CENTRE of the stop bit, which tolerates a
//     transmitter that is slightly faster than the receiver.
//
//   Outputs
//   * rx_done    : 1-clock pulse, rx_data holds a VALID new byte.
//   * error_flag : 1-clock pulse, framing error OR false-start (sampling) error.
//                  rx_done and error_flag are never high together.
//==============================================================================
`timescale 1ns/1ps

module uart_rx #(
    parameter int OVERSAMPLE = 16
)(
    input  logic       clk,
    input  logic       reset,          // asynchronous, active-high
    input  logic       tick,           // OVERSAMPLE x baud tick from baud_gen
    input  logic       rx_serial_in,   // asynchronous serial input
    output logic [7:0] rx_data,        // received byte (valid when rx_done)
    output logic       rx_done,        // 1-clock pulse: good byte received
    output logic       error_flag,     // 1-clock pulse: framing / sampling error
    output logic       frame_err,      // debug: 1-clock pulse, bad stop bit
    output logic       start_err       // debug: 1-clock pulse, false start
);
    typedef enum logic [2:0] {IDLE, START, DATA, STOP, WAIT_IDLE} rx_state_e;

    localparam int TCW = $clog2(OVERSAMPLE);
    // Three sample points around the bit centre (7/16, 8/16, 9/16 of the bit).
    // tick_cnt==k occurs (k+1) ticks after the start-bit edge was detected.
    localparam int S1  = OVERSAMPLE/2 - 2;   // 6
    localparam int S2  = OVERSAMPLE/2 - 1;   // 7
    localparam int S3  = OVERSAMPLE/2;       // 8  (decision point)

    rx_state_e      state;
    logic [TCW-1:0] tick_cnt;
    logic [2:0]     bit_idx;
    logic [7:0]     shreg;             // serial-to-parallel shift register
    logic [1:0]     samp;              // first two of the three samples
    logic           rx_meta, rx_s;     // 2-FF synchronizer

    //--------------------------------------------------------------------------
    // 2-FF synchronizer (reset to idle level '1')
    //--------------------------------------------------------------------------
    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            rx_meta <= 1'b1;
            rx_s    <= 1'b1;
        end else begin
            rx_meta <= rx_serial_in;
            rx_s    <= rx_meta;
        end
    end

    // 2-out-of-3 majority vote (third sample is the current synchronized value)
    wire vote    = (samp[0] & samp[1]) | (samp[0] & rx_s) | (samp[1] & rx_s);
    wire bit_end = tick && (tick_cnt == TCW'(OVERSAMPLE - 1));
    wire decide  = tick && (tick_cnt == TCW'(S3));

    //--------------------------------------------------------------------------
    // Receiver FSM
    //--------------------------------------------------------------------------
    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state      <= IDLE;
            tick_cnt   <= '0;
            bit_idx    <= '0;
            shreg      <= '0;
            samp       <= '0;
            rx_data    <= '0;
            rx_done    <= 1'b0;
            error_flag <= 1'b0;
            frame_err  <= 1'b0;
            start_err  <= 1'b0;
        end else begin
            rx_done    <= 1'b0;        // default: single-clock pulses
            error_flag <= 1'b0;
            frame_err  <= 1'b0;
            start_err  <= 1'b0;

            // oversampling counter + sample capture while inside a frame
            if (tick && (state == START || state == DATA || state == STOP)) begin
                tick_cnt <= bit_end ? '0 : tick_cnt + 1'b1;
                if (tick_cnt == TCW'(S1)) samp[0] <= rx_s;
                if (tick_cnt == TCW'(S2)) samp[1] <= rx_s;
            end

            unique case (state)
                //--------------------------------------------------------------
                IDLE: begin
                    if (tick && !rx_s) begin    // possible start-bit edge
                        tick_cnt <= '0;
                        state    <= START;
                    end
                end
                //--------------------------------------------------------------
                START: begin
                    if (decide && vote) begin   // line high at centre -> glitch
                        error_flag <= 1'b1;
                        start_err  <= 1'b1;
                        state      <= IDLE;
                    end else if (bit_end) begin
                        bit_idx <= '0;
                        state   <= DATA;
                    end
                end
                //--------------------------------------------------------------
                DATA: begin
                    if (decide)
                        shreg <= {vote, shreg[7:1]};     // LSB first
                    if (bit_end) begin
                        if (bit_idx == 3'd7) state <= STOP;
                        else                 bit_idx <= bit_idx + 1'b1;
                    end
                end
                //--------------------------------------------------------------
                STOP: begin
                    if (decide) begin
                        if (vote) begin                  // valid stop bit
                            rx_data <= shreg;
                            rx_done <= 1'b1;
                            state   <= IDLE;
                        end else begin                   // framing error
                            error_flag <= 1'b1;
                            frame_err  <= 1'b1;
                            state      <= WAIT_IDLE;
                        end
                    end
                end
                //--------------------------------------------------------------
                WAIT_IDLE: begin                         // wait for line high
                    if (rx_s) state <= IDLE;
                end
                //--------------------------------------------------------------
                default: state <= IDLE;
            endcase
        end
    end

endmodule
