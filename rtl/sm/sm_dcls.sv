// -----------------------------------------------------------------------------
// sm_dcls.sv  --  building blocks of dual-core lockstep (DCLS)
//
// sm_delay    : N-cycle delay line (reset to 0). Used to feed the shadow core
//               the main core's inputs DELAY cycles late, and to delay the main
//               core's outputs so they line up with the shadow's.
// sm_dcls_cmp : compares the delayed main-core outputs with the shadow-core
//               outputs once the shadow has left reset.
//
// Time diversity (DELAY > 0) does not change single-fault coverage. It exists
// so that one common-cause transient (a clock glitch, a supply droop) hits the
// two cores in different pipeline states, which is the standard argument for
// delayed lockstep in automotive MCUs. See docs/safety-concept.md.
// -----------------------------------------------------------------------------
module sm_delay #(
    parameter int unsigned W     = 1,
    parameter int unsigned DELAY = 2
) (
    input  logic         clk,
    input  logic         rst_n,
    input  logic [W-1:0] din,
    output logic [W-1:0] dout
);
    logic [W-1:0] stage [DELAY];
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            for (int i = 0; i < DELAY; i++) stage[i] <= '0;
        end else begin
            stage[0] <= din;
            for (int i = 1; i < DELAY; i++) stage[i] <= stage[i-1];
        end
    end
    assign dout = stage[DELAY-1];
endmodule

module sm_dcls_cmp #(
    parameter int unsigned W     = 32,
    parameter int unsigned DELAY = 2
) (
    input  logic         clk,
    input  logic         rst_n,
    input  logic         shadow_rst_n,   // shadow core's (delayed) reset
    input  logic [W-1:0] main_out,
    input  logic [W-1:0] shadow_out,
    output logic         mismatch
);
    logic [W-1:0] main_dly;
    sm_delay #(.W(W), .DELAY(DELAY)) u_sm_dly_out (.clk, .rst_n, .din(main_out), .dout(main_dly));
    assign mismatch = shadow_rst_n && (main_dly != shadow_out);
endmodule
