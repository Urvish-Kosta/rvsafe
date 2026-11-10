// -----------------------------------------------------------------------------
// rvsafe_top_e2e.sv  --  lockstep with the memory interface INSIDE the sphere
//
// v1.0 (rvsafe_top, DCLS=1) decoded each memory word once and fed the same
// decoded value to both cores; the store-merge and ECC encoder also existed
// once. The exhaustive boundary campaign (fi/boundary_campaign.py) showed the
// consequence: a fault in that shared logic gives both cores the same wrong
// value, the comparator sees nothing, and the fault is residual.
//
// This top closes that gap ("end-to-end ECC" into each lockstep lane):
//   * the shadow core receives the RAW 39-bit codewords (delayed) and decodes
//     them with its own SEC-DED decoders;
//   * the shadow computes its own store merge and ECC encoding;
//   * the comparator checks the main lane's ENCODED store word (what actually
//     goes to memory) against the shadow's, plus addresses, strobes and the
//     register-file write port.
// What remains single-instance: the memory arrays (ECC-protected), the
// top-level ports, and the alarm OR (see docs/safety-concept.md).
//
// Same ports and alarm vector as rvsafe_top. Kept as a separate module so the
// five v1.0 configurations synthesise to bit-identical netlists and their
// committed campaign results stay reproducible.
// alarm[5:0] = {dcls, pipe_par, rf_ue, rf_ce, mem_ue, mem_ce}
// -----------------------------------------------------------------------------
module rvsafe_top_e2e #(
    parameter bit          RF_ECC   = 1'b0,
    parameter bit          PIPE_PAR = 1'b0,
    parameter int unsigned DELAY    = 2
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [1:0]  cfg_bp_mode,
    output logic [31:0] imem_addr,
    input  logic [38:0] imem_rdata,
    output logic [31:0] dmem_addr,
    output logic        dmem_re,
    output logic        dmem_we,
    output logic [38:0] dmem_wdata,
    input  logic [38:0] dmem_rdata,
    output logic        obs_rf_we,
    output logic [4:0]  obs_rf_rd,
    output logic [31:0] obs_rf_wdata,
    output logic [5:0]  alarm
);
    // ============================================================ main lane
    logic [31:0] m_instr, m_rword, m_dmem_addr, m_dmem_wdata, m_imem_addr;
    logic        m_i_ce, m_i_ue, m_d_ce, m_d_ue;
    logic        m_dmem_re, m_dmem_we, m_rf_ce, m_rf_ue, m_par;
    logic [1:0]  m_dmem_size;
    logic [38:0] m_wcode;

    sm_secded_dec u_sm_imem_dec (.code(imem_rdata), .data(m_instr), .ce(m_i_ce), .ue(m_i_ue));
    sm_secded_dec u_sm_dmem_dec (.code(dmem_rdata), .data(m_rword), .ce(m_d_ce), .ue(m_d_ue));

    rvsafe_core #(.RF_ECC(RF_ECC), .PIPE_PAR(PIPE_PAR)) u_main (
        .clk, .rst_n, .cfg_bp_mode,
        .imem_addr(m_imem_addr), .imem_rdata(m_instr),
        .dmem_addr(m_dmem_addr), .dmem_re(m_dmem_re), .dmem_we(m_dmem_we),
        .dmem_size(m_dmem_size), .dmem_wdata(m_dmem_wdata), .dmem_rword(m_rword),
        .obs_rf_we, .obs_rf_rd, .obs_rf_wdata,
        .alarm_rf_ce(m_rf_ce), .alarm_rf_ue(m_rf_ue), .alarm_par(m_par),
        .dbg_retire(), .dbg_pc(), .dbg_instr()
    );

    logic [31:0] m_merged;
    always_comb begin
        m_merged = m_rword;
        unique case (m_dmem_size)
            2'b00:   m_merged[{m_dmem_addr[1:0], 3'b000} +: 8] = m_dmem_wdata[7:0];
            2'b01:   m_merged[{m_dmem_addr[1], 4'b0000} +: 16] = m_dmem_wdata[15:0];
            default: m_merged = m_dmem_wdata;
        endcase
    end
    sm_secded_enc u_sm_dmem_enc (.data(m_merged), .code(m_wcode));

    assign imem_addr  = m_imem_addr;
    assign dmem_addr  = m_dmem_addr;
    assign dmem_we    = m_dmem_we;
    assign dmem_re    = m_dmem_re;
    assign dmem_wdata = m_wcode;

    // ============================================================ shadow lane
    logic [38:0] s_icode, s_dcode, s_wcode;
    logic [31:0] s_instr, s_rword, s_imem_addr, s_dmem_addr, s_dmem_wdata, s_rf_wdata;
    logic        s_i_ce, s_i_ue, s_d_ce, s_d_ue, s_rst_n;
    logic        s_dmem_re, s_dmem_we, s_rf_we, s_rf_ce, s_rf_ue, s_par;
    logic [1:0]  s_dmem_size;
    logic [4:0]  s_rf_rd;

    sm_delay #(.W(78), .DELAY(DELAY)) u_sm_dly_raw
        (.clk, .rst_n, .din({imem_rdata, dmem_rdata}), .dout({s_icode, s_dcode}));
    sm_delay #(.W(1), .DELAY(DELAY)) u_sm_dly_rst
        (.clk, .rst_n, .din(1'b1), .dout(s_rst_n));

    sm_secded_dec u_sm_s_imem_dec (.code(s_icode), .data(s_instr), .ce(s_i_ce), .ue(s_i_ue));
    sm_secded_dec u_sm_s_dmem_dec (.code(s_dcode), .data(s_rword), .ce(s_d_ce), .ue(s_d_ue));

    rvsafe_core #(.RF_ECC(RF_ECC), .PIPE_PAR(PIPE_PAR)) u_sm_shadow (
        .clk, .rst_n(s_rst_n), .cfg_bp_mode,
        .imem_addr(s_imem_addr), .imem_rdata(s_instr),
        .dmem_addr(s_dmem_addr), .dmem_re(s_dmem_re), .dmem_we(s_dmem_we),
        .dmem_size(s_dmem_size), .dmem_wdata(s_dmem_wdata), .dmem_rword(s_rword),
        .obs_rf_we(s_rf_we), .obs_rf_rd(s_rf_rd), .obs_rf_wdata(s_rf_wdata),
        .alarm_rf_ce(s_rf_ce), .alarm_rf_ue(s_rf_ue), .alarm_par(s_par),
        .dbg_retire(), .dbg_pc(), .dbg_instr()
    );

    logic [31:0] s_merged;
    always_comb begin
        s_merged = s_rword;
        unique case (s_dmem_size)
            2'b00:   s_merged[{s_dmem_addr[1:0], 3'b000} +: 8] = s_dmem_wdata[7:0];
            2'b01:   s_merged[{s_dmem_addr[1], 4'b0000} +: 16] = s_dmem_wdata[15:0];
            default: s_merged = s_dmem_wdata;
        endcase
    end
    sm_secded_enc u_sm_s_dmem_enc (.data(s_merged), .code(s_wcode));

    // ============================================================ compare
    localparam int OW = 32 + 32 + 1 + 1 + 39 + 1 + 5 + 32;
    logic dcls_mismatch;
    sm_dcls_cmp #(.W(OW), .DELAY(DELAY)) u_sm_dcls_cmp (
        .clk, .rst_n, .shadow_rst_n(s_rst_n),
        .main_out  ({m_imem_addr, m_dmem_addr, m_dmem_re, m_dmem_we, m_wcode,
                     obs_rf_we, obs_rf_rd, obs_rf_wdata}),
        .shadow_out({s_imem_addr, s_dmem_addr, s_dmem_re, s_dmem_we, s_wcode,
                     s_rf_we, s_rf_rd, s_rf_wdata}),
        .mismatch(dcls_mismatch)
    );

    // Memory alarms: every fetch; a data word only when consumed (load or the
    // read half of a store merge). Both lanes report.
    logic mem_ce, mem_ue;
    assign mem_ce = m_i_ce || s_i_ce || ((m_dmem_re || m_dmem_we) && m_d_ce) ||
                    ((s_dmem_re || s_dmem_we) && s_d_ce);
    assign mem_ue = m_i_ue || s_i_ue || ((m_dmem_re || m_dmem_we) && m_d_ue) ||
                    ((s_dmem_re || s_dmem_we) && s_d_ue);

    assign alarm = {dcls_mismatch, m_par | s_par, m_rf_ue | s_rf_ue, m_rf_ce | s_rf_ce,
                    mem_ue, mem_ce};
endmodule
