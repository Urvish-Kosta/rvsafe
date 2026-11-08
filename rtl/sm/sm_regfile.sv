// -----------------------------------------------------------------------------
// sm_regfile.sv  --  32x32 register file, optionally SEC-DED protected
//
// Drop-in for the upstream regfile (same timing: synchronous write, combinational
// read, x0 hardwired to zero) with two extra alarm outputs.
//
//   ECC = 0 : plain 32-bit storage, identical behaviour to upstream regfile.sv.
//   ECC = 1 : each word is stored as a 39-bit Hsiao codeword. Both read ports
//             decode and correct single-bit errors on the fly and raise ce;
//             double-bit errors raise ue. There is no scrubbing: a corrected
//             word stays wrong in storage until the register is rewritten, so
//             a second upset in the same word becomes uncorrectable (documented
//             limitation, see docs/safety-concept.md).
//
// Alarms are not gated by "operand actually used": the ID stage reads rs1/rs2
// from the instruction fields every cycle, so a latent storage error may be
// reported by an instruction that does not consume it. That is conservative
// (it can only add detections of otherwise-masked faults, never hide one).
// -----------------------------------------------------------------------------
module sm_regfile #(
    parameter bit ECC = 1'b0
) (
    input  logic        clk,
    input  logic        we,
    input  logic [4:0]  rs1_addr,
    input  logic [4:0]  rs2_addr,
    input  logic [4:0]  rd_addr,
    input  logic [31:0] rd_data,
    output logic [31:0] rs1_data,
    output logic [31:0] rs2_data,
    output logic        alarm_ce,
    output logic        alarm_ue
);
    localparam int W = ECC ? 39 : 32;

    logic [W-1:0] regs [32];
    logic [W-1:0] wword, r1, r2;

    initial begin
        for (int i = 0; i < 32; i++) regs[i] = '0;   // codeword of 0 is all-zero
    end

    generate
        if (ECC) begin : g_ecc
            logic ce1, ue1, ce2, ue2;
            logic [31:0] d1, d2;
            sm_secded_enc u_sm_rf_enc  (.data(rd_data), .code(wword));
            sm_secded_dec u_sm_rf_dec1 (.code(r1), .data(d1), .ce(ce1), .ue(ue1));
            sm_secded_dec u_sm_rf_dec2 (.code(r2), .data(d2), .ce(ce2), .ue(ue2));
            assign rs1_data = (rs1_addr == 5'd0) ? 32'd0 : d1;
            assign rs2_data = (rs2_addr == 5'd0) ? 32'd0 : d2;
            assign alarm_ce = ((rs1_addr != 5'd0) && ce1) || ((rs2_addr != 5'd0) && ce2);
            assign alarm_ue = ((rs1_addr != 5'd0) && ue1) || ((rs2_addr != 5'd0) && ue2);
        end else begin : g_plain
            assign wword    = rd_data;
            assign rs1_data = (rs1_addr == 5'd0) ? 32'd0 : r1;
            assign rs2_data = (rs2_addr == 5'd0) ? 32'd0 : r2;
            assign alarm_ce = 1'b0;
            assign alarm_ue = 1'b0;
        end
    endgenerate

    always_ff @(posedge clk) begin
        if (we && rd_addr != 5'd0)
            regs[rd_addr] <= wword;
    end

    assign r1 = regs[rs1_addr];
    assign r2 = regs[rs2_addr];
endmodule
