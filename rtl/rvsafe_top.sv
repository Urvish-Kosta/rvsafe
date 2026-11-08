// -----------------------------------------------------------------------------
// rvsafe_top.sv  --  hardened core + memory interface, one netlist per config
//
// Parameters select the safety configuration (see docs/safety-concept.md):
//   RF_ECC   SEC-DED on the register file                        (in the core)
//   PIPE_PAR even parity on every pipeline register group        (in the core)
//   MEM_ECC  SEC-DED on instruction and data memory words
//   DCLS     a second (shadow) core runs DELAY cycles behind; its outputs are
//            compared with the delayed main-core outputs
//
// The memories themselves live in the testbench (fi/harness.cpp) and store
// 39-bit words. With MEM_ECC = 0 the upper 7 bits are written as 0 and ignored.
// Sub-word stores are merged here (read-modify-write within the store cycle),
// so the memory always receives a full word -- in every configuration, which
// keeps the baseline comparable.
//
// alarm[5:0] = {dcls, pipe_par, rf_ue, rf_ce, mem_ue, mem_ce}
// -----------------------------------------------------------------------------
module rvsafe_top #(
    parameter bit          RF_ECC   = 1'b0,
    parameter bit          PIPE_PAR = 1'b0,
    parameter bit          MEM_ECC  = 1'b0,
    parameter bit          DCLS     = 1'b0,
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
    // ---------------------------------------------------------- memory decode
    logic [31:0] instr, rword;
    logic        i_ce, i_ue, d_ce, d_ue;
    logic        c_dmem_re, c_dmem_we;
    logic [1:0]  c_dmem_size;
    logic [31:0] c_dmem_addr, c_dmem_wdata, c_imem_addr;

    generate
        if (MEM_ECC) begin : g_mecc
            sm_secded_dec u_sm_imem_dec (.code(imem_rdata), .data(instr), .ce(i_ce), .ue(i_ue));
            sm_secded_dec u_sm_dmem_dec (.code(dmem_rdata), .data(rword), .ce(d_ce), .ue(d_ue));
        end else begin : g_nomecc
            assign instr = imem_rdata[31:0];
            assign rword = dmem_rdata[31:0];
            assign {i_ce, i_ue, d_ce, d_ue} = 4'b0;
        end
    endgenerate

    // ---------------------------------------------------------- main core
    logic m_rf_ce, m_rf_ue, m_par;
    rvsafe_core #(.RF_ECC(RF_ECC), .PIPE_PAR(PIPE_PAR)) u_main (
        .clk, .rst_n, .cfg_bp_mode,
        .imem_addr(c_imem_addr), .imem_rdata(instr),
        .dmem_addr(c_dmem_addr), .dmem_re(c_dmem_re), .dmem_we(c_dmem_we),
        .dmem_size(c_dmem_size), .dmem_wdata(c_dmem_wdata), .dmem_rword(rword),
        .obs_rf_we, .obs_rf_rd, .obs_rf_wdata,
        .alarm_rf_ce(m_rf_ce), .alarm_rf_ue(m_rf_ue), .alarm_par(m_par),
        .dbg_retire(), .dbg_pc(), .dbg_instr()
    );

    assign imem_addr = c_imem_addr;
    assign dmem_addr = c_dmem_addr;
    assign dmem_we   = c_dmem_we;
    assign dmem_re   = c_dmem_re;

    // ---------------------------------------------------------- store merge
    logic [31:0] merged;
    always_comb begin
        merged = rword;
        unique case (c_dmem_size)
            2'b00:   merged[{c_dmem_addr[1:0], 3'b000} +: 8] = c_dmem_wdata[7:0];
            2'b01:   merged[{c_dmem_addr[1], 4'b0000} +: 16] = c_dmem_wdata[15:0];
            default: merged = c_dmem_wdata;
        endcase
    end
    generate
        if (MEM_ECC) begin : g_menc
            sm_secded_enc u_sm_dmem_enc (.data(merged), .code(dmem_wdata));
        end else begin : g_nomenc
            assign dmem_wdata = {7'd0, merged};
        end
    endgenerate

    // Memory alarms only count when the word is actually consumed: every fetch,
    // and a data word on a load or on the read half of a store's merge.
    logic mem_ce, mem_ue;
    assign mem_ce = i_ce || ((c_dmem_re || c_dmem_we) && d_ce);
    assign mem_ue = i_ue || ((c_dmem_re || c_dmem_we) && d_ue);

    // ---------------------------------------------------------- lockstep
    logic dcls_mismatch, s_rf_ce, s_rf_ue, s_par;
    generate
        if (DCLS) begin : g_dcls
            localparam int OW = 32 + 32 + 1 + 1 + 2 + 32 + 1 + 5 + 32;
            logic [31:0] s_instr, s_rword;
            logic        s_rst_n;
            logic [OW-1:0] main_out, shadow_out;

            sm_delay #(.W(64), .DELAY(DELAY)) u_sm_dly_in
                (.clk, .rst_n, .din({instr, rword}), .dout({s_instr, s_rword}));
            sm_delay #(.W(1), .DELAY(DELAY)) u_sm_dly_rst
                (.clk, .rst_n, .din(1'b1), .dout(s_rst_n));

            logic [31:0] s_imem_addr, s_dmem_addr, s_dmem_wdata, s_rf_wdata;
            logic        s_dmem_re, s_dmem_we, s_rf_we;
            logic [1:0]  s_dmem_size;
            logic [4:0]  s_rf_rd;
            rvsafe_core #(.RF_ECC(RF_ECC), .PIPE_PAR(PIPE_PAR)) u_sm_shadow (
                .clk, .rst_n(s_rst_n), .cfg_bp_mode,
                .imem_addr(s_imem_addr), .imem_rdata(s_instr),
                .dmem_addr(s_dmem_addr), .dmem_re(s_dmem_re), .dmem_we(s_dmem_we),
                .dmem_size(s_dmem_size), .dmem_wdata(s_dmem_wdata), .dmem_rword(s_rword),
                .obs_rf_we(s_rf_we), .obs_rf_rd(s_rf_rd), .obs_rf_wdata(s_rf_wdata),
                .alarm_rf_ce(s_rf_ce), .alarm_rf_ue(s_rf_ue), .alarm_par(s_par),
                .dbg_retire(), .dbg_pc(), .dbg_instr()
            );
            assign main_out   = {c_imem_addr, c_dmem_addr, c_dmem_re, c_dmem_we, c_dmem_size,
                                 c_dmem_wdata, obs_rf_we, obs_rf_rd, obs_rf_wdata};
            assign shadow_out = {s_imem_addr, s_dmem_addr, s_dmem_re, s_dmem_we, s_dmem_size,
                                 s_dmem_wdata, s_rf_we, s_rf_rd, s_rf_wdata};
            sm_dcls_cmp #(.W(OW), .DELAY(DELAY)) u_sm_dcls_cmp (
                .clk, .rst_n, .shadow_rst_n(s_rst_n),
                .main_out, .shadow_out, .mismatch(dcls_mismatch)
            );
        end else begin : g_nodcls
            assign {dcls_mismatch, s_rf_ce, s_rf_ue, s_par} = 4'b0;
        end
    endgenerate

    assign alarm = {dcls_mismatch, m_par | s_par, m_rf_ue | s_rf_ue, m_rf_ce | s_rf_ce,
                    mem_ue, mem_ce};
endmodule
