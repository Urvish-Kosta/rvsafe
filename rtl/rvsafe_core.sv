// -----------------------------------------------------------------------------
// rvsafe_core.sv  --  RV32IM 5-stage pipeline with optional safety mechanisms
//
// Derived from upstream core/rtl/core/core_pipe.sv (riscv-rv32im-core v1.0.0).
// Every change against upstream is listed in docs/core-changes.md; the short
// version:
//   1. Memories are external ports (imem_*/dmem_*) instead of instantiated
//      inside the core, so the netlist under fault injection contains only
//      logic and the memories can carry their own ECC (rvsafe_top).
//   2. Pipeline registers are written as explicit next-state logic (*_d) plus
//      a plain flop. Upstream wrote ID/EX and EX/MEM as
//          always_ff @(posedge clk or negedge rst_n) if (!rst_n || redirect ...)
//      which simulates correctly but is not synthesisable (Yosys: "Multiple
//      edge sensitive events"). The behaviour is unchanged; equivalence is
//      checked by tests/equiv (identical architectural write streams on every
//      upstream test and benchmark).
//   3. Optional safety mechanisms, selected by parameters:
//        RF_ECC   : SEC-DED on the register file          (sm_regfile)
//        PIPE_PAR : one even-parity bit per pipeline group (sm_parity)
//      With both parameters 0 the core is functionally identical to upstream.
//   4. Architectural observation ports (obs_rf_*) expose the register-file
//      write port; the fault classifier compares these against a golden run.
// -----------------------------------------------------------------------------
module rvsafe_core import riscv_pkg::*; import rvsafe_pkg::*; #(
    parameter bit RF_ECC   = 1'b0,
    parameter bit PIPE_PAR = 1'b0
) (
    input  logic            clk,
    input  logic            rst_n,
    input  logic [1:0]      cfg_bp_mode,   // 0 off, 1 bimodal, 2 gshare
    // instruction memory (combinational read)
    output logic [XLEN-1:0] imem_addr,
    input  logic [31:0]     imem_rdata,
    // data memory (combinational read, write at posedge)
    output logic [XLEN-1:0] dmem_addr,
    output logic            dmem_re,       // a load is in MEM this cycle
    output logic            dmem_we,
    output logic [1:0]      dmem_size,     // 00 byte, 01 half, 10 word
    output logic [XLEN-1:0] dmem_wdata,
    input  logic [XLEN-1:0] dmem_rword,
    // architectural observation: register-file write port
    output logic            obs_rf_we,
    output logic [4:0]      obs_rf_rd,
    output logic [XLEN-1:0] obs_rf_wdata,
    // safety-mechanism alarms (combinational)
    output logic            alarm_rf_ce,
    output logic            alarm_rf_ue,
    output logic            alarm_par,
    // retire trace (debug only; left unconnected in the fault-injection netlist)
    output logic            dbg_retire,
    output logic [XLEN-1:0] dbg_pc,
    output logic [31:0]     dbg_instr
);
    logic            wb_reg_write;
    logic [4:0]      wb_rd;
    logic [XLEN-1:0] wb_data;
    logic            redirect;
    logic [XLEN-1:0] redirect_pc;
    logic            stall, load_use_stall, mdu_stall;

    ifid_t  ifid,  ifid_d;
    idex_t  idex,  idex_d;
    exmem_t exmem, exmem_d;
    memwb_t memwb, memwb_d;

    // ========================================================= IF
    logic [XLEN-1:0] pc_if, pc_if_d, pc_plus4_if, pred_npc_if;
    logic [31:0]     instr_if;
    logic            bp_pred_taken;
    logic [XLEN-1:0] bp_pred_target;
    logic [7:0]      bp_pred_pidx;

    assign pc_plus4_if = pc_if + 32'd4;
    assign pred_npc_if = bp_pred_taken ? bp_pred_target : pc_plus4_if;

    always_comb begin
        pc_if_d = pc_if;
        if (redirect)    pc_if_d = redirect_pc;   // mispredict recovery wins
        else if (!stall) pc_if_d = pred_npc_if;   // follow the prediction
    end
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) pc_if <= RESET_PC; else pc_if <= pc_if_d;

    assign imem_addr = pc_if;
    assign instr_if  = imem_rdata;

    // IF/ID
    always_comb begin
        ifid_d = ifid;
        if (redirect) begin                    // flush the wrong-path fetch
            ifid_d.pc    = RESET_PC;
            ifid_d.instr = 32'h0000_0013;
            ifid_d.valid = 1'b0;
        end else if (!stall) begin
            ifid_d.pc       = pc_if;
            ifid_d.instr    = instr_if;
            ifid_d.valid    = 1'b1;
            ifid_d.pred_npc = pred_npc_if;
            ifid_d.pidx     = bp_pred_pidx;
        end
    end
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) ifid <= IFID_RST; else ifid <= ifid_d;

    // ========================================================= ID
    logic [6:0] id_opcode, id_funct7;
    logic [2:0] id_funct3;
    logic [4:0] id_rs1, id_rs2, id_rd;
    assign id_opcode = ifid.instr[6:0];
    assign id_funct3 = ifid.instr[14:12];
    assign id_funct7 = ifid.instr[31:25];
    assign id_rs1    = ifid.instr[19:15];
    assign id_rs2    = ifid.instr[24:20];
    assign id_rd     = ifid.instr[11:7];

    logic       id_reg_write, id_alu_src_imm, id_alu_a_pc, id_mem_write;
    logic       id_is_branch, id_is_jal, id_is_jalr, id_is_mdu, id_is_csr;
    alu_op_e    id_alu_op;
    imm_sel_e   id_imm_sel;
    wb_sel_e    id_wb_sel;

    control u_ctrl (
        .opcode(id_opcode), .funct3(id_funct3), .funct7(id_funct7),
        .reg_write(id_reg_write), .alu_src_imm(id_alu_src_imm), .alu_a_pc(id_alu_a_pc),
        .alu_op(id_alu_op), .imm_sel(id_imm_sel), .mem_write(id_mem_write),
        .wb_sel(id_wb_sel), .is_branch(id_is_branch), .is_jal(id_is_jal), .is_jalr(id_is_jalr),
        .is_mdu(id_is_mdu), .is_csr(id_is_csr)
    );

    logic [XLEN-1:0] id_rs1d_raw, id_rs2d_raw, id_rs1d, id_rs2d;
    sm_regfile #(.ECC(RF_ECC)) u_rf (
        .clk(clk), .we(wb_reg_write),
        .rs1_addr(id_rs1), .rs2_addr(id_rs2), .rd_addr(wb_rd),
        .rd_data(wb_data), .rs1_data(id_rs1d_raw), .rs2_data(id_rs2d_raw),
        .alarm_ce(alarm_rf_ce), .alarm_ue(alarm_rf_ue)
    );

    // WB -> ID bypass (regfile is sync-write / comb-read)
    assign id_rs1d = (wb_reg_write && wb_rd != 5'd0 && wb_rd == id_rs1) ? wb_data : id_rs1d_raw;
    assign id_rs2d = (wb_reg_write && wb_rd != 5'd0 && wb_rd == id_rs2) ? wb_data : id_rs2d_raw;

    logic [XLEN-1:0] id_imm;
    imm_gen u_immgen (.instr(ifid.instr), .sel(id_imm_sel), .imm(id_imm));

    // ID/EX: bubble on a control flush or load-use stall; hold during an MDU
    // stall (the M instruction must stay in EX). pidx is not bubbled (upstream).
    always_comb begin
        idex_d = idex;
        if (redirect || load_use_stall) begin
            idex_d      = IDEX_RST;
            idex_d.pidx = idex.pidx;
        end else if (!mdu_stall) begin
            idex_d.reg_write   = id_reg_write;   idex_d.mem_write = id_mem_write;
            idex_d.is_branch   = id_is_branch;   idex_d.is_jal    = id_is_jal;
            idex_d.is_jalr     = id_is_jalr;
            idex_d.alu_src_imm = id_alu_src_imm; idex_d.alu_a_pc  = id_alu_a_pc;
            idex_d.alu_op      = id_alu_op;      idex_d.wb_sel    = id_wb_sel;
            idex_d.pc          = ifid.pc;
            idex_d.rs1d        = id_rs1d;        idex_d.rs2d      = id_rs2d;
            idex_d.imm         = id_imm;
            idex_d.rs1         = id_rs1;         idex_d.rs2       = id_rs2;
            idex_d.rd          = id_rd;          idex_d.funct3    = id_funct3;
            idex_d.valid       = ifid.valid;
            idex_d.is_mdu      = id_is_mdu;      idex_d.is_csr    = id_is_csr;
            idex_d.csr_addr    = ifid.instr[31:20];
            idex_d.pred_npc    = ifid.pred_npc;
            idex_d.pidx        = ifid.pidx;
        end
    end
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) idex <= IDEX_RST; else idex <= idex_d;

    // ========================================================= EX
    logic [XLEN-1:0] exmem_fwd_val;
    logic            exmem_fwd_ok;
    logic [XLEN-1:0] ex_rs1_fwd, ex_rs2_fwd;

    always_comb begin
        ex_rs1_fwd = idex.rs1d;
        if (idex.rs1 != 5'd0) begin
            if (exmem_fwd_ok && exmem.rd == idex.rs1)          ex_rs1_fwd = exmem_fwd_val;
            else if (memwb.reg_write && memwb.rd == idex.rs1)  ex_rs1_fwd = memwb.data;
        end
        ex_rs2_fwd = idex.rs2d;
        if (idex.rs2 != 5'd0) begin
            if (exmem_fwd_ok && exmem.rd == idex.rs2)          ex_rs2_fwd = exmem_fwd_val;
            else if (memwb.reg_write && memwb.rd == idex.rs2)  ex_rs2_fwd = memwb.data;
        end
    end

    logic [XLEN-1:0] ex_alu_a, ex_alu_b, ex_alu_y, ex_pc4, ex_result;
    assign ex_alu_a = idex.alu_a_pc    ? idex.pc  : ex_rs1_fwd;
    assign ex_alu_b = idex.alu_src_imm ? idex.imm : ex_rs2_fwd;
    assign ex_pc4   = idex.pc + 32'd4;

    alu u_alu (.op(idex.alu_op), .a(ex_alu_a), .b(ex_alu_b), .y(ex_alu_y));

    logic        mdu_busy, mdu_done, mdu_start;
    logic [31:0] mdu_result;
    assign mdu_start = idex.is_mdu && !mdu_busy && !mdu_done;
    mdu u_mdu (
        .clk, .rst_n, .start(mdu_start), .op(mdu_op_e'(idex.funct3)),
        .a(ex_rs1_fwd), .b(ex_rs2_fwd),
        .busy(mdu_busy), .done(mdu_done), .result(mdu_result)
    );
    assign mdu_stall = idex.is_mdu && !mdu_done;

    logic [XLEN-1:0] csr_rdata;
    assign ex_result = idex.is_mdu ? mdu_result
                     : idex.is_csr ? csr_rdata
                     :               ex_alu_y;

    logic ex_eq, ex_lts, ex_ltu, ex_branch_taken;
    assign ex_eq  = (ex_rs1_fwd == ex_rs2_fwd);
    assign ex_lts = ($signed(ex_rs1_fwd) < $signed(ex_rs2_fwd));
    assign ex_ltu = (ex_rs1_fwd < ex_rs2_fwd);

    always_comb begin
        ex_branch_taken = 1'b0;
        if (idex.is_branch) begin
            unique case (idex.funct3)
                F3_BEQ:  ex_branch_taken = ex_eq;
                F3_BNE:  ex_branch_taken = !ex_eq;
                F3_BLT:  ex_branch_taken = ex_lts;
                F3_BGE:  ex_branch_taken = !ex_lts;
                F3_BLTU: ex_branch_taken = ex_ltu;
                F3_BGEU: ex_branch_taken = !ex_ltu;
                default: ex_branch_taken = 1'b0;
            endcase
        end
    end

    logic [XLEN-1:0] ex_actual_npc, ex_taken_target;
    always_comb begin
        ex_taken_target = idex.pc + idex.imm;
        if (idex.is_jalr) ex_taken_target = (ex_rs1_fwd + idex.imm) & ~32'h1;
        if (idex.is_jal || idex.is_jalr || (idex.is_branch && ex_branch_taken))
            ex_actual_npc = ex_taken_target;
        else
            ex_actual_npc = ex_pc4;
    end

    assign redirect    = idex.valid && !mdu_stall && (ex_actual_npc != idex.pred_npc);
    assign redirect_pc = ex_actual_npc;

    logic ex_is_ctrl;
    assign ex_is_ctrl = idex.is_branch || idex.is_jal || idex.is_jalr;
    bpu u_bpu (
        .clk, .rst_n, .mode(cfg_bp_mode),
        .pc_if(pc_if),
        .pred_taken(bp_pred_taken), .pred_target(bp_pred_target),
        .pred_pidx(bp_pred_pidx),
        .up_valid(idex.valid && ex_is_ctrl && !mdu_stall),
        .up_is_cond(idex.is_branch),
        .up_pc(idex.pc),
        .up_taken(idex.is_branch ? ex_branch_taken : 1'b1),
        .up_target(ex_taken_target),
        .up_pidx(idex.pidx)
    );

    // EX/MEM: bubble while an M instruction iterates in EX
    always_comb begin
        if (mdu_stall) exmem_d = EXMEM_RST;
        else begin
            exmem_d.reg_write = idex.reg_write;
            exmem_d.mem_write = idex.mem_write;
            exmem_d.wb_sel    = idex.wb_sel;
            exmem_d.alu_y     = ex_result;
            exmem_d.rs2d      = ex_rs2_fwd;
            exmem_d.pc4       = ex_pc4;
            exmem_d.rd        = idex.rd;
            exmem_d.funct3    = idex.funct3;
            exmem_d.valid     = idex.valid;
        end
    end
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) exmem <= EXMEM_RST; else exmem <= exmem_d;

    assign exmem_fwd_ok  = exmem.reg_write && (exmem.rd != 5'd0) && (exmem.wb_sel != WB_MEM);
    assign exmem_fwd_val = (exmem.wb_sel == WB_PC4) ? exmem.pc4 : exmem.alu_y;

    // ========================================================= MEM
    logic [XLEN-1:0] mem_rword, mem_load_data, mem_wb_data;
    assign dmem_addr  = exmem.alu_y;
    assign dmem_we    = exmem.mem_write;
    assign dmem_re    = exmem.reg_write && (exmem.wb_sel == WB_MEM);
    assign dmem_size  = exmem.funct3[1:0];
    assign dmem_wdata = exmem.rs2d;
    assign mem_rword  = dmem_rword;

    logic [7:0]  mem_lb;
    logic [15:0] mem_lh;
    assign mem_lb = mem_rword[{exmem.alu_y[1:0], 3'b000} +: 8];
    assign mem_lh = mem_rword[{exmem.alu_y[1], 4'b0000} +: 16];

    always_comb begin
        unique case (exmem.funct3)
            F3_B:    mem_load_data = {{24{mem_lb[7]}},  mem_lb};
            F3_H:    mem_load_data = {{16{mem_lh[15]}}, mem_lh};
            F3_W:    mem_load_data = mem_rword;
            F3_BU:   mem_load_data = {24'b0, mem_lb};
            F3_HU:   mem_load_data = {16'b0, mem_lh};
            default: mem_load_data = mem_rword;
        endcase
    end

    always_comb begin
        unique case (exmem.wb_sel)
            WB_MEM:  mem_wb_data = mem_load_data;
            WB_PC4:  mem_wb_data = exmem.pc4;
            default: mem_wb_data = exmem.alu_y;
        endcase
    end

    // MEM/WB
    always_comb begin
        memwb_d.reg_write = exmem.reg_write;
        memwb_d.data      = mem_wb_data;
        memwb_d.rd        = exmem.rd;
        memwb_d.valid     = exmem.valid;
    end
    always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) memwb <= MEMWB_RST; else memwb <= memwb_d;

    // ============================================ hazard detection
    logic idex_is_load;
    assign idex_is_load   = (idex.wb_sel == WB_MEM) && idex.reg_write;
    assign load_use_stall = idex_is_load && (idex.rd != 5'd0) &&
                            ((idex.rd == id_rs1) || (idex.rd == id_rs2));
    assign stall = load_use_stall || mdu_stall;

    // ================================================= perf counters (CSR-readable)
    logic [31:0] ctr_loaduse, ctr_mdu, ctr_redirect, ctr_br, ctr_br_tk, ctr_br_mp;
    logic ex_adv;
    assign ex_adv = idex.valid && !mdu_stall;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ctr_loaduse <= '0; ctr_mdu <= '0; ctr_redirect <= '0;
            ctr_br <= '0; ctr_br_tk <= '0; ctr_br_mp <= '0;
        end else begin
            if (load_use_stall) ctr_loaduse <= ctr_loaduse + 1;
            if (mdu_stall)      ctr_mdu     <= ctr_mdu + 1;
            if (redirect)       ctr_redirect<= ctr_redirect + 1;
            if (ex_adv && idex.is_branch) begin
                ctr_br <= ctr_br + 1;
                if (ex_branch_taken) ctr_br_tk <= ctr_br_tk + 1;
                if (redirect)        ctr_br_mp <= ctr_br_mp + 1;
            end
        end
    end

    logic [63:0] csr_cycle, csr_instret;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            csr_cycle   <= 64'd0;
            csr_instret <= 64'd0;
        end else begin
            csr_cycle <= csr_cycle + 64'd1;
            if (memwb.valid) csr_instret <= csr_instret + 64'd1;
        end
    end
    always_comb begin
        unique case (idex.csr_addr)
            CSR_CYCLE:         csr_rdata = csr_cycle[31:0];
            CSR_CYCLEH:        csr_rdata = csr_cycle[63:32];
            CSR_INSTRET:       csr_rdata = csr_instret[31:0];
            CSR_INSTRETH:      csr_rdata = csr_instret[63:32];
            CSR_PERF_LOADUSE:  csr_rdata = ctr_loaduse;
            CSR_PERF_MDU:      csr_rdata = ctr_mdu;
            CSR_PERF_REDIRECT: csr_rdata = ctr_redirect;
            CSR_PERF_BR:       csr_rdata = ctr_br;
            CSR_PERF_BR_TK:    csr_rdata = ctr_br_tk;
            CSR_PERF_BR_MP:    csr_rdata = ctr_br_mp;
            default:           csr_rdata = 32'd0;
        endcase
    end

    // ========================================================= WB
    assign wb_reg_write = memwb.reg_write;
    assign wb_rd        = memwb.rd;
    assign wb_data      = memwb.data;

    assign obs_rf_we    = memwb.reg_write && (memwb.rd != 5'd0);
    assign obs_rf_rd    = memwb.rd;
    assign obs_rf_wdata = memwb.data;

    // ================================================ pipeline parity (PIPE_PAR)
    generate
        if (PIPE_PAR) begin : g_par
            logic [4:0] perr;
            sm_parity #(.W(32), .RST(^RESET_PC)) u_sm_par_pc
                (.clk, .rst_n, .d(pc_if_d), .q(pc_if), .err(perr[0]));
            sm_parity #(.W($bits(ifid_t)), .RST(^IFID_RST)) u_sm_par_ifid
                (.clk, .rst_n, .d(ifid_d), .q(ifid), .err(perr[1]));
            sm_parity #(.W($bits(idex_t)), .RST(^IDEX_RST)) u_sm_par_idex
                (.clk, .rst_n, .d(idex_d), .q(idex), .err(perr[2]));
            sm_parity #(.W($bits(exmem_t)), .RST(^EXMEM_RST)) u_sm_par_exmem
                (.clk, .rst_n, .d(exmem_d), .q(exmem), .err(perr[3]));
            sm_parity #(.W($bits(memwb_t)), .RST(^MEMWB_RST)) u_sm_par_memwb
                (.clk, .rst_n, .d(memwb_d), .q(memwb), .err(perr[4]));
            assign alarm_par = |perr;
        end else begin : g_nopar
            assign alarm_par = 1'b0;
        end
    endgenerate

    // ============================================= retire trace (debug only)
    // Same semantics as upstream's instr/pc trace copies; not part of any
    // protected group and unobservable architecturally.
    logic [31:0] idex_instr, exmem_instr, memwb_instr;
    logic [31:0] exmem_pc, memwb_pc;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            idex_instr <= 32'h13; exmem_instr <= 32'h13; memwb_instr <= 32'h13;
            exmem_pc <= RESET_PC; memwb_pc <= RESET_PC;
        end else begin
            if (redirect || load_use_stall) idex_instr <= 32'h13;
            else if (!mdu_stall)            idex_instr <= ifid.instr;
            if (mdu_stall) begin exmem_instr <= 32'h13; exmem_pc <= RESET_PC; end
            else           begin exmem_instr <= idex_instr; exmem_pc <= idex.pc; end
            memwb_instr <= exmem_instr; memwb_pc <= exmem_pc;
        end
    end
    assign dbg_retire = memwb.valid;
    assign dbg_pc     = memwb_pc;
    assign dbg_instr  = memwb_instr;
endmodule
