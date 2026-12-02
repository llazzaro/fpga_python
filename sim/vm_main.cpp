#include "Vfpga_vm.h"
#include "verilated.h"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

static uint32_t word(const std::vector<unsigned char>& data, size_t pos) {
    return uint32_t(data.at(pos)) | uint32_t(data.at(pos + 1)) << 8 |
           uint32_t(data.at(pos + 2)) << 16 | uint32_t(data.at(pos + 3)) << 24;
}

static uint32_t number(const char* arg) {
    std::string value(arg);
    size_t used = 0;
    auto result = std::stoull(value, &used);
    if (used != value.size() || value.empty() || value[0] == '-' ||
        result > std::numeric_limits<uint32_t>::max())
        throw std::runtime_error("argument must be an unsigned 32-bit integer");
    return uint32_t(result);
}

static void tick(Vfpga_vm& vm) {
    vm.clk = 0; vm.eval();
    vm.clk = 1; vm.eval();
    vm.clk = 0; vm.eval();
}

static void load_program(Vfpga_vm& vm, const std::vector<unsigned char>& data,
                uint32_t budget) {
    vm.start = 0; vm.load_we = 0; vm.out_ready = 0;
    vm.reset = 1; tick(vm); tick(vm);
    vm.reset = 0; tick(vm);
    const auto count = word(data, 8);
    vm.program_length = count;
    vm.instruction_budget = budget;
    for (uint32_t i = 0; i < count; ++i) {
        vm.load_we = 1; vm.load_addr = i;
        vm.load_opcode = word(data, 12 + i * 8);
        vm.load_operand = word(data, 16 + i * 8);
        tick(vm);
    }
    vm.load_we = 0;
    vm.start = 1; tick(vm); vm.start = 0;
}

struct Output {
    Vfpga_vm& vm;
    std::vector<int32_t> values;
    bool pending = false, held = false;
    uint32_t remaining = 0, held_data = 0;

    explicit Output(Vfpga_vm& core) : vm(core) {}

    void check_stability() const {
        if (held && (!vm.out_valid || vm.out_data != held_data))
            throw std::runtime_error("output valid/data changed under backpressure");
    }

    void begin_stall(uint32_t stalls) {
        if (vm.out_valid && !pending) {
            pending = true;
            remaining = stalls;
        }
    }

    void sample(uint32_t stalls) {
        check_stability();
        begin_stall(stalls);
        vm.out_ready = pending && remaining == 0;
        held = vm.out_valid && !vm.out_ready;
        if (held) held_data = vm.out_data;
        if (vm.out_valid && vm.out_ready) {
            values.push_back(static_cast<int32_t>(vm.out_data));
            pending = false;
        } else if (pending && remaining) {
            --remaining;
        }
    }
};

static void report(const Vfpga_vm& vm, const Output& output) {
    std::cout << "{\"outputs\":[";
    for (size_t i = 0; i < output.values.size(); ++i) {
        if (i) std::cout << ',';
        std::cout << output.values[i];
    }
    std::cout << "],\"status\":" << unsigned(vm.status)
              << ",\"instructions\":" << vm.instruction_count
              << ",\"pc\":" << vm.pc << ",\"cycles\":" << vm.cycle_count << '}';
}

static void run(Vfpga_vm& vm, const std::vector<unsigned char>& data,
                uint32_t budget, uint32_t stalls) {
    load_program(vm, data, budget);
    Output output(vm);
    const uint64_t limit = (uint64_t(budget) + 1) * (uint64_t(stalls) + 16) + 100;
    uint64_t clocks = 0;
    while (!vm.done) {
        if (++clocks > limit)
            throw std::runtime_error("RTL exceeded harness cycle bound");
        output.sample(stalls);
        tick(vm);
    }
    if (output.held) throw std::runtime_error("RTL completed with a stalled output");
    report(vm, output);
}


static std::vector<unsigned char> read_image(const char* path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open image");
    std::vector<unsigned char> data((std::istreambuf_iterator<char>(input)), {});
    if (data.size() < 12 || std::string(data.begin(), data.begin() + 4) != "FPVM" ||
        word(data, 4) != 1 || word(data, 8) < 1 || word(data, 8) > 256 ||
        data.size() != 12 + word(data, 8) * 8)
        throw std::runtime_error("invalid FPVM image header or length");
    return data;
}

static void run_repeated(Vfpga_vm& vm, const std::vector<unsigned char>& data,
                     uint32_t budget, uint32_t stalls, uint32_t repeat) {
    if (repeat > 1) std::cout << "{\"runs\":[";
    for (uint32_t i = 0; i < repeat; ++i) {
        if (i) std::cout << ',';
        run(vm, data, budget, stalls);
    }
    if (repeat > 1) std::cout << "]}";
    std::cout << '\n';
}

int main(int argc, char** argv) {
    try {
        if (argc != 5) throw std::runtime_error("usage: vm_sim IMAGE BUDGET STALL_CYCLES REPEAT");
        const auto budget = number(argv[2]), stalls = number(argv[3]), repeat = number(argv[4]);
        if (!repeat) throw std::runtime_error("repeat must be positive");
        const auto data = read_image(argv[1]);
        Vfpga_vm vm;
        run_repeated(vm, data, budget, stalls, repeat);
        vm.final();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
