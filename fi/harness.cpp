// -----------------------------------------------------------------------------
// harness.cpp  --  golden run + fault-injection campaign runner
//
// One binary per netlist. It is compiled either against the RTL top
// (rvsafe_top, no fault ports: golden runs and memory faults only) or against
// an instrumented gate-level netlist (fi_top, -DFI_NETLIST) that adds
//     fi_seu[NF]   one bit per flip-flop: XORed into its D input (SEU)
//     fi_sa_en[NF] one bit per flip-flop: stored value forced to fi_sa_val
// (internal public variables, written through rootp; see fi/instrument.py)
//
// The memories are modelled here (64 KiB instruction + 64 KiB data, 39-bit
// words, same image in both, as in upstream dmem.sv/imem.sv).
//
// What is observed (the "architectural state" the classifier compares):
//   * every register-file write  (rd, data)        -- in program order
//   * every data-memory write    (word index, data) -- in program order
//   * program termination: the HTIF tohost store and its value
// Timing is NOT compared: a fault that only changes when things happen (for
// example a branch-predictor upset) but not what is written is masked.
//
// Usage:
//   harness <image.hex> [options]
//     --mem-ecc            memories hold Hsiao codewords (config has MEM_ECC=1)
//     --events <file>      write the golden event stream (equivalence checks)
//     --golden-info <file> write golden cycle count + memory footprint
//     --faults <file>      run every fault in <file>, one result line each
//     --out <file>         results CSV (default stdout)
//     --window <n>         cycles to keep running after a divergence (1000)
//     --no-ckpt            never stop early on re-convergence (self-test)
//
// Fault file lines:  <kind> <site> <cycle> [bit]
//   kind = seu | sa0 | sa1 | nsa0 | nsa1 | imem | dmem
//   Two faults joined by '+' are injected together (double-fault runs); at
//   most one of them may be a stuck-at.
//   seu  : flip-flop <site>, flipped by the clock edge at end of <cycle>
//   sa0/1: flip-flop <site> stuck from reset (cycle ignored)
//   nsa0/1: gate output net <site> stuck from reset (--nets build only)
//   imem/dmem: memory word <site>, bit <bit>, flipped before <cycle>
// -----------------------------------------------------------------------------
#include <verilated.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <vector>
#include <set>
#include <algorithm>
#include "hsiao.h"

#ifdef FI_NETLIST
  #include "Vfi_top.h"
  #include "Vfi_top___024root.h"
  using Dut = Vfi_top;
  #define FI(dut, v) ((dut)->rootp->fi_top__DOT__##v)
  #include "fi_state.inc"     // generated: fi_read_state(), FI_NFLOPS
#else
  #include "Vrvsafe_top.h"
  using Dut = Vrvsafe_top;
#endif

static const uint32_t RESET_PC = 0x80000000u;
static const uint32_t TOHOST   = 0x80001000u;
static const int      WORDS    = 16384;
static const int      DRAIN    = 16;   // cycles simulated after the exit store
                                       // (lets a delayed lockstep compare fire)

struct Event { uint8_t kind; uint32_t a, d; uint64_t cyc; };   // kind 0 rf, 1 mem
struct Fault {
    std::string kind; long site; long cycle; int bit;
    std::shared_ptr<Fault> next;   // optional second fault (double-fault runs)
};

// Golden-run checkpoint: full flop state + data memory + event count at the
// start of cycle `cyc`. A faulty run whose state matches a checkpoint is
// architecturally identical to the golden run from then on, so the fault is
// classified as masked without simulating to the end (end = 3).
struct Ckpt { long cyc; size_t ev; std::vector<uint64_t> st, dmem; };
static const long CKPT_EVERY = 256;

struct RunResult {
    long     first_div  = -1;   // first cycle where an event differs from golden
    long     alarm_cyc  = -1;   // first cycle with any alarm bit set
    unsigned alarm_mask = 0;    // OR of all alarm bits seen
    long     cycles     = 0;
    int      end        = 0;    // 0 exit, 1 hang (timeout), 2 stopped after window,
                                // 3 state re-converged with golden (masked)
    uint32_t tohost     = 0;
};

static inline uint32_t widx(uint32_t addr) { return ((addr - RESET_PC) >> 2) & (WORDS - 1); }

template <typename T> static inline void set_bit(T& v, long k, bool on) {
    v[k] = on;   // fault controls are unpacked bit arrays (see fi/instrument.py)
}

class Sim {
public:
    std::vector<uint64_t> image;   // 39-bit words
    bool mem_ecc = false;
    std::vector<Ckpt> ckpts;       // filled by the golden run (netlist builds)
    bool use_ckpt = true;          // --no-ckpt disables early masking (self-test)

    void load_hex(const char* path) {
        image.assign(WORDS, 0);
        std::FILE* f = std::fopen(path, "r");
        if (!f) { std::perror(path); std::exit(2); }
        char line[64]; int i = 0;
        while (i < WORDS && std::fgets(line, sizeof line, f))
            if (line[0] != '\n') image[i++] = std::strtoul(line, nullptr, 16);
        std::fclose(f);
        if (mem_ecc) for (auto& w : image) w = hsiao_encode((uint32_t)w);
    }

    // Run once. If golden is non-null, compare against it on the fly.
    RunResult run(VerilatedContext* ctx, const Fault* flt, const std::vector<Event>* golden,
                  std::vector<Event>* rec, long max_cycles, long window, bool record_ckpt,
                  std::set<uint32_t>* ifoot = nullptr, std::set<uint32_t>* dfoot = nullptr) {
        RunResult r;
        std::unique_ptr<Dut> dut{new Dut{ctx}};
        std::vector<const Fault*> fs;            // the fault and its optional partner
        for (const Fault* f = flt; f; f = f->next.get()) fs.push_back(f);
        bool permanent = false;
        long last_transient = -1;
        for (auto f : fs) {
            if (f->kind.rfind("sa", 0) == 0 || f->kind.rfind("nsa", 0) == 0) permanent = true;
            else last_transient = std::max(last_transient, f->cycle);
        }
        std::vector<uint64_t> imem = image, dmem = image;
        const uint64_t mask = mem_ecc ? 0x7FFFFFFFFFull : 0xFFFFFFFFull;
        size_t ev = 0;
        dut->cfg_bp_mode = 2;   // gshare, upstream default

#ifdef FI_NETLIST
        FI(dut, fi_sa_val) = 0;
        for (auto f : fs) if (f->kind == "sa0" || f->kind == "sa1") {
            FI(dut, fi_sa_val) = (f->kind == "sa1");   // one stuck-at per run (shared value)
            set_bit(FI(dut, fi_sa_en), f->site, true);
        }
#ifdef FI_NETS
        for (auto f : fs) if (f->kind == "nsa0" || f->kind == "nsa1") {
            FI(dut, fi_sa_val) = (f->kind == "nsa1");
            set_bit(FI(dut, fi_nsa_en), f->site, true);
        }
#endif
#endif
        auto drive = [&]() {
            for (int k = 0; k < 2; ++k) {   // addresses come from flops: 2 passes settle
                dut->imem_rdata = imem[widx(dut->imem_addr)];
                dut->dmem_rdata = dmem[widx(dut->dmem_addr)];
                dut->eval();
            }
        };
        auto mismatch = [&](long cyc) { if (r.first_div < 0) r.first_div = cyc; };

        dut->rst_n = 0; dut->clk = 0; drive();
        for (int i = 0; i < 2; ++i) { dut->clk = 1; dut->eval(); dut->clk = 0; drive(); }
        dut->rst_n = 1; drive();

        long exit_at = -1;
        long cyc = 0;
        for (; cyc < max_cycles; ++cyc) {
            // ---- memory upsets land before this cycle's reads
            for (auto f : fs) if (f->cycle == cyc) {
                if (f->kind == "imem") imem[f->site] ^= (1ull << f->bit);
                if (f->kind == "dmem") dmem[f->site] ^= (1ull << f->bit);
            }
            drive();   // clk low, combinational outputs settled for this cycle

            if (dut->alarm) {
                if (r.alarm_cyc < 0) r.alarm_cyc = cyc;
                r.alarm_mask |= dut->alarm;
            }
            if (ifoot) ifoot->insert(widx(dut->imem_addr));
            if (dfoot && dut->dmem_re) dfoot->insert(widx(dut->dmem_addr));

            // ---- observe architectural writes
            if (exit_at < 0) {
                if (dut->obs_rf_we) {
                    Event e{0, dut->obs_rf_rd, dut->obs_rf_wdata, (uint64_t)cyc};
                    if (rec) rec->push_back(e);
                    if (golden) {
                        if (ev >= golden->size() || (*golden)[ev].kind != 0 ||
                            (*golden)[ev].a != e.a || (*golden)[ev].d != e.d) mismatch(cyc);
                        ++ev;
                    }
                }
                if (dut->dmem_we) {
                    Event e{1, widx(dut->dmem_addr), (uint32_t)dut->dmem_wdata, (uint64_t)cyc};
                    if (dfoot) dfoot->insert(e.a);
                    if (rec) rec->push_back(e);
                    if (golden) {
                        if (ev >= golden->size() || (*golden)[ev].kind != 1 ||
                            (*golden)[ev].a != e.a || (*golden)[ev].d != e.d) mismatch(cyc);
                        ++ev;
                    }
                    if (dut->dmem_addr == TOHOST) {   // HTIF exit
                        r.tohost = (uint32_t)dut->dmem_wdata;
                        exit_at  = cyc;
                        if (golden && ev != golden->size()) mismatch(cyc);
                    }
                }
            }

            // ---- posedge: memory write, state update (SEU via fi_seu pulse)
#ifdef FI_NETLIST
            bool pulse = false;
            for (auto f : fs) if (f->kind == "seu" && f->cycle == cyc) {
                set_bit(FI(dut, fi_seu), f->site, true); pulse = true;
            }
            dut->eval();
#endif
            if (dut->dmem_we) dmem[widx(dut->dmem_addr)] = dut->dmem_wdata & mask;
            dut->clk = 1; dut->eval();
#ifdef FI_NETLIST
            if (pulse) for (auto f : fs) if (f->kind == "seu") set_bit(FI(dut, fi_seu), f->site, false);
#endif
            dut->clk = 0;

#ifdef FI_NETLIST
            // ---- checkpoints (state at the start of cycle cyc+1)
            if ((cyc + 1) % CKPT_EVERY == 0 && exit_at < 0) {
                if (record_ckpt) {
                    Ckpt c{cyc + 1, rec ? rec->size() : 0,
                           std::vector<uint64_t>((FI_NFLOPS + 63) / 64), dmem};
                    fi_read_state(dut->rootp, c.st.data());
                    ckpts.push_back(std::move(c));
                } else if (use_ckpt && !fs.empty() && !permanent &&   // permanent faults never re-converge
                           cyc >= last_transient && r.first_div < 0) {
                    size_t i = (size_t)((cyc + 1) / CKPT_EVERY) - 1;
                    if (i < ckpts.size() && ckpts[i].cyc == cyc + 1 && ckpts[i].ev == ev &&
                        std::all_of(fs.begin(), fs.end(), [&](const Fault* f) {
                            return f->kind != "imem" || imem[f->site] == image[f->site]; })) {
                        std::vector<uint64_t> st((FI_NFLOPS + 63) / 64);
                        fi_read_state(dut->rootp, st.data());
                        if (getenv("FI_DEBUG")) {
                            int nd = 0; for (size_t w = 0; w < st.size(); ++w) nd += __builtin_popcountll(st[w] ^ ckpts[i].st[w]);
                            std::fprintf(stderr, "ckpt %ld: %d flop bits differ, dmem %s\n", cyc + 1, nd, dmem == ckpts[i].dmem ? "same" : "diff");
                            if (nd && nd < 5) for (size_t w = 0; w < st.size(); ++w) if (st[w] ^ ckpts[i].st[w]) std::fprintf(stderr, "  word %zu xor %016llx\n", w, (unsigned long long)(st[w] ^ ckpts[i].st[w]));
                        }
                        if (st == ckpts[i].st && dmem == ckpts[i].dmem) {
                            r.end = 3; r.cycles = cyc + 1;
                            return r;
                        }
                    }
                }
            }
#endif
            if (exit_at >= 0 && cyc >= exit_at + DRAIN) { r.end = 0; ++cyc; break; }
            if (r.first_div >= 0 && cyc >= r.first_div + window) { r.end = 2; ++cyc; break; }
        }
        r.cycles = cyc;
        if (exit_at < 0 && r.end == 0) {   // ran out of cycles
            r.end = 1;
            mismatch(cyc);
        }
        return r;
    }
};

static std::vector<Fault> read_faults(const char* path) {
    std::vector<Fault> v;
    std::FILE* f = std::fopen(path, "r");
    if (!f) { std::perror(path); std::exit(2); }
    char line[256];
    auto parse = [](const char* t, Fault& out) {
        char k[16]; long s, c; int b = 0;
        if (std::sscanf(t, "%15s %ld %ld %d", k, &s, &c, &b) < 3) return false;
        out = {k, s, c, b, nullptr};
        return true;
    };
    while (std::fgets(line, sizeof line, f)) {
        if (line[0] == '#' || line[0] == '\n') continue;
        char* plus = std::strchr(line, '+');     // "<fault> + <fault>": double fault
        if (plus) *plus = 0;
        Fault a;
        if (!parse(line, a)) continue;
        if (plus) {
            Fault b;
            if (parse(plus + 1, b)) a.next = std::make_shared<Fault>(b);
        }
        v.push_back(a);
    }
    std::fclose(f);
    return v;
}

int main(int argc, char** argv) {
    if (argc < 2) { std::fprintf(stderr, "usage: harness <image.hex> [options]\n"); return 2; }
    const char *hex = argv[1], *events = nullptr, *ginfo = nullptr, *faults = nullptr, *out = nullptr;
    long window = 1000;
    Sim sim;
    for (int i = 2; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&]() { if (i + 1 >= argc) { std::fprintf(stderr, "%s needs a value\n", a.c_str()); std::exit(2); } return argv[++i]; };
        if      (a == "--mem-ecc")     sim.mem_ecc = true;
        else if (a == "--events")      events = next();
        else if (a == "--golden-info") ginfo = next();
        else if (a == "--faults")      faults = next();
        else if (a == "--out")         out = next();
        else if (a == "--window")      window = std::atol(next());
        else if (a == "--no-ckpt")     sim.use_ckpt = false;
        else { std::fprintf(stderr, "unknown option %s\n", a.c_str()); return 2; }
    }
    sim.load_hex(hex);

    auto ctx = std::make_unique<VerilatedContext>();

    // ---------------- golden run
    std::vector<Event> golden;
    std::set<uint32_t> ifoot, dfoot;
    RunResult g = sim.run(ctx.get(), nullptr, nullptr, &golden, 20000000, window, true,
                          &ifoot, &dfoot);
    if (g.end != 0) { std::fprintf(stderr, "golden run did not exit\n"); return 3; }
    std::fprintf(stderr, "[golden] exit tohost=0x%08x cycles=%ld events=%zu %s\n",
                 g.tohost, g.cycles, golden.size(), g.tohost == 1 ? "PASS" : "FAIL");
    if (g.alarm_mask) { std::fprintf(stderr, "golden run raised alarm 0x%x\n", g.alarm_mask); return 4; }

    if (events) {
        std::FILE* f = std::fopen(events, "w");
        for (auto& e : golden)
            std::fprintf(f, "%s %u %08x\n", e.kind ? "mem" : "rf", e.a, e.d);
        std::fprintf(f, "exit %08x\n", g.tohost);
        std::fclose(f);
    }
    if (ginfo) {
        // Memory footprint: every instruction word fetched (including
        // wrong-path fetches) and every data word loaded or stored.
        std::FILE* f = std::fopen(ginfo, "w");
        std::fprintf(f, "cycles %ld\n", g.cycles);
        std::fprintf(f, "imem");
        for (auto w : ifoot) std::fprintf(f, " %u", w);
        std::fprintf(f, "\ndmem");
        for (auto w : dfoot) std::fprintf(f, " %u", w);
        std::fprintf(f, "\n");
        std::fclose(f);
    }
    if (g.tohost != 1) return 1;
    if (!faults) return 0;

    // ---------------- fault campaign
    std::vector<Fault> fl = read_faults(faults);
    std::FILE* o = out ? std::fopen(out, "w") : stdout;
    // A second fault column appears only in double-fault files, so single-fault
    // results keep their exact v1.0 format.
    bool pairs = false;
    for (auto& f : fl) pairs |= (bool)f.next;
    std::fprintf(o, "kind,site,cycle,bit,first_div,alarm_cyc,alarm_mask,end,cycles,tohost%s\n",
                 pairs ? ",fault2" : "");
    const long max_cycles = 2 * g.cycles + 1000;   // hang detection
    for (auto& fl1 : fl) {
        RunResult r = sim.run(ctx.get(), &fl1, &golden, nullptr, max_cycles, window, false);
        if (r.end == 0 && r.tohost != g.tohost && r.first_div < 0) r.first_div = r.cycles;
        std::fprintf(o, "%s,%ld,%ld,%d,%ld,%ld,%u,%d,%ld,%08x", fl1.kind.c_str(), fl1.site,
                     fl1.cycle, fl1.bit, r.first_div, r.alarm_cyc, r.alarm_mask, r.end,
                     r.cycles, r.tohost);
        if (pairs) {   // partner fault, if any
            if (fl1.next) std::fprintf(o, ",%s %ld %ld %d", fl1.next->kind.c_str(), fl1.next->site,
                                       fl1.next->cycle, fl1.next->bit);
            else std::fprintf(o, ",-");
        }
        std::fprintf(o, "\n");
    }
    if (out) std::fclose(o);
    return 0;
}
