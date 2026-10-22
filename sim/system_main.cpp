#ifdef CPYTHON_CORE
#include "Vcpython_system.h"
using SystemTop = Vcpython_system;
#else
#include "Vfpga_system.h"
using SystemTop = Vfpga_system;
#endif
#include "verilated.h"
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

class Simulation {
public:
    SystemTop top;
    uint64_t cycles = 0;
    std::vector<unsigned> transmitted;
    bool held = false;
    unsigned held_data = 0;
    int ready_override = -1;

    void tick() {
        if (++cycles > 10000000) throw std::runtime_error("system cycle bound exceeded");
        top.clk = 0;
        top.tx_ready = ready_override < 0 ? cycles % 5 >= 2 : ready_override;
        top.eval();
        if (top.reset) held = false;
        if (held && (!top.tx_valid || top.tx_data != held_data))
            throw std::runtime_error("serial TX changed under backpressure");
        if (!top.reset && top.tx_valid && top.tx_ready) transmitted.push_back(top.tx_data);
        held = !top.reset && top.tx_valid && !top.tx_ready;
        held_data = top.tx_data;
        top.clk = 1; top.eval();
        top.clk = 0; top.eval();
    }

    void reset() {
        top.rx_valid = 0; top.rx_error = 0;
        top.reset = 1; tick(); tick();
        top.reset = 0; tick();
    }

    void send(const std::string& hex) {
        if (hex.size() % 2) throw std::runtime_error("odd hexadecimal input length");
        for (size_t i = 0; i < hex.size(); i += 2) {
            top.rx_data = std::stoul(hex.substr(i, 2), nullptr, 16);
            top.rx_valid = 1; tick();
            top.rx_valid = 0; tick(); tick(); tick();
        }
    }
};

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("usage: system_sim ACTION_SCRIPT");
        std::ifstream script(argv[1]);
        if (!script) throw std::runtime_error("cannot open action script");
        Simulation simulation;
        simulation.reset();
        std::string line;
        while (std::getline(script, line)) {
            std::istringstream fields(line);
            std::string command, hex;
            uint32_t count;
            fields >> command;
            if (command == "SEND") {
                if (!(fields >> hex)) throw std::runtime_error("SEND requires hex data");
                simulation.send(hex);
            } else if (command == "WAIT") {
                if (!(fields >> count)) throw std::runtime_error("WAIT requires cycle count");
                for (uint32_t i = 0; i < count; ++i) simulation.tick();
            } else if (command == "RESET") {
                simulation.reset();
            } else if (command == "ERROR") {
                simulation.top.rx_error = 1; simulation.tick();
                simulation.top.rx_error = 0; simulation.tick();
            } else if (command == "READY") {
                int ready;
                if (!(fields >> ready) || ready < -1 || ready > 1)
                    throw std::runtime_error("READY requires -1, 0, or 1");
                simulation.ready_override = ready;
            } else if (command == "ASSERT_IDLE") {
                if (simulation.top.busy)
                    throw std::runtime_error("VM still busy while RESET acknowledgment is blocked");
            } else if (!command.empty()) {
                throw std::runtime_error("unknown script command");
            }
        }
        std::cout << "{\"tx_hex\":\"" << std::hex << std::setfill('0');
        for (auto byte : simulation.transmitted) std::cout << std::setw(2) << byte;
        std::cout << std::dec << "\",\"cycles\":" << simulation.cycles
                  << ",\"busy\":" << unsigned(simulation.top.busy)
                  << ",\"done\":" << unsigned(simulation.top.done)
                  << ",\"status\":" << unsigned(simulation.top.status)
                  << ",\"image_valid\":" << unsigned(simulation.top.image_valid) << "}\n";
        simulation.top.final();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
